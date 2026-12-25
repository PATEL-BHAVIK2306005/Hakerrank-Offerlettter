"""Pytest tests for SuperDoc in-app DOCX editor open -> edit -> save milestone."""

from __future__ import annotations

import io
import os
import pytest
from docx import Document

from docs_store import DOCS_MAX_BYTES, validate_docx_upload


def _make_sample_docx(text: str = "Original line") -> bytes:
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "Header Company"
    doc.sections[0].footer.paragraphs[0].text = "Footer Confidential"
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture()
def isolated_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCS_STORAGE_DIR", str(tmp_path / "docs"))
    import app as app_mod

    app_mod.app.config["TESTING"] = True
    client = app_mod.app.test_client()
    with client.session_transaction() as sess:
        sess["authenticated"] = True
        sess["user"] = "superadmin"
        sess["username"] = "superadmin"
        sess["role_key"] = "super_admin"
    return client


def test_onlyoffice_and_docker_removed():
    root = os.path.dirname(os.path.dirname(__file__))
    assert not os.path.exists(os.path.join(root, "docker-compose.yml"))
    assert not os.path.exists(os.path.join(root, "onlyoffice"))
    assert not os.path.exists(os.path.join(root, "README_ONLYOFFICE.md"))
    assert os.path.isfile(os.path.join(root, "static", "vendor", "superdoc", "superdoc.min.js"))
    assert os.path.isfile(os.path.join(root, "static", "vendor", "superdoc", "superdoc.min.css"))


def test_rejects_legacy_doc_and_enforces_20mb():
    with pytest.raises(ValueError, match=r"Legacy \.doc"):
        validate_docx_upload("letter.doc", b"\xd0\xcf\x11\xe0")
    with pytest.raises(ValueError, match="20 MB"):
        validate_docx_upload("big.docx", b"PK" + b"\x00" * (DOCS_MAX_BYTES + 1))


def test_superdoc_open_edit_save_roundtrip(isolated_app):
    client = isolated_app
    # Static SuperDoc assets served locally from /static
    assert client.get("/static/vendor/superdoc/superdoc.min.js").status_code == 200
    assert client.get("/static/vendor/superdoc/superdoc.min.css").status_code == 200

    # Upload native .docx
    v1_bytes = _make_sample_docx("Hello Original")
    r_up = client.post(
        "/api/docs/upload",
        data={"file": (io.BytesIO(v1_bytes), "offer_real.docx"), "title": "Real Offer Test"},
        content_type="multipart/form-data",
    )
    assert r_up.status_code == 200, r_up.get_data(as_text=True)
    doc_id = r_up.get_json()["doc"]["id"]

    # Docs list page & editor page open inside app
    r_list = client.get("/docs")
    assert r_list.status_code == 200 and b"SuperDoc" in r_list.data
    r_edit = client.get(f"/docs/{doc_id}/edit")
    assert r_edit.status_code == 200
    assert b"/static/vendor/superdoc/superdoc.min.js" in r_edit.data
    assert b"ONLYOFFICE" not in r_edit.data

    # Inline download serves raw .docx for SuperDoc
    r_inline = client.get(f"/api/docs/{doc_id}/download?inline=1")
    assert r_inline.status_code == 200 and r_inline.data.startswith(b"PK")

    # Simulate SuperDoc browser export -> POST /api/docs/<id>/save -> stores v2
    v2_bytes = _make_sample_docx("Hello Edited In SuperDoc")
    r_save = client.post(
        f"/api/docs/{doc_id}/save",
        data={"file": (io.BytesIO(v2_bytes), "offer_real.docx"), "note": "Edited one word"},
        content_type="multipart/form-data",
    )
    assert r_save.status_code == 200
    assert r_save.get_json()["doc"]["current_version"] == 2

    # Download returns edited v2 with header/footer intact
    r_dl = client.get(f"/api/docs/{doc_id}/download")
    parsed = Document(io.BytesIO(r_dl.data))
    assert any("Hello Edited In SuperDoc" in p.text for p in parsed.paragraphs)
    assert parsed.sections[0].header.paragraphs[0].text == "Header Company"
    assert parsed.sections[0].footer.paragraphs[0].text == "Footer Confidential"

    # Restore v1 -> becomes v3
    r_res = client.post(f"/api/docs/{doc_id}/versions/1/restore")
    assert r_res.status_code == 200 and r_res.get_json()["doc"]["current_version"] == 3
