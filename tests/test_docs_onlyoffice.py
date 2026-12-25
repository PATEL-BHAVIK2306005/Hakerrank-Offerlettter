"""Pytest acceptance tests for native ONLYOFFICE DOCX Studio (20 MB limit)."""

from __future__ import annotations

import io
import os
import time
import zipfile
from unittest.mock import MagicMock, patch

import jwt
import pytest
from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from lxml import etree

import docs_store
from docs_store import DOCS_MAX_BYTES, list_xml_parts_summary, sign_file_token, validate_docx_upload
from docx_utils import build_letterhead_docx_from_source, render_docxtpl_bytes, scan_docx_tags

JWT_TEST_SECRET = "pytest-onlyoffice-secret-1234567890"


def _build_rich_test_docx() -> bytes:
    """Create a realistic .docx with logo header, page-number footer, table, custom font & tags in all parts."""
    doc = Document()
    sec = doc.sections[0]
    sec.top_margin = Inches(0.8)
    sec.bottom_margin = Inches(0.8)

    # Header with logo image + {{company_name}} tag
    hdr = sec.header
    p_hdr = hdr.paragraphs[0]
    logo_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static", "img", "hackerrank-logo.png")
    if os.path.isfile(logo_path):
        p_hdr.add_run().add_picture(logo_path, width=Inches(1.4))
    p_hdr.add_run("  {{company_name}} Official Header")

    # Footer with PAGE / NUMPAGES field + {{candidate_name}} tag
    ftr = sec.footer
    p_ftr = ftr.paragraphs[0]
    p_ftr.add_run("Confidential for {{candidate_name}} | Page ")
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.text = " PAGE "
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    r_pg = p_ftr.add_run()
    r_pg._r.append(fld_begin)
    r_pg._r.append(instr)
    r_pg._r.append(fld_end)

    # Body with custom font + tags + unknown tag
    p1 = doc.add_paragraph()
    r1 = p1.add_run("Dear {{candidate_name}}, welcome as {{role_title}}.")
    r1.font.name = "Georgia"
    r1.font.size = Pt(12)
    doc.add_paragraph("Custom field: {{custom_bonus_tag}}")

    # Table with tag
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Role"
    tbl.cell(0, 1).text = "{{role_title}}"
    tbl.cell(1, 0).text = "Institution"
    tbl.cell(1, 1).text = "{{institution}}"

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture()
def isolated_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_STORAGE_DIR", str(tmp_path / "docs"))
    monkeypatch.setenv("ONLYOFFICE_JWT_SECRET", JWT_TEST_SECRET)
    monkeypatch.setenv("ONLYOFFICE_INTERNAL_URL", "http://127.0.0.1:59999")
    monkeypatch.setenv("ONLYOFFICE_URL", "http://127.0.0.1:59999")

    import app as app_mod

    app_mod.app.config["TESTING"] = True
    client = app_mod.app.test_client()
    with client.session_transaction() as sess:
        sess["authenticated"] = True
        sess["user"] = "superadmin"
        sess["username"] = "superadmin"
        sess["role_key"] = "super_admin"
    return client, app_mod


def test_rejects_legacy_doc_and_invalid_files():
    with pytest.raises(ValueError, match=r"Legacy \.doc"):
        validate_docx_upload("old_letter.doc", b"\xd0\xcf\x11\xe0dummy")

    with pytest.raises(ValueError, match="Unsupported file type"):
        validate_docx_upload("notes.pdf", b"%PDF-1.4")

    with pytest.raises(ValueError, match="not a valid .docx archive"):
        validate_docx_upload("fake.docx", b"plain text not zip")

    with pytest.raises(ValueError, match="20 MB"):
        validate_docx_upload("huge.docx", b"PK" + b"\x00" * (DOCS_MAX_BYTES + 1))


def test_tag_scan_and_header_footer_replacement():
    raw = _build_rich_test_docx()
    before_parts = list_xml_parts_summary(raw)
    assert "word/header1.xml" in before_parts
    assert "word/footer1.xml" in before_parts

    scan = scan_docx_tags(raw, {"candidate_name": "Aarav Sharma", "role_title": "Campus Ambassador", "company_name": "HackerRank"})
    assert "candidate_name" in scan["detected"]
    assert "header" in scan["locations"]["company_name"]
    assert "footer" in scan["locations"]["candidate_name"]
    assert "body" in scan["locations"]["role_title"]
    assert "custom_bonus_tag" in scan["unknown"]
    assert "institution" in scan["missing"]

    rendered = render_docxtpl_bytes(
        raw,
        {
            "candidate_name": "Aarav Sharma",
            "role_title": "Campus Ambassador",
            "company_name": "HackerRank",
            "institution": "ITMBU",
            "custom_bonus_tag": "Bonus500",
        },
    )
    after_parts = list_xml_parts_summary(rendered)
    assert "word/header1.xml" in after_parts
    assert "word/footer1.xml" in after_parts

    with zipfile.ZipFile(io.BytesIO(rendered), "r") as zf:
        hdr_xml = zf.read("word/header1.xml").decode("utf-8")
        ftr_xml = zf.read("word/footer1.xml").decode("utf-8")
        doc_xml = zf.read("word/document.xml").decode("utf-8")
        assert "HackerRank Official Header" in hdr_xml
        assert "Confidential for Aarav Sharma" in ftr_xml
        assert "PAGE" in ftr_xml
        assert "Aarav Sharma" in doc_xml and "ITMBU" in doc_xml
        assert "{{" not in hdr_xml and "{{" not in ftr_xml and "{{" not in doc_xml


def test_letterhead_extract_and_reuse():
    raw = _build_rich_test_docx()
    lh = build_letterhead_docx_from_source(raw)
    lh_doc = Document(io.BytesIO(lh))
    assert all(not p.text.strip() for p in lh_doc.paragraphs)
    assert len(lh_doc.tables) == 0
    parts = list_xml_parts_summary(lh)
    assert "word/header1.xml" in parts and "word/footer1.xml" in parts


def test_upload_versions_restore_and_key_rotation(isolated_app):
    client, _ = isolated_app
    raw = _build_rich_test_docx()

    r_up = client.post(
        "/api/docs/upload",
        data={"file": (io.BytesIO(raw), "template.docx"), "title": "Main Template"},
        content_type="multipart/form-data",
    )
    assert r_up.status_code == 200, r_up.get_data(as_text=True)
    doc = r_up.get_json()["doc"]
    doc_id = doc["id"]
    key_v1 = doc["doc_key"]

    # Reject .doc via HTTP API
    r_bad = client.post(
        "/api/docs/upload",
        data={"file": (io.BytesIO(b"legacy"), "bad.doc")},
        content_type="multipart/form-data",
    )
    assert r_bad.status_code == 400 and "Legacy .doc" in r_bad.get_json()["error"]

    # Save v2 & verify key rotated
    updated_doc = Document(io.BytesIO(raw))
    updated_doc.add_paragraph("Edited line in v2")
    b2 = io.BytesIO()
    updated_doc.save(b2)
    saved_v2 = docs_store.save_new_version(doc_id, b2.getvalue(), note="v2 edit", saved_by="tester")
    assert saved_v2["current_version"] == 2
    assert saved_v2["doc_key"] != key_v1

    # Restore v1 -> becomes v3 with a brand-new key
    r_res = client.post(f"/api/docs/{doc_id}/versions/1/restore")
    assert r_res.status_code == 200
    doc_v3 = r_res.get_json()["doc"]
    assert doc_v3["current_version"] == 3
    assert doc_v3["doc_key"] != saved_v2["doc_key"]


def test_signed_file_url_and_callback_jwt(isolated_app):
    client, _ = isolated_app
    raw = _build_rich_test_docx()
    rec = docs_store.create_doc(title="CB Test", raw_bytes=raw, filename="cb.docx")
    doc_id = rec["id"]

    # Valid signed token works
    good_tok = sign_file_token(doc_id, 1, JWT_TEST_SECRET, ttl_seconds=120)
    r_ok = client.get(f"/api/docs/file/{good_tok}")
    assert r_ok.status_code == 200 and r_ok.data.startswith(b"PK")

    # Expired token rejected with 401
    exp_tok = jwt.encode(
        {"doc_id": doc_id, "ver": 1, "purpose": "onlyoffice_fetch", "exp": int(time.time()) - 10},
        JWT_TEST_SECRET,
        algorithm="HS256",
    )
    assert client.get(f"/api/docs/file/{exp_tok}").status_code == 401

    # Callback without JWT rejected with 401
    assert client.post(f"/api/docs/onlyoffice/callback?doc_id={doc_id}", json={"status": 2, "url": "http://example.com/f.docx"}).status_code == 401

    # Callback with valid JWT for status 2 and status 6 saves new versions and returns {"error": 0}
    for st in (6, 2):
        payload = {"status": st, "key": rec["doc_key"], "url": "http://127.0.0.1:8082/cache/saved.docx", "users": ["admin"]}
        tok = jwt.encode(payload, JWT_TEST_SECRET, algorithm="HS256")
        mock_resp = MagicMock(status_code=200, content=raw)
        with patch("docs_routes.requests.get", return_value=mock_resp):
            r_cb = client.post(
                f"/api/docs/onlyoffice/callback?doc_id={doc_id}",
                json={"token": tok},
                headers={"Authorization": f"Bearer {tok}"},
            )
        assert r_cb.status_code == 200 and r_cb.get_json() == {"error": 0}

    latest = docs_store.get_doc(doc_id)
    assert latest["current_version"] == 3


def test_onlyoffice_offline_graceful(isolated_app):
    client, _ = isolated_app
    raw = _build_rich_test_docx()
    rec = docs_store.create_doc(title="Offline Check", raw_bytes=raw, filename="off.docx")

    r_status = client.get("/api/docs/status")
    assert r_status.status_code == 200
    assert r_status.get_json()["running"] is False
    assert r_status.get_json()["max_upload_mb"] == 20

    r_page = client.get("/docs")
    assert r_page.status_code == 200 and b"ONLYOFFICE" in r_page.data

    r_pdf = client.post(f"/api/docs/{rec['id']}/export-pdf")
    assert r_pdf.status_code == 503 and "not running" in r_pdf.get_json()["error"].lower()
