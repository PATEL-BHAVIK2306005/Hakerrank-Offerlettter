"""Flask Blueprint for in-app SuperDoc DOCX editor, versioning, tags & letterheads.

No Docker, no ONLYOFFICE, no external editor server.
SuperDoc v2.43.1 (AGPL-3.0) JS & CSS are served locally from /static/vendor/superdoc/.
"""

from __future__ import annotations

import io
import os
from functools import wraps
from typing import Any, Callable

from flask import Blueprint, jsonify, redirect, render_template, request, send_file, session, url_for

from docs_store import (
    DOCS_MAX_BYTES,
    create_doc,
    delete_doc,
    duplicate_doc,
    get_doc,
    get_doc_bytes,
    list_docs,
    rename_doc,
    restore_version,
    save_new_version,
)
from docx_utils import (
    SAMPLE_WORD_MERGE_DATA,
    build_letterhead_docx_from_source,
    build_starter_docxtpl_bytes,
    create_blank_docx_bytes,
    docx_bytes_to_html,
    render_docxtpl_bytes,
    scan_docx_tags,
)
from storage import get_offer_by_id, upsert_offer

docs_bp = Blueprint("docs_bp", __name__)

SUPERDOC_VERSION = "2.43.1"


def _current_username() -> str:
    return (session.get("user") or session.get("username") or "studio").strip()


def _require_login(fn: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(fn)
    def wrapper(*args: Any, **kwargs: Any):
        if not session.get("authenticated"):
            if request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required."}), 401
            return redirect(url_for("login"))
        return fn(*args, **kwargs)

    return wrapper


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@docs_bp.route("/docs", methods=["GET"])
@_require_login
def docs_page():
    return render_template(
        "docs.html",
        superdoc_version=SUPERDOC_VERSION,
        max_upload_mb=DOCS_MAX_BYTES // (1024 * 1024),
        sample_data=SAMPLE_WORD_MERGE_DATA,
    )


@docs_bp.route("/docs/<doc_id>/edit", methods=["GET"])
@_require_login
def docs_editor_page(doc_id: str):
    rec = get_doc(doc_id)
    if not rec:
        return "Document not found.", 404
    return render_template(
        "docs_editor.html",
        doc=rec,
        superdoc_version=SUPERDOC_VERSION,
        user_name=session.get("full_name") or _current_username(),
        user_email=session.get("email") or f"{_current_username()}@local",
    )


# ---------------------------------------------------------------------------
# JSON & File APIs
# ---------------------------------------------------------------------------

@docs_bp.route("/api/docs", methods=["GET"])
@_require_login
def api_docs_list():
    kind = (request.args.get("kind") or "").strip().lower()
    return jsonify(
        {
            "docs": list_docs(kind=kind),
            "editor": f"superdoc@{SUPERDOC_VERSION}",
            "max_upload_mb": DOCS_MAX_BYTES // (1024 * 1024),
        }
    )


@docs_bp.route("/api/docs/create", methods=["POST"])
@_require_login
def api_docs_create():
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "Untitled Document").strip()
    letterhead_id = (data.get("letterhead_id") or "").strip()
    use_starter = bool(data.get("use_starter", False))

    if letterhead_id:
        try:
            lh_bytes, _, _ = get_doc_bytes(letterhead_id)
            raw = lh_bytes
        except FileNotFoundError:
            return jsonify({"error": "Selected letterhead not found."}), 404
        note = f"Created from letterhead {letterhead_id}"
    elif use_starter:
        raw = build_starter_docxtpl_bytes()
        note = "Created from HackerRank starter template"
    else:
        raw = create_blank_docx_bytes(title)
        note = "Created blank document"

    rec = create_doc(
        title=title,
        raw_bytes=raw,
        filename=f"{title}.docx",
        kind="document",
        letterhead_id=letterhead_id,
        created_by=_current_username(),
        note=note,
    )
    return jsonify({"ok": True, "doc": rec})


@docs_bp.route("/api/docs/upload", methods=["POST"])
@_require_login
def api_docs_upload():
    if "file" not in request.files:
        return jsonify({"error": "Please select a .docx file to upload."}), 400
    f = request.files["file"]
    fname = (f.filename or "").strip()
    raw = f.read()
    kind = (request.form.get("kind") or "document").strip().lower()
    if kind not in ("document", "letterhead"):
        kind = "document"
    title = (request.form.get("title") or os.path.splitext(os.path.basename(fname))[0] or "Uploaded Document").strip()
    try:
        rec = create_doc(
            title=title,
            raw_bytes=raw,
            filename=fname,
            kind=kind,
            created_by=_current_username(),
            note="Uploaded native .docx",
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "doc": rec, "tags": scan_docx_tags(raw, SAMPLE_WORD_MERGE_DATA)})


@docs_bp.route("/api/docs/<doc_id>/save", methods=["POST"])
@_require_login
def api_docs_save(doc_id: str):
    """Save an edited .docx Blob exported by SuperDoc in the browser as a new version."""
    note = "Saved from SuperDoc editor"
    fallback_title = ""
    fallback_filename = "document.docx"
    raw = b""
    if "file" in request.files:
        f = request.files["file"]
        raw = f.read()
        fallback_filename = (f.filename or "document.docx").strip()
        fallback_title = (request.form.get("title") or "").strip()
        note = (request.form.get("note") or note).strip()[:120]
    else:
        raw = request.get_data(cache=False, as_text=False) or b""
    if not raw:
        return jsonify({"error": "Empty .docx payload received."}), 400
    try:
        rec = save_new_version(doc_id, raw, note=note, saved_by=_current_username())
    except FileNotFoundError:
        # Handle ephemeral serverless /tmp instances gracefully by recreating the record under the same title
        try:
            rec = create_doc(
                title=fallback_title or os.path.splitext(os.path.basename(fallback_filename))[0] or "Saved Document",
                raw_bytes=raw,
                filename=fallback_filename,
                kind="document",
                created_by=_current_username(),
                note=note,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "doc": rec})


@docs_bp.route("/api/docs/<doc_id>/rename", methods=["POST"])
@_require_login
def api_docs_rename(doc_id: str):
    data = request.get_json(silent=True) or {}
    try:
        rec = rename_doc(doc_id, data.get("title") or "")
    except (ValueError, FileNotFoundError) as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"ok": True, "doc": rec})


@docs_bp.route("/api/docs/<doc_id>/duplicate", methods=["POST"])
@_require_login
def api_docs_duplicate(doc_id: str):
    data = request.get_json(silent=True) or {}
    try:
        rec = duplicate_doc(doc_id, new_title=(data.get("title") or "").strip(), actor=_current_username())
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    return jsonify({"ok": True, "doc": rec})


@docs_bp.route("/api/docs/<doc_id>", methods=["DELETE"])
@_require_login
def api_docs_delete(doc_id: str):
    if not delete_doc(doc_id):
        return jsonify({"error": "Document not found."}), 404
    return jsonify({"deleted": True})


@docs_bp.route("/api/docs/<doc_id>/download", methods=["GET"])
@_require_login
def api_docs_download(doc_id: str):
    ver_arg = request.args.get("version")
    ver = int(ver_arg) if ver_arg and ver_arg.isdigit() else None
    try:
        raw, rec, _ = get_doc_bytes(doc_id, version=ver)
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    as_attach = request.args.get("inline", "0") != "1"
    return send_file(
        io.BytesIO(raw),
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        as_attachment=as_attach,
        download_name=rec.get("filename") or f"{doc_id}.docx",
    )


@docs_bp.route("/api/docs/<doc_id>/preview-html", methods=["GET"])
@_require_login
def api_docs_preview_html(doc_id: str):
    """Read-only preview HTML for loading a saved SuperDoc file into the Send/Offer Studio without mutating the .docx."""
    try:
        raw, rec, ver = get_doc_bytes(doc_id)
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    return jsonify({"ok": True, "doc": rec, "version": ver, "html": docx_bytes_to_html(raw)})


@docs_bp.route("/api/docs/<doc_id>/versions", methods=["GET"])
@_require_login
def api_docs_versions(doc_id: str):
    rec = get_doc(doc_id)
    if not rec:
        return jsonify({"error": "Document not found."}), 404
    return jsonify(
        {
            "doc_id": doc_id,
            "current_version": rec["current_version"],
            "versions": list(reversed(rec.get("versions") or [])),
        }
    )


@docs_bp.route("/api/docs/<doc_id>/versions/<int:ver>/restore", methods=["POST"])
@_require_login
def api_docs_restore_version(doc_id: str, ver: int):
    try:
        rec = restore_version(doc_id, ver, actor=_current_username())
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    return jsonify({"ok": True, "doc": rec})


@docs_bp.route("/api/docs/<doc_id>/tags", methods=["GET", "POST"])
@_require_login
def api_docs_tags(doc_id: str):
    try:
        raw, rec, ver = get_doc_bytes(doc_id)
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    payload = request.get_json(silent=True) or {}
    merge_data = payload.get("merge_data") if request.method == "POST" else SAMPLE_WORD_MERGE_DATA
    report = scan_docx_tags(raw, merge_data or {})
    return jsonify(
        {
            "doc_id": doc_id,
            "version": ver,
            "title": rec.get("title"),
            "sample_data": SAMPLE_WORD_MERGE_DATA,
            **report,
        }
    )


@docs_bp.route("/api/docs/<doc_id>/save-letterhead", methods=["POST"])
@_require_login
def api_docs_save_letterhead(doc_id: str):
    data = request.get_json(silent=True) or {}
    try:
        raw, rec, _ = get_doc_bytes(doc_id)
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    lh_bytes = build_letterhead_docx_from_source(raw)
    title = (data.get("title") or f"{rec.get('title', 'Letterhead')} (Letterhead)").strip()
    lh_rec = create_doc(
        title=title,
        raw_bytes=lh_bytes,
        filename=f"{title}.docx",
        kind="letterhead",
        created_by=_current_username(),
        note=f"Header/footer/margins extracted from {doc_id}",
    )
    return jsonify({"ok": True, "letterhead": lh_rec})


@docs_bp.route("/api/docs/<doc_id>/generate", methods=["POST"])
@_require_login
def api_docs_generate(doc_id: str):
    data = request.get_json(silent=True) or {}
    try:
        raw, rec, ver = get_doc_bytes(doc_id)
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    use_sample = bool(data.get("use_sample"))
    merge_data = dict(SAMPLE_WORD_MERGE_DATA if use_sample else (data.get("merge_data") or {}))
    rendered_bytes = render_docxtpl_bytes(raw, merge_data)
    cand = (merge_data.get("candidate_name") or "Candidate").strip()
    title = (data.get("title") or f"Offer - {cand}").strip()
    gen_rec = create_doc(
        title=title,
        raw_bytes=rendered_bytes,
        filename=f"Offer_Letter_{cand}.docx",
        kind="generated",
        letterhead_id=rec.get("letterhead_id") or "",
        created_by=_current_username(),
        note=f"Generated via docxtpl from {doc_id} v{ver}",
    )

    offer_id = data.get("offer_id")
    if offer_id:
        existing_offer = get_offer_by_id(offer_id)
        if existing_offer:
            m = dict(existing_offer.get("merge_data") or {})
            m["__generated_doc_id"] = gen_rec["id"]
            upsert_offer(
                offer_id=existing_offer["id"],
                candidate_name=existing_offer.get("candidate_name") or cand,
                candidate_email=existing_offer.get("candidate_email") or "",
                role_title=existing_offer.get("role_title") or "",
                company_name=existing_offer.get("company_name") or "",
                subject=existing_offer.get("subject") or "",
                template_html=existing_offer.get("template_html") or "",
                rendered_html=existing_offer.get("rendered_html") or "",
                merge_data=m,
                status=existing_offer.get("status") or "Draft",
                actor=_current_username(),
                version_note=f"Linked generated SuperDoc/docxtpl file {gen_rec['id']}",
            )
    return jsonify({"ok": True, "doc": gen_rec, "download_url": f"/api/docs/{gen_rec['id']}/download"})
