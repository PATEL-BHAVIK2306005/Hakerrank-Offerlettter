"""Dual Word Engine (.docx) generator & importer for Offer Letter Studio.

Supports:
1. Engine 1 (OpenXML): Pure-Python HTML-to-DOCX & DOCX-to-HTML via lxml.
2. Engine 2 (docxtpl + python-docx): Official Word (.docx) template rendering with Jinja2 merge tags.
"""

from __future__ import annotations

import io
import os
import re
import zipfile
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
from docxtpl import DocxTemplate, InlineImage
from lxml import etree
from PIL import Image

from pdf_utils import resolve_image_bytes

_DOCX_HTML_SIZE_MAP = {
    "1": 15,  # 7.5pt
    "2": 18,  # 9pt
    "3": 21,  # 10.5pt
    "4": 24,  # 12pt
    "5": 29,  # 14.5pt
    "6": 36,  # 18pt
    "7": 48,  # 24pt
}

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
W = f"{{{W_NS}}}"


def _parse_inline_style(style_str: str) -> Dict[str, str]:
    styles: Dict[str, str] = {}
    for part in (style_str or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            styles[k.strip().lower()] = v.strip()
    return styles


def _css_color_to_hex(val: str) -> Optional[str]:
    if not val:
        return None
    val = val.strip().lower()
    if val.startswith("#"):
        hex_code = val[1:]
        if len(hex_code) == 3:
            hex_code = "".join(c * 2 for c in hex_code)
        if re.fullmatch(r"[0-9a-f]{6}", hex_code):
            return hex_code.upper()
    m = re.match(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", val)
    if m:
        r, g, b = (max(0, min(255, int(x))) for x in m.groups())
        return f"{r:02X}{g:02X}{b:02X}"
    named = {
        "black": "000000",
        "white": "FFFFFF",
        "red": "DC2626",
        "blue": "2563EB",
        "green": "16A34A",
        "gray": "6B7280",
        "grey": "6B7280",
        "navy": "1E3A8A",
    }
    return named.get(val)


def _css_size_to_half_points(val: str) -> Optional[int]:
    if not val:
        return None
    val = val.strip().lower()
    m = re.match(r"([\d.]+)\s*(pt|px)?", val)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2) or "px"
    pts = num if unit == "pt" else num * 0.75
    return max(12, min(144, int(round(pts * 2))))


class _HTMLToDocxParser(HTMLParser):
    """Parse rich HTML from contenteditable into structured blocks for DOCX."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: List[dict] = []
        self._style_stack: List[dict] = [{}]
        self._current_block: Optional[dict] = None
        self._list_stack: List[str] = []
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
            self._current_block = {"kind": kind, "align": align, "line_height": None, "runs": []}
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
        elif tag in ("s", "strike", "del"):
            new_style["strike"] = True

        if css.get("font-weight") in ("bold", "700", "600", "800"):
            new_style["bold"] = True
        if css.get("font-style") == "italic":
            new_style["italic"] = True
        if "underline" in css.get("text-decoration", ""):
            new_style["underline"] = True
        if "color" in css:
            c = _css_color_to_hex(css["color"])
            if c:
                new_style["color"] = c
        if "font-size" in css:
            sz = _css_size_to_half_points(css["font-size"])
            if sz:
                new_style["size"] = sz
        if "font-family" in css:
            fam = css["font-family"].split(",")[0].strip().strip("\"'")
            if fam:
                new_style["font"] = fam
        if tag == "font":
            if attr_map.get("color"):
                c = _css_color_to_hex(attr_map["color"])
                if c:
                    new_style["color"] = c
            if attr_map.get("size") in _DOCX_HTML_SIZE_MAP:
                new_style["size"] = _DOCX_HTML_SIZE_MAP[attr_map["size"]]
            if attr_map.get("face"):
                new_style["font"] = attr_map["face"].split(",")[0].strip()

        self._style_stack.append(new_style)

        align = css.get("text-align") or attr_map.get("align")
        if align not in ("left", "center", "right", "justify"):
            align = None
        lh_val: Optional[float] = None
        if css.get("line-height"):
            m_lh = re.match(r"^(\d+(?:\.\d+)?)$", css["line-height"].strip())
            if m_lh:
                lh_val = max(1.0, min(2.5, float(m_lh.group(1))))

        if tag in ("h1", "h2", "h3"):
            self._flush_block()
            self._current_block = {"kind": tag, "align": align, "line_height": lh_val, "runs": []}
        elif tag in ("p", "div", "blockquote"):
            if not self._in_cell:
                self._flush_block()
                self._current_block = {"kind": "p", "align": align, "line_height": lh_val, "runs": []}
            elif self._current_block is not None:
                if align:
                    self._current_block["align"] = align
                if lh_val is not None:
                    self._current_block["line_height"] = lh_val
        elif tag in ("ul", "ol"):
            self._flush_block()
            self._list_stack.append(tag)
        elif tag == "li":
            self._flush_block()
            list_type = self._list_stack[-1] if self._list_stack else "ul"
            self._current_block = {
                "kind": "li_ol" if list_type == "ol" else "li_ul",
                "align": align,
                "line_height": lh_val,
                "runs": [],
            }
        elif tag == "br":
            blk = self._ensure_block()
            blk["runs"].append({"text": "\n", "style": self._merged_style()})
        elif tag == "hr":
            self._flush_block()
            self.blocks.append({"kind": "hr", "runs": []})
        elif tag == "img":
            self._flush_block()
            self.blocks.append(
                {
                    "kind": "img",
                    "src": attr_map.get("src", ""),
                    "width": css.get("width") or attr_map.get("width") or "",
                    "align": align or "left",
                }
            )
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
        # Collapse pure-indentation whitespace outside runs
        text = re.sub(r"[ \t\r\n]+", " ", data)
        if text == " " and (self._current_block is None or not self._current_block["runs"]):
            return
        blk = self._ensure_block()
        blk["runs"].append({"text": text, "style": self._merged_style()})


def _build_run_xml(text: str, style: dict, default_bold: bool = False, default_size: Optional[int] = None, default_color: Optional[str] = None) -> str:
    rpr_parts: List[str] = []
    font = style.get("font") or "Calibri"
    rpr_parts.append(f'<w:rFonts w:ascii="{escape(font)}" w:hAnsi="{escape(font)}"/>')

    if style.get("bold") or default_bold:
        rpr_parts.append("<w:b/>")
    if style.get("italic"):
        rpr_parts.append("<w:i/>")
    if style.get("underline"):
        rpr_parts.append('<w:u w:val="single"/>')
    if style.get("strike"):
        rpr_parts.append("<w:strike/>")

    color = style.get("color") or default_color
    if color:
        rpr_parts.append(f'<w:color w:val="{escape(color)}"/>')

    size = style.get("size") or default_size
    if size:
        rpr_parts.append(f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>')

    rpr = f"<w:rPr>{''.join(rpr_parts)}</w:rPr>"

    parts = text.split("\n")
    xml_chunks: List[str] = []
    for idx, chunk in enumerate(parts):
        if idx > 0:
            xml_chunks.append("<w:br/>")
        if chunk:
            xml_chunks.append(f'<w:t xml:space="preserve">{escape(chunk)}</w:t>')
    if not xml_chunks:
        return ""
    return f"<w:r>{rpr}{''.join(xml_chunks)}</w:r>"


def _build_paragraph_xml(block: dict) -> str:
    kind = block.get("kind", "p")
    align = block.get("align")
    ppr_parts: List[str] = []

    default_bold = False
    default_size: Optional[int] = 22  # 11pt
    default_color: Optional[str] = None

    if kind == "h1":
        ppr_parts.append('<w:pStyle w:val="Heading1"/>')
        ppr_parts.append('<w:spacing w:before="240" w:after="120"/>')
        default_bold = True
        default_size = 36
        default_color = "1E293B"
    elif kind == "h2":
        ppr_parts.append('<w:pStyle w:val="Heading2"/>')
        ppr_parts.append('<w:spacing w:before="200" w:after="100"/>')
        default_bold = True
        default_size = 28
        default_color = "1E3A8A"
    elif kind == "h3":
        ppr_parts.append('<w:pStyle w:val="Heading3"/>')
        ppr_parts.append('<w:spacing w:before="160" w:after="80"/>')
        default_bold = True
        default_size = 24
        default_color = "334155"
    elif kind in ("li_ul", "li_ol"):
        num_id = "1" if kind == "li_ul" else "2"
        ppr_parts.append(f'<w:numPr><w:ilvl w:val="0"/><w:numId w:val="{num_id}"/></w:numPr>')
        ppr_parts.append('<w:spacing w:after="80"/>')
    elif kind == "th":
        default_bold = True
        ppr_parts.append('<w:spacing w:after="60"/>')
    elif kind == "hr":
        return (
            '<w:p><w:pPr><w:pBdr>'
            '<w:bottom w:val="single" w:sz="6" w:space="4" w:color="CBD5E1"/>'
            '</w:pBdr><w:spacing w:before="120" w:after="120"/></w:pPr></w:p>'
        )
    else:
        lh_twips = int(round(240 * float(block.get("line_height") or 1.15)))
        ppr_parts.append(f'<w:spacing w:after="100" w:line="{lh_twips}" w:lineRule="auto"/>')

    if align == "justify":
        ppr_parts.append('<w:jc w:val="both"/>')
    elif align in ("left", "center", "right"):
        ppr_parts.append(f'<w:jc w:val="{align}"/>')

    ppr = f"<w:pPr>{''.join(ppr_parts)}</w:pPr>" if ppr_parts else ""
    runs_xml = "".join(
        _build_run_xml(
            r["text"],
            r.get("style", {}),
            default_bold=default_bold,
            default_size=default_size,
            default_color=default_color,
        )
        for r in block.get("runs", [])
    )
    return f"<w:p>{ppr}{runs_xml}</w:p>"


def _build_table_xml(rows: List[List[dict]]) -> str:
    tr_xml: List[str] = []
    for row in rows:
        tc_xml: List[str] = []
        for cell_block in row:
            shading = '<w:shd w:val="clear" w:color="auto" w:fill="F1F5F9"/>' if cell_block.get("kind") == "th" else ""
            tc_pr = (
                "<w:tcPr>"
                '<w:tcMar><w:top w:w="100" w:type="dxa"/><w:bottom w:w="100" w:type="dxa"/>'
                '<w:left w:w="140" w:type="dxa"/><w:right w:w="140" w:type="dxa"/></w:tcMar>'
                f"{shading}</w:tcPr>"
            )
            tc_xml.append(f"<w:tc>{tc_pr}{_build_paragraph_xml(cell_block)}</w:tc>")
        tr_xml.append(f"<w:tr>{''.join(tc_xml)}</w:tr>")

    tbl_pr = (
        "<w:tblPr>"
        '<w:tblW w:w="9360" w:type="dxa"/>'
        "<w:tblBorders>"
        '<w:top w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:left w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:bottom w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:right w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        "</w:tblBorders>"
        "</w:tblPr>"
    )
    return f"<w:tbl>{tbl_pr}{''.join(tr_xml)}</w:tbl>"


def _build_image_paragraph_xml(rid: str, cx_emu: int, cy_emu: int, align: str = "left", doc_pr_id: int = 1) -> str:
    jc = f'<w:pPr><w:jc w:val="{align}"/></w:pPr>' if align in ("left", "center", "right") else ""
    return (
        f"<w:p>{jc}<w:r><w:drawing>"
        f'<wp:inline xmlns:wp="{WP_NS}" distT="0" distB="0" distL="0" distR="0">'
        f'<wp:extent cx="{cx_emu}" cy="{cy_emu}"/>'
        f'<wp:docPr id="{doc_pr_id}" name="Logo{doc_pr_id}"/>'
        f'<a:graphic xmlns:a="{A_NS}">'
        f'<a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        f'<pic:pic xmlns:pic="{PIC_NS}">'
        f'<pic:nvPicPr><pic:cNvPr id="{doc_pr_id}" name="Logo{doc_pr_id}.png"/><pic:cNvPicPr/></pic:nvPicPr>'
        f'<pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>'
        f'<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx_emu}" cy="{cy_emu}"/></a:xfrm>'
        f'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr>'
        f"</pic:pic></a:graphicData></a:graphic>"
        "</wp:inline></w:drawing></w:r></w:p>"
    )


def html_to_docx_bytes(html_content: str, title: str = "Offer Letter", page_margin: str = "normal") -> bytes:
    """Engine 1 (OpenXML): Convert rich HTML content into a valid Microsoft Word (.docx) byte buffer."""
    parser = _HTMLToDocxParser()
    parser.feed(html_content or "<p></p>")
    parser.close()

    media_files: List[Tuple[str, str, bytes]] = []
    body_parts: List[str] = []
    consecutive_blanks = 0
    for block in parser.blocks:
        if block["kind"] == "table":
            consecutive_blanks = 0
            body_parts.append(_build_table_xml(block["rows"]))
        elif block["kind"] == "img":
            consecutive_blanks = 0
            raw = resolve_image_bytes(block.get("src", ""))
            if raw:
                try:
                    png_buf = io.BytesIO()
                    with Image.open(io.BytesIO(raw)) as im:
                        im.convert("RGBA").save(png_buf, format="PNG")
                        px_w, px_h = im.size
                    img_idx = len(media_files) + 1
                    rid = f"rIdImg{img_idx}"
                    filename = f"media/image{img_idx}.png"
                    media_files.append((rid, filename, png_buf.getvalue()))

                    req_px = 200.0
                    m = re.match(r"(\d+)", str(block.get("width", "")))
                    if m:
                        req_px = max(40.0, min(580.0, float(m.group(1))))
                    cx_emu = int(req_px * 9525)
                    cy_emu = int(cx_emu * (px_h / max(1, px_w)))
                    body_parts.append(
                        _build_image_paragraph_xml(
                            rid, cx_emu, cy_emu, align=block.get("align", "left"), doc_pr_id=img_idx
                        )
                    )
                except Exception:
                    pass
        else:
            if block.get("kind") == "p":
                plain = "".join(r.get("text", "") for r in block.get("runs", [])).replace("\u00a0", " ").strip()
                if not plain:
                    consecutive_blanks += 1
                    if consecutive_blanks > 1 or not body_parts:
                        continue
                else:
                    consecutive_blanks = 0
            else:
                consecutive_blanks = 0
            body_parts.append(_build_paragraph_xml(block))

    if not body_parts:
        body_parts.append("<w:p><w:r><w:t></w:t></w:r></w:p>")

    mar_map = {
        "compact": 720,
        "wide": 1440,
        "normal": 1080,
    }
    mar = mar_map.get((page_margin or "normal").strip().lower(), 1080)

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}">'
        "<w:body>"
        f"{''.join(body_parts)}"
        '<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
        f'<w:pgMar w:top="{mar}" w:right="{mar}" w:bottom="{mar}" w:left="{mar}"/></w:sectPr>'
        "</w:body></w:document>"
    )

    content_types_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-officedocument.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Default Extension="png" ContentType="image/png"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '<Override PartName="/word/styles.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        '<Override PartName="/word/numbering.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>'
        '<Override PartName="/docProps/core.xml" '
        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        "</Types>"
    )

    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
        'Target="docProps/core.xml"/>'
        "</Relationships>"
    )

    img_rels = "".join(
        f'<Relationship Id="{rid}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
        f'Target="{fname}"/>'
        for rid, fname, _ in media_files
    )
    doc_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'
        '<Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" '
        'Target="numbering.xml"/>'
        f"{img_rels}"
        "</Relationships>"
    )

    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:styles xmlns:w="{W_NS}">'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        '<w:name w:val="Normal"/><w:qFormat/>'
        '<w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/><w:sz w:val="22"/></w:rPr>'
        "</w:style>"
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:qFormat/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:basedOn w:val="Normal"/><w:qFormat/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Heading3"><w:name w:val="heading 3"/><w:basedOn w:val="Normal"/><w:qFormat/></w:style>'
        "</w:styles>"
    )

    numbering_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:numbering xmlns:w="{W_NS}">'
        '<w:abstractNum w:abstractNumId="0">'
        '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/>'
        '<w:lvlText w:val="•"/><w:lvlJc w:val="left"/>'
        '<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl>'
        "</w:abstractNum>"
        '<w:abstractNum w:abstractNumId="1">'
        '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/>'
        '<w:lvlText w:val="%1."/><w:lvlJc w:val="left"/>'
        '<w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:lvl>'
        "</w:abstractNum>"
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>'
        '<w:num w:numId="2"><w:abstractNumId w:val="1"/></w:num>'
        "</w:numbering>"
    )

    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{escape(title)}</dc:title>"
        "<dc:creator>OfferLetter Studio</dc:creator>"
        "</cp:coreProperties>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("docProps/core.xml", core_xml)
        zf.writestr("word/document.xml", document_xml)
        zf.writestr("word/_rels/document.xml.rels", doc_rels_xml)
        zf.writestr("word/styles.xml", styles_xml)
        zf.writestr("word/numbering.xml", numbering_xml)
        for _, fname, raw_png in media_files:
            zf.writestr(f"word/{fname}", raw_png)
    return buf.getvalue()


def docx_bytes_to_html(docx_bytes: bytes) -> str:
    """Import a Microsoft Word (.docx) file into clean HTML for the live editor."""
    with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
        doc_xml = zf.read("word/document.xml")

    root = etree.fromstring(doc_xml)
    body = root.find(f"{W}body")
    if body is None:
        return "<p></p>"

    html_parts: List[str] = []

    def render_paragraph(p_el: etree._Element) -> str:
        ppr = p_el.find(f"{W}pPr")
        style_val = ""
        align_css = ""
        is_list = False
        if ppr is not None:
            pstyle = ppr.find(f"{W}pStyle")
            if pstyle is not None:
                style_val = (pstyle.get(f"{W}val") or "").lower()
            jc = ppr.find(f"{W}jc")
            if jc is not None:
                val = jc.get(f"{W}val")
                if val == "both":
                    val = "justify"
                if val in ("left", "center", "right", "justify"):
                    align_css = f' style="text-align: {val};"'
            if ppr.find(f"{W}numPr") is not None:
                is_list = True

        run_html: List[str] = []
        for r_el in p_el.findall(f".//{W}r"):
            rpr = r_el.find(f"{W}rPr")
            bold = italic = underline = strike = False
            color = None
            if rpr is not None:
                bold = rpr.find(f"{W}b") is not None
                italic = rpr.find(f"{W}i") is not None
                underline = rpr.find(f"{W}u") is not None
                strike = rpr.find(f"{W}strike") is not None
                c_el = rpr.find(f"{W}color")
                if c_el is not None:
                    c_val = c_el.get(f"{W}val")
                    if c_val and c_val.lower() != "auto":
                        color = f"#{c_val}"

            texts: List[str] = []
            for child in r_el:
                if child.tag == f"{W}t" and child.text:
                    texts.append(escape(child.text))
                elif child.tag == f"{W}br":
                    texts.append("<br>")
                elif child.tag == f"{W}tab":
                    texts.append("&nbsp;&nbsp;&nbsp;&nbsp;")
            chunk = "".join(texts)
            if not chunk:
                continue
            if color:
                chunk = f'<span style="color: {color};">{chunk}</span>'
            if bold:
                chunk = f"<strong>{chunk}</strong>"
            if italic:
                chunk = f"<em>{chunk}</em>"
            if underline:
                chunk = f"<u>{chunk}</u>"
            if strike:
                chunk = f"<s>{chunk}</s>"
            run_html.append(chunk)

        inner = "".join(run_html) or "<br>"
        if is_list:
            return f"<li>{inner}</li>"
        if "heading1" in style_val or style_val == "title":
            return f"<h1{align_css}>{inner}</h1>"
        if "heading2" in style_val:
            return f"<h2{align_css}>{inner}</h2>"
        if "heading3" in style_val:
            return f"<h3{align_css}>{inner}</h3>"
        return f"<p{align_css}>{inner}</p>"

    in_ul = False
    for child in body:
        if child.tag == f"{W}p":
            rendered = render_paragraph(child)
            if rendered.startswith("<li>"):
                if not in_ul:
                    html_parts.append("<ul>")
                    in_ul = True
                html_parts.append(rendered)
            else:
                if in_ul:
                    html_parts.append("</ul>")
                    in_ul = False
                html_parts.append(rendered)
        elif child.tag == f"{W}tbl":
            if in_ul:
                html_parts.append("</ul>")
                in_ul = False
            rows_html: List[str] = []
            for tr in child.findall(f"{W}tr"):
                cells_html: List[str] = []
                for tc in tr.findall(f"{W}tc"):
                    cell_p = [render_paragraph(p) for p in tc.findall(f"{W}p")]
                    cells_html.append(f"<td>{''.join(cell_p) or '<p></p>'}</td>")
                rows_html.append(f"<tr>{''.join(cells_html)}</tr>")
            html_parts.append(f"<table><tbody>{''.join(rows_html)}</tbody></table>")

    if in_ul:
        html_parts.append("</ul>")

    return "".join(html_parts) or "<p></p>"


# ---------------------------------------------------------------------------
# Engine 2 (docxtpl + python-docx): Official Word (.docx) Template Engine
# ---------------------------------------------------------------------------

STANDARD_WORD_MERGE_KEYS = (
    "offer_date",
    "candidate_name",
    "greeting_name",
    "candidate_email",
    "role_title",
    "department",
    "institution",
    "company_name",
    "salary",
    "start_date",
    "location",
    "expiry_date",
    "hr_name",
    "hr_title",
    "hr_email",
)


def inspect_docxtpl_bytes(template_bytes: bytes) -> Dict[str, Any]:
    """Inspect a .docx template using python-docx & docxtpl and return variables + stats."""
    if not template_bytes:
        raise ValueError("Empty .docx file.")
    doc = Document(io.BytesIO(template_bytes))
    tpl = DocxTemplate(io.BytesIO(template_bytes))
    try:
        variables = sorted(str(v) for v in (tpl.get_undeclared_template_variables() or set()))
    except Exception:
        variables = []

    paragraphs = [p.text.strip() for p in doc.paragraphs if (p.text or "").strip()]
    return {
        "variables": variables,
        "paragraph_count": len(paragraphs),
        "table_count": len(doc.tables),
        "preview_snippet": " ".join(paragraphs[:3])[:220],
    }


def render_docxtpl_bytes(template_bytes: bytes, merge_data: Optional[Dict[str, Any]] = None) -> bytes:
    """Engine 2 (docxtpl): Render an uploaded .docx template preserving headers, logos, tables & styles."""
    if not template_bytes:
        raise ValueError("Uploaded Word template is empty.")

    tpl = DocxTemplate(io.BytesIO(template_bytes))
    ctx: Dict[str, Any] = {k: "" for k in STANDARD_WORD_MERGE_KEYS}
    for k, v in (merge_data or {}).items():
        ctx[str(k)] = "" if v is None else str(v)

    if not ctx.get("greeting_name") and ctx.get("candidate_name"):
        ctx["greeting_name"] = ctx["candidate_name"].split()[0]

    # Ensure every template variable exists cleanly in context so Jinja never raises UndefinedError
    try:
        undeclared = tpl.get_undeclared_template_variables() or set()
    except Exception:
        undeclared = set()

    logo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "img", "hackerrank-logo.png")
    for var_name in undeclared:
        if var_name == "company_logo" and os.path.isfile(logo_path):
            ctx[var_name] = InlineImage(tpl, logo_path, width=Inches(2.0))
        elif var_name not in ctx:
            ctx[var_name] = ""

    tpl.render(ctx)
    out = io.BytesIO()
    tpl.save(out)
    return out.getvalue()


def build_starter_docxtpl_bytes() -> bytes:
    """Use python-docx to build a crisp starter HackerRank .docx template with docxtpl {{tags}}."""
    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Inches(0.65)
        sec.bottom_margin = Inches(0.65)
        sec.left_margin = Inches(0.75)
        sec.right_margin = Inches(0.75)

    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Calibri"
    normal_style.font.size = Pt(11)
    normal_style.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)

    logo_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "img", "hackerrank-logo.png")
    if os.path.isfile(logo_path):
        p_logo = doc.add_paragraph()
        p_logo.paragraph_format.space_after = Pt(4)
        p_logo.add_run().add_picture(logo_path, width=Inches(2.0))

    p_addr = doc.add_paragraph("184, Old Madras Rd, Indiranagar, Bengaluru 560038 · https://hackerrank.com/")
    p_addr.paragraph_format.space_after = Pt(10)
    for r in p_addr.runs:
        r.font.size = Pt(9.5)
        r.font.color.rgb = RGBColor(0x47, 0x55, 0x69)

    p_date = doc.add_paragraph()
    p_date.paragraph_format.space_after = Pt(6)
    p_date.add_run("Date: ").bold = True
    p_date.add_run("{{offer_date}}")

    p_to = doc.add_paragraph()
    p_to.paragraph_format.space_after = Pt(6)
    p_to.add_run("To,\n").bold = True
    p_to.add_run("{{candidate_name}}").bold = True

    p_sub = doc.add_paragraph()
    p_sub.paragraph_format.space_after = Pt(8)
    p_sub.add_run("Subject: ").bold = True
    p_sub.add_run("Offer Letter - {{company_name}} {{department}}")

    p_dear = doc.add_paragraph()
    p_dear.paragraph_format.space_after = Pt(6)
    p_dear.add_run("Dear ")
    p_dear.add_run("{{greeting_name}}").bold = True
    p_dear.add_run(",")

    p_intro = doc.add_paragraph(
        "We are pleased to inform you that you have been selected as a {{role_title}} "
        "for the {{company_name}} {{department}} at {{institution}}."
    )
    p_intro.paragraph_format.space_after = Pt(6)

    p_role = doc.add_paragraph(
        "As the {{role_title}}, you will lead the {{company_name}} Campus Crew Community at your institution "
        "and serve as the primary point of contact between {{company_name}} and your campus."
    )
    p_role.paragraph_format.space_after = Pt(6)

    p_hdr = doc.add_paragraph()
    p_hdr.paragraph_format.space_before = Pt(4)
    p_hdr.paragraph_format.space_after = Pt(4)
    r_hdr = p_hdr.add_run("Roles & Responsibilities:")
    r_hdr.bold = True

    for item in (
        "Lead and manage the {{company_name}} Campus Crew.",
        "Organize and execute coding contests, workshops, hackathons, and awareness sessions.",
        "Drive student participation in {{company_name}} challenges and initiatives.",
        "Coordinate with the {{company_name}} team to plan and report campus activities.",
    ):
        pb = doc.add_paragraph(item, style="List Bullet")
        pb.paragraph_format.space_after = Pt(2)

    p_close = doc.add_paragraph(
        "Congratulations and welcome to the {{company_name}} {{department}}."
    )
    p_close.paragraph_format.space_before = Pt(6)
    p_close.paragraph_format.space_after = Pt(10)

    p_sign = doc.add_paragraph()
    p_sign.paragraph_format.space_after = Pt(2)
    p_sign.add_run("Best regards,\n")
    p_sign.add_run("{{hr_name}}\n").bold = True
    p_sign.add_run("{{hr_title}}\n{{company_name}}")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def generate_dual_word_docx(
    *,
    engine: str = "auto",
    html_content: str = "",
    merge_data: Optional[Dict[str, Any]] = None,
    template_bytes: Optional[bytes] = None,
    title: str = "Offer Letter",
    page_margin: str = "normal",
) -> Tuple[bytes, str]:
    """Unified Dual Word Engine: routes between docxtpl (.docx template) & OpenXML (HTML)."""
    mode = (engine or "auto").strip().lower()
    if mode in ("docxtpl", "template") or (mode == "auto" and template_bytes):
        if not template_bytes:
            raise ValueError("No Word (.docx) template selected for docxtpl engine.")
        return render_docxtpl_bytes(template_bytes, merge_data), "docxtpl"
    return html_to_docx_bytes(html_content, title=title, page_margin=page_margin), "openxml"


# ---------------------------------------------------------------------------
# Phase 2 helpers: Native DOCX tag scanner (body/tables/headers/footers),
# blank document creator, and reusable Letterhead extractor.
# ---------------------------------------------------------------------------

SAMPLE_WORD_MERGE_DATA: Dict[str, str] = {
    "offer_date": "25th December, 2026",
    "candidate_name": "Aarav Sharma",
    "greeting_name": "Aarav",
    "candidate_email": "aarav.sharma@example.edu",
    "role_title": "Campus Ambassador",
    "department": "Campus Crew",
    "institution": "ITM SLS Baroda University",
    "company_name": "HackerRank",
    "salary": "INR 25,000 / month",
    "start_date": "1st February, 2027",
    "location": "Bengaluru / Remote",
    "expiry_date": "5th January, 2027",
    "hr_name": "Sanskruti Joshi",
    "hr_title": "Marketing Specialist",
    "hr_email": "campuscrew@hackerrank.com",
}


def _extract_tags_from_xml_bytes(xml_bytes: bytes) -> List[str]:
    """Extract {{tag}} placeholders even when Word splits runs inside a paragraph."""
    try:
        root = etree.fromstring(xml_bytes)
    except Exception:
        return []
    found: set[str] = set()
    # Concatenate text within every paragraph (<w:p>) so split XML runs don't hide tags
    for p_el in root.findall(f".//{W}p"):
        txt = "".join(t.text or "" for t in p_el.findall(f".//{W}t"))
        for m in re.findall(r"\{\{\s*([a-zA-Z_][a-zA-Z0-9_]*)\s*\}\}", txt):
            found.add(m)
    return sorted(found)


def scan_docx_tags(raw_bytes: bytes, merge_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Scan body, tables, headers, and footers of a .docx file for {{merge_tags}}."""
    locations: Dict[str, List[str]] = {}
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        for name in sorted(zf.namelist()):
            if name == "word/document.xml":
                loc = "body"
            elif re.match(r"word/header\d*\.xml$", name):
                loc = "header"
            elif re.match(r"word/footer\d*\.xml$", name):
                loc = "footer"
            else:
                continue
            for tag in _extract_tags_from_xml_bytes(zf.read(name)):
                locations.setdefault(tag, [])
                if loc not in locations[tag]:
                    locations[tag].append(loc)

    # Also cross-check with docxtpl AST parser (catches Jinja filters/expressions)
    try:
        tpl = DocxTemplate(io.BytesIO(raw_bytes))
        for tag in tpl.get_undeclared_template_variables() or set():
            t = str(tag).strip()
            if t:
                locations.setdefault(t, ["body"])
    except Exception:
        pass

    detected = sorted(locations.keys())
    known_set = set(STANDARD_WORD_MERGE_KEYS) | {"company_logo"}
    unknown = [t for t in detected if t not in known_set]
    known = [t for t in detected if t in known_set]

    provided = merge_data or {}
    missing = [
        t
        for t in known
        if t != "company_logo" and not str(provided.get(t) or "").strip()
    ]
    return {
        "detected": detected,
        "known": known,
        "unknown": unknown,
        "missing": missing,
        "locations": locations,
    }


def create_blank_docx_bytes(title: str = "New Document") -> bytes:
    """Create a clean blank .docx with sensible Letter margins for ONLYOFFICE editing."""
    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Inches(0.75)
        sec.bottom_margin = Inches(0.75)
        sec.left_margin = Inches(0.85)
        sec.right_margin = Inches(0.85)
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Calibri"
    normal_style.font.size = Pt(11)
    p = doc.add_paragraph(title or "")
    if p.runs:
        p.runs[0].bold = True
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def build_letterhead_docx_from_source(source_bytes: bytes) -> bytes:
    """Keep headers, footers, margins, page size, orientation, styles & logos intact; clear body content only."""
    doc = Document(io.BytesIO(source_bytes))
    body = doc.element.body
    # Remove all body children EXCEPT the final <w:sectPr> (which owns headers, footers, margins & page setup)
    for child in list(body):
        if child.tag != f"{W}sectPr":
            body.remove(child)
    # Add one empty starter paragraph so the resulting .docx opens cleanly in Word & ONLYOFFICE
    new_p = etree.Element(f"{W}p")
    sect_pr = body.find(f"{W}sectPr")
    if sect_pr is not None:
        body.insert(body.index(sect_pr), new_p)
    else:
        body.append(new_p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()

