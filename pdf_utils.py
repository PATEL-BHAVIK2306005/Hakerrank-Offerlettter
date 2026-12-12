"""PDF generator for Offer Letter Studio using fpdf2."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from fpdf import FPDF
from PIL import Image, ImageFilter

BASE_DIR = Path(__file__).resolve().parent


def _parse_inline_style(style_str: str) -> Dict[str, str]:
    styles: Dict[str, str] = {}
    for part in (style_str or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            styles[k.strip().lower()] = v.strip()
    return styles


def _css_color_to_rgb(val: Optional[str]) -> Optional[Tuple[int, int, int]]:
    if not val:
        return None
    val = val.strip().lower()
    if val.startswith("#"):
        h = val[1:]
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        if re.fullmatch(r"[0-9a-f]{6}", h):
            return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", val)
    if m:
        return tuple(max(0, min(255, int(x))) for x in m.groups())  # type: ignore[return-value]
    named = {
        "black": (15, 23, 42),
        "red": (220, 38, 38),
        "blue": (37, 99, 235),
        "green": (22, 163, 74),
        "gray": (100, 116, 139),
        "grey": (100, 116, 139),
        "navy": (30, 58, 138),
    }
    return named.get(val)


def resolve_image_bytes(src: str) -> Optional[bytes]:
    """Load image bytes from a local /static/ path or a data:image/... base64 URI."""
    if not src:
        return None
    src = src.strip()
    if src.startswith("data:image/") and ";base64," in src:
        try:
            b64_part = src.split(";base64,", 1)[1]
            return base64.b64decode(b64_part)
        except Exception:
            return None
    if src.startswith("/static/"):
        rel = src.lstrip("/").replace("/", os.sep)
        candidate = (BASE_DIR / rel).resolve()
        try:
            candidate.relative_to((BASE_DIR / "static").resolve())
        except ValueError:
            return None
        if candidate.is_file():
            return candidate.read_bytes()
    return None


class _HTMLToPdfBlocks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: List[dict] = []
        self._style_stack: List[dict] = [{}]
        self._current_block: Optional[dict] = None
        self._list_stack: List[str] = []
        self._ol_counters: List[int] = []
        self._in_table = False
        self._current_table: Optional[List[List[dict]]] = None
        self._current_row: Optional[List[dict]] = None
        self._in_cell = False

    def _merged_style(self) -> dict:
        merged: dict = {}
        for s in self._style_stack:
            merged.update(s)
        return merged

    def _ensure_block(self, kind: str = "p", align: Optional[str] = None) -> dict:
        if self._current_block is None:
            self._current_block = {"kind": kind, "align": align, "runs": []}
        return self._current_block

    def _flush_block(self) -> None:
        if self._current_block is not None:
            if self._in_cell and self._current_row is not None:
                self._current_row.append(self._current_block)
            else:
                self.blocks.append(self._current_block)
            self._current_block = None

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        css = _parse_inline_style(attr_map.get("style", ""))

        new_style: dict = {}
        if tag in ("b", "strong"):
            new_style["bold"] = True
        elif tag in ("i", "em"):
            new_style["italic"] = True
        elif tag == "u":
            new_style["underline"] = True
        elif tag == "a":
            new_style["color"] = (37, 99, 235)
            new_style["underline"] = True
            href = attr_map.get("href", "").strip()
            if href:
                new_style["link"] = href

        if css.get("font-weight") in ("bold", "600", "700", "800"):
            new_style["bold"] = True
        if css.get("font-style") == "italic":
            new_style["italic"] = True
        if "underline" in css.get("text-decoration", ""):
            new_style["underline"] = True
        if "color" in css:
            rgb = _css_color_to_rgb(css["color"])
            if rgb:
                new_style["color"] = rgb
        if tag == "font" and attr_map.get("color"):
            rgb = _css_color_to_rgb(attr_map["color"])
            if rgb:
                new_style["color"] = rgb

        self._style_stack.append(new_style)

        align = css.get("text-align") or attr_map.get("align")
        if align not in ("left", "center", "right", "justify"):
            align = None

        if tag == "img":
            parent_align = self._current_block.get("align") if self._current_block else None
            self._flush_block()
            self.blocks.append(
                {
                    "kind": "img",
                    "src": attr_map.get("src", ""),
                    "width": css.get("width") or attr_map.get("width") or "",
                    "align": align or parent_align or "left",
                }
            )
            return

        if tag in ("h1", "h2", "h3"):
            self._flush_block()
            self._current_block = {"kind": tag, "align": align, "runs": []}
        elif tag in ("p", "div", "blockquote"):
            if not self._in_cell:
                self._flush_block()
                self._current_block = {"kind": "p", "align": align, "runs": []}
            elif self._current_block is not None and align:
                self._current_block["align"] = align
        elif tag in ("ul", "ol"):
            self._flush_block()
            self._list_stack.append(tag)
            self._ol_counters.append(0)
        elif tag == "li":
            self._flush_block()
            list_type = self._list_stack[-1] if self._list_stack else "ul"
            num = 1
            if list_type == "ol" and self._ol_counters:
                self._ol_counters[-1] += 1
                num = self._ol_counters[-1]
            self._current_block = {
                "kind": "li_ol" if list_type == "ol" else "li_ul",
                "num": num,
                "align": align,
                "runs": [],
            }
        elif tag == "br":
            blk = self._ensure_block()
            blk["runs"].append({"text": "\n", "style": self._merged_style()})
        elif tag == "hr":
            self._flush_block()
            self.blocks.append({"kind": "hr", "runs": []})
        elif tag == "table":
            self._flush_block()
            self._in_table = True
            self._current_table = []
        elif tag == "tr" and self._in_table:
            self._current_row = []
        elif tag in ("td", "th") and self._in_table:
            self._in_cell = True
            self._current_block = {
                "kind": "th" if tag == "th" else "p",
                "align": align,
                "runs": [],
            }

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if len(self._style_stack) > 1:
            self._style_stack.pop()

        if tag in ("h1", "h2", "h3", "p", "div", "blockquote", "li"):
            if not self._in_cell:
                self._flush_block()
        elif tag in ("ul", "ol"):
            self._flush_block()
            if self._list_stack:
                self._list_stack.pop()
            if self._ol_counters:
                self._ol_counters.pop()
        elif tag in ("td", "th") and self._in_table:
            if self._current_block is None:
                self._current_block = {"kind": "p", "align": None, "runs": []}
            self._flush_block()
            self._in_cell = False
        elif tag == "tr" and self._in_table and self._current_table is not None:
            if self._current_row is not None:
                self._current_table.append(self._current_row)
            self._current_row = None
        elif tag == "table" and self._in_table:
            if self._current_table:
                self.blocks.append({"kind": "table", "rows": self._current_table})
            self._in_table = False
            self._current_table = None

    def handle_data(self, data: str) -> None:
        if not data:
            return
        text = re.sub(r"[ \t\r\n]+", " ", data)
        if text == " " and (self._current_block is None or not self._current_block["runs"]):
            return
        blk = self._ensure_block()
        blk["runs"].append({"text": text, "style": self._merged_style()})


class _OfferPDF(FPDF):
    def __init__(self, watermark: str = "") -> None:
        super().__init__(orientation="P", unit="mm", format="Letter")
        self.set_margins(18, 16, 18)
        self.set_auto_page_break(auto=True, margin=16)
        self.font_family_name = "Helvetica"
        self.watermark_text = (watermark or "").strip()
        self._register_unicode_fonts()

    def header(self) -> None:
        if not self.watermark_text:
            return
        with self.local_context():
            self.set_font(self.font_family_name, "B", 38)
            self.set_text_color(218, 224, 232)
            with self.rotation(35, x=self.w / 2.0, y=self.h / 2.0):
                self.set_xy(20, self.h / 2.0 - 8)
                self.cell(self.w - 40, 16, _safe_text(self, self.watermark_text), align="C")

    def _register_unicode_fonts(self) -> None:
        candidates = [
            (
                "DocSans",
                r"C:\Windows\Fonts\calibri.ttf",
                r"C:\Windows\Fonts\calibrib.ttf",
                r"C:\Windows\Fonts\calibrii.ttf",
                r"C:\Windows\Fonts\calibriz.ttf",
            ),
            (
                "DocSans",
                r"C:\Windows\Fonts\arial.ttf",
                r"C:\Windows\Fonts\arialbd.ttf",
                r"C:\Windows\Fonts\ariali.ttf",
                r"C:\Windows\Fonts\arialbi.ttf",
            ),
            (
                "DocSans",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
            ),
            (
                "DocSans",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-BoldItalic.ttf",
            ),
        ]
        for fam, reg, bold, ital, bi in candidates:
            if os.path.exists(reg) and os.path.exists(bold):
                self.add_font(fam, "", reg)
                self.add_font(fam, "B", bold)
                self.add_font(fam, "I", ital if os.path.exists(ital) else reg)
                self.add_font(fam, "BI", bi if os.path.exists(bi) else bold)
                self.font_family_name = fam
                return


def _safe_text(pdf: _OfferPDF, text: str) -> str:
    if pdf.font_family_name != "Helvetica":
        return text
    return (
        text.replace("\u2014", "--")
        .replace("\u2013", "-")
        .replace("\u2022", "*")
        .replace("\u00a0", " ")
        .encode("latin-1", "replace")
        .decode("latin-1")
    )


def _render_runs_line(pdf: _OfferPDF, runs: List[dict], base_size: float, default_bold: bool, default_color: Tuple[int, int, int], align: str, line_h: float) -> None:
    if not runs:
        pdf.ln(line_h * 0.6)
        return

    # If block has uniform alignment other than left and simple text, render via multi_cell/write
    has_mixed_styles = any(
        r.get("style", {}).get("bold")
        or r.get("style", {}).get("italic")
        or r.get("style", {}).get("underline")
        or r.get("style", {}).get("color")
        or r.get("style", {}).get("link")
        for r in runs
    )

    if align in ("center", "right") and not has_mixed_styles:
        style_flag = "B" if default_bold else ""
        pdf.set_font(pdf.font_family_name, style_flag, base_size)
        pdf.set_text_color(*default_color)
        full_text = _safe_text(pdf, "".join(r["text"] for r in runs).strip())
        a_map = {"center": "C", "right": "R"}
        pdf.multi_cell(0, line_h, full_text, align=a_map[align])
        return

    if align == "center":
        # Measure single-line centered mixed runs if short
        total_txt = "".join(r["text"] for r in runs).strip()
        if "\n" not in total_txt and len(total_txt) < 95:
            total_w = 0.0
            for r in runs:
                st = r.get("style", {})
                fstyle = ("B" if (st.get("bold") or default_bold) else "") + ("I" if st.get("italic") else "")
                pdf.set_font(pdf.font_family_name, fstyle, base_size)
                total_w += pdf.get_string_width(_safe_text(pdf, r["text"]))
            avail = pdf.w - pdf.l_margin - pdf.r_margin
            if total_w < avail:
                pdf.set_x(pdf.l_margin + (avail - total_w) / 2.0)

    for r in runs:
        st = r.get("style", {})
        fstyle = ""
        if st.get("bold") or default_bold:
            fstyle += "B"
        if st.get("italic"):
            fstyle += "I"
        if st.get("underline"):
            fstyle += "U"
        color = st.get("color") or default_color
        pdf.set_font(pdf.font_family_name, fstyle, base_size)
        pdf.set_text_color(*color)
        pdf.write(line_h, _safe_text(pdf, r["text"]), link=st.get("link") or "")

    pdf.ln(line_h)


_4K_IMG_CACHE: Dict[str, Tuple[bytes, int, int]] = {}


def _prepare_4k_image_stream(raw: bytes, target_edge: int = 2048, max_edge: int = 2560) -> Tuple[io.BytesIO, int, int]:
    """Upsample/optimize embedded logos & images to crisp 2048px+ 4K-grade lossless PNG."""
    cache_key = hashlib.sha256(raw).hexdigest()
    cached = _4K_IMG_CACHE.get(cache_key)
    if cached:
        png_bytes, px_w, px_h = cached
        return io.BytesIO(png_bytes), px_w, px_h

    with Image.open(io.BytesIO(raw)) as im:
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if "A" in im.getbands() else "RGB")
        px_w, px_h = im.size
        long_edge = max(px_w, px_h)
        if long_edge > 0 and long_edge < target_edge:
            scale = min(4.0, target_edge / float(long_edge))
            new_w = max(1, int(round(px_w * scale)))
            new_h = max(1, int(round(px_h * scale)))
            if max(new_w, new_h) > max_edge:
                cap_scale = max_edge / float(max(new_w, new_h))
                new_w = max(1, int(round(new_w * cap_scale)))
                new_h = max(1, int(round(new_h * cap_scale)))
            im = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
            im = im.filter(ImageFilter.UnsharpMask(radius=0.8, percent=45, threshold=2))
            px_w, px_h = im.size
        out_buf = io.BytesIO()
        im.save(out_buf, format="PNG", compress_level=1)
        png_bytes = out_buf.getvalue()
        if len(_4K_IMG_CACHE) > 24:
            _4K_IMG_CACHE.clear()
        _4K_IMG_CACHE[cache_key] = (png_bytes, px_w, px_h)
        return io.BytesIO(png_bytes), px_w, px_h


def html_to_pdf_bytes(html_content: str, title: str = "Offer Letter", watermark: str = "") -> bytes:
    """Convert rich HTML from the live editor into a crisp 4K-grade Letter-sized PDF."""
    parser = _HTMLToPdfBlocks()
    parser.feed(html_content or "<p></p>")
    parser.close()

    pdf = _OfferPDF(watermark=watermark)
    pdf.set_compression(True)
    pdf.set_title(title)
    pdf.set_creator("HackerRank OfferLetter Studio (2048px 4K PDF)")
    pdf.add_page()

    avail_w = pdf.w - pdf.l_margin - pdf.r_margin

    for block in parser.blocks:
        kind = block.get("kind", "p")
        align = block.get("align") or "left"

        if kind == "img":
            raw = resolve_image_bytes(block.get("src", ""))
            if raw:
                try:
                    img_stream, px_w, px_h = _prepare_4k_image_stream(raw)
                    req_w_mm = 54.0
                    w_str = str(block.get("width", ""))
                    m = re.match(r"(\d+)", w_str)
                    if m:
                        req_w_mm = max(20.0, min(avail_w, float(m.group(1)) * 0.264583))
                    img_h_mm = req_w_mm * (px_h / max(1, px_w))
                    x = pdf.l_margin
                    if align == "center":
                        x = pdf.l_margin + (avail_w - req_w_mm) / 2.0
                    elif align == "right":
                        x = pdf.w - pdf.r_margin - req_w_mm
                    pdf.image(img_stream, x=x, y=pdf.get_y(), w=req_w_mm)
                    pdf.set_y(pdf.get_y() + img_h_mm + 3.0)
                except Exception:
                    pass
            continue

        if kind == "hr":
            y = pdf.get_y() + 2.0
            pdf.set_draw_color(203, 213, 225)
            pdf.set_line_width(0.35)
            pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
            pdf.set_y(y + 4.0)
            continue

        if kind == "table":
            rows = block.get("rows", [])
            if not rows:
                continue
            col_count = max(len(r) for r in rows)
            col_w = avail_w / max(1, col_count)
            pdf.ln(1.5)
            for row in rows:
                is_header = any(c.get("kind") == "th" for c in row)
                cell_texts = [
                    _safe_text(pdf, "".join(run["text"] for run in cell.get("runs", [])).strip())
                    for cell in row
                ]
                while len(cell_texts) < col_count:
                    cell_texts.append("")
                pdf.set_font(pdf.font_family_name, "B" if is_header else "", 10.5)
                pdf.set_text_color(15, 23, 42)
                pdf.set_draw_color(203, 213, 225)
                pdf.set_fill_color(241, 245, 249) if is_header else pdf.set_fill_color(255, 255, 255)

                # Compute row height cleanly
                line_counts = [
                    max(1, len(pdf.multi_cell(col_w - 4, 5.5, txt, dry_run=True, output="LINES")))
                    for txt in cell_texts
                ]
                row_h = max(line_counts) * 5.5 + 3.0
                if pdf.get_y() + row_h > pdf.h - pdf.b_margin:
                    pdf.add_page()
                start_y = pdf.get_y()
                start_x = pdf.l_margin
                for idx, txt in enumerate(cell_texts):
                    cx = start_x + idx * col_w
                    pdf.set_xy(cx, start_y)
                    pdf.rect(cx, start_y, col_w, row_h, style="DF")
                    pdf.set_xy(cx + 2, start_y + 1.5)
                    pdf.multi_cell(col_w - 4, 5.5, txt, border=0, align="L")
                pdf.set_y(start_y + row_h)
            pdf.ln(3.0)
            continue

        runs = block.get("runs", [])
        if kind == "h1":
            pdf.ln(1.5)
            _render_runs_line(pdf, runs, 18.0, True, (15, 23, 42), align, 7.8)
            pdf.ln(1.5)
        elif kind == "h2":
            pdf.ln(2.0)
            _render_runs_line(pdf, runs, 13.5, True, (30, 58, 138), align, 6.5)
            pdf.ln(1.0)
        elif kind == "h3":
            pdf.ln(1.5)
            _render_runs_line(pdf, runs, 11.5, True, (51, 65, 85), align, 5.8)
            pdf.ln(0.5)
        elif kind in ("li_ul", "li_ol"):
            if pdf.get_y() + 6.5 > pdf.h - pdf.b_margin:
                pdf.add_page()
            saved_l = pdf.l_margin
            if kind == "li_ol":
                pdf.set_x(saved_l + 4.0)
                pdf.set_font(pdf.font_family_name, "B", 10.5)
                pdf.set_text_color(15, 23, 42)
                pdf.write(5.6, _safe_text(pdf, f"{block.get('num', 1)}. "))
            else:
                # Draw a crisp vector circle bullet so Linux/Vercel Helvetica never renders '*'
                bullet_x = saved_l + 5.6
                bullet_y = pdf.get_y() + 2.8
                pdf.set_fill_color(30, 41, 59)
                pdf.circle(bullet_x, bullet_y, 0.75, style="F")
            pdf.set_left_margin(saved_l + 9.0)
            pdf.set_x(saved_l + 9.0)
            _render_runs_line(pdf, runs, 10.5, False, (30, 41, 59), "left", 5.6)
            pdf.set_left_margin(saved_l)
            pdf.ln(0.8)
        else:
            _render_runs_line(pdf, runs, 10.5, False, (30, 41, 59), align, 5.6)
            pdf.ln(1.8)

    out = pdf.output()
    return bytes(out) if isinstance(out, (bytes, bytearray)) else out.encode("latin-1")
