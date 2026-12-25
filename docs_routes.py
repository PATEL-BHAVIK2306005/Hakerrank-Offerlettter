"""Flask Blueprint for native ONLYOFFICE Docs Studio, Letterheads, Tags & PDF conversion."""

from __future__ import annotations

import io
import os
import secrets
from functools import wraps
from typing import Any, Callable, Dict, Optional, Tuple

import jwt
import requests
from flask import Blueprint, current_app, jsonify, redirect, render_template, request, send_file, session, url_for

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
    sign_file_token,
    verify_file_token,
)
from docx_utils import (
    SAMPLE_WORD_MERGE_DATA,
    build_letterhead_docx_from_source,
    build_starter_docxtpl_bytes,
    create_blank_docx_bytes,
    render_docxtpl_bytes,
    scan_docx_tags,
)
from storage import get_offer_by_id, upsert_offer

docs_bp = Blueprint("docs_bp", __name__)


def _oo_public_url() -> str:
    return os.getenv("ONLYOFFICE_URL", "http://127.0.0.1:8082").strip().rstrip("/")


def _oo_internal_url() -> str:
    return os.getenv("ONLYOFFICE_INTERNAL_URL", _oo_public_url()).strip().rstrip("/")


def _flask_internal_url() -> str:
    return os.getenv("FLASK_INTERNAL_URL", "http://host.docker.internal:5000").strip().rstrip("/")


def _oo_jwt_secret() -> str:
    return os.getenv("ONLYOFFICE_JWT_SECRET", "").strip()


def _file_token_secret() -> str:
    return _oo_jwt_secret() or str(current_app.secret_key)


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


def check_onlyoffice_health(timeout: float = 2.0) -> Dict[str, Any]:
    secret_set = bool(_oo_jwt_secret())
    url = _oo_internal_url()
    try:
        resp = requests.get(f"{url}/healthcheck", timeout=timeout)
        ok = resp.status_code == 200 and "true" in resp.text.lower()
        return {
            "running": ok,
            "url": _oo_public_url(),
            "jwt_configured": secret_set,
            "message": "ONLYOFFICE Docs is online." if ok else f"ONLYOFFICE healthcheck returned {resp.status_code}: {resp.text[:80]}",
        }
    except Exception:
        return {
            "running": False,
            "url": _oo_public_url(),
            "jwt_configured": secret_set,
            "message": (
                f"ONLYOFFICE Docs is not running at {_oo_public_url()}. "
                "Start Docker Desktop and run 'docker compose up -d' to launch the Word editor."
            ),
        }


def _extract_callback_payload() -> Tuple[Optional[Dict[str, Any]], str]:
    """Verify ONLYOFFICE callback JWT (Authorization header or JSON body token) before reading fields."""
    secret = _oo_jwt_secret()
    if not secret:
        return None, "ONLYOFFICE_JWT_SECRET is not configured in .env."

    raw_json = request.get_json(silent=True) or {}
    auth_header = (request.headers.get("Authorization") or "").strip()
    token = ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    elif isinstance(raw_json.get("token"), str) and raw_json.get("token"):
        token = raw_json["token"].strip()

    if not token:
        return None, "Missing JWT token in callback."

    try:
        decoded = jwt.decode(token, secret, algorithms=["HS256"])
    except jwt.InvalidTokenError as exc:
        return None, f"Invalid callback JWT: {exc}"

    # ONLYOFFICE may wrap the callback JSON under {"payload": {...}} in Authorization header mode
    if isinstance(decoded.get("payload"), dict):
        return decoded["payload"], ""
    return decoded, ""


def convert_docx_to_pdf_via_onlyoffice(doc_id: str, version: int, filename: str, title: str) -> bytes:
    """Convert native .docx to PDF via ONLYOFFICE POST /converter API with JWT."""
    secret = _oo_jwt_secret()
    if not secret:
        raise RuntimeError("ONLYOFFICE_JWT_SECRET is not set in .env.")

    health = check_onlyoffice_health(timeout=2.5)
    if not health.get("running"):
        raise RuntimeError(health["message"])

    file_tok = sign_file_token(doc_id, version, _file_token_secret(), purpose="onlyoffice_fetch", ttl_seconds=600)
    file_url = f"{_flask_internal_url()}/api/docs/file/{file_tok}"
    conv_payload = {
        "async": False,
        "filetype": "docx",
        "key": f"conv-{doc_id}-v{version}-{secrets.token_hex(4)}",
        "outputtype": "pdf",
        "title": filename,
        "url": file_url,
    }
    signed = jwt.encode(conv_payload, secret, algorithm="HS256")
    resp = requests.post(
        f"{_oo_internal_url()}/converter",
        json={"token": signed},
        headers={"Authorization": f"Bearer {signed}", "Content-Type": "application/json"},
        timeout=60,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"ONLYOFFICE converter HTTP {resp.status_code}: {resp.text[:200]}")
    data = resp.json()
    if data.get("error"):
        raise RuntimeError(f"ONLYOFFICE converter error code {data.get('error')}")
    pdf_url = data.get("fileUrl") or ""
    if not pdf_url:
        raise RuntimeError("ONLYOFFICE converter did not return a fileUrl.")
    pdf_resp = requests.get(pdf_url, timeout=60)
    if pdf_resp.status_code != 200 or not pdf_resp.content.startswith(b"%PDF"):
        raise RuntimeError("Failed to download converted PDF from ONLYOFFICE.")
    return pdf_resp.content


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

@docs_bp.route("/docs", methods=["GET"])
@_require_login
def docs_page():
    health = check_onlyoffice_health()
    return render_template(
        "docs.html",
        onlyoffice=health,
        max_upload_mb=DOCS_MAX_BYTES // (1024 * 1024),
        sample_data=SAMPLE_WORD_MERGE_DATA,
    )


@docs_bp.route("/docs/<doc_id>/edit", methods=["GET"])
@_require_login
def docs_editor_page(doc_id: str):
    rec = get_doc(doc_id)
    if not rec:
        return "Document not found.", 404
    health = check_onlyoffice_health()
    secret = _oo_jwt_secret()

    file_tok = sign_file_token(doc_id, rec["current_version"], _file_token_secret(), purpose="onlyoffice_fetch", ttl_seconds=3600)
    callback_tok = sign_file_token(doc_id, rec["current_version"], _file_token_secret(), purpose="onlyoffice_cb", ttl_seconds=3600)
    file_url = f"{_flask_internal_url()}/api/docs/file/{file_tok}"
    callback_url = f"{_flask_internal_url()}/api/docs/onlyoffice/callback?doc_id={doc_id}&cb={callback_tok}"

    editor_config: Dict[str, Any] = {
        "document": {
            "fileType": "docx",
            "key": rec["doc_key"],
            "title": rec["filename"],
            "url": file_url,
            "permissions": {
                "edit": True,
                "download": True,
                "print": True,
                "review": True,
                "comment": True,
                "fillForms": True,
            },
        },
        "documentType": "word",
        "editorConfig": {
            "mode": "edit",
            "callbackUrl": callback_url,
            "user": {
                "id": _current_username(),
                "name": session.get("full_name") or _current_username(),
            },
            "customization": {
                "autosave": True,
                "forcesave": True,
                "compactHeader": False,
                "features": {"spellcheck": {"mode": True}},
            },
        },
    }
    if secret:
        editor_config["token"] = jwt.encode(editor_config, secret, algorithm="HS256")

    return render_template(
        "docs_editor.html",
        doc=rec,
        onlyoffice=health,
        editor_config=editor_config,
        onlyoffice_api_js=f"{_oo_public_url()}/web-apps/apps/api/documents/api.js",
    )


# ---------------------------------------------------------------------------
# JSON APIs
# ---------------------------------------------------------------------------

@docs_bp.route("/api/docs/status", methods=["GET"])
@_require_login
def api_docs_status():
    health = check_onlyoffice_health()
    health["max_upload_mb"] = DOCS_MAX_BYTES // (1024 * 1024)
    return jsonify(health)


@docs_bp.route("/api/docs", methods=["GET"])
@_require_login
def api_docs_list():
    kind = (request.args.get("kind") or "").strip().lower()
    return jsonify({"docs": list_docs(kind=kind), "max_upload_mb": DOCS_MAX_BYTES // (1024 * 1024)})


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
    return send_file(
        io.BytesIO(raw),
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        as_attachment=True,
        download_name=rec.get("filename") or f"{doc_id}.docx",
    )


@docs_bp.route("/api/docs/<doc_id>/versions", methods=["GET"])
@_require_login
def api_docs_versions(doc_id: str):
    rec = get_doc(doc_id)
    if not rec:
        return jsonify({"error": "Document not found."}), 404
    return jsonify({"doc_id": doc_id, "current_version": rec["current_version"], "versions": list(reversed(rec.get("versions") or []))})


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
    return jsonify({"doc_id": doc_id, "version": ver, "title": rec.get("title"), "sample_data": SAMPLE_WORD_MERGE_DATA, **report})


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
                version_note=f"Linked generated ONLYOFFICE/docxtpl file {gen_rec['id']}",
            )
    return jsonify({"ok": True, "doc": gen_rec, "download_url": f"/api/docs/{gen_rec['id']}/download"})


@docs_bp.route("/api/docs/<doc_id>/export-pdf", methods=["POST"])
@_require_login
def api_docs_export_pdf(doc_id: str):
    try:
        _, rec, ver = get_doc_bytes(doc_id)
    except FileNotFoundError as exc:
        return jsonify({"error": str(exc)}), 404
    try:
        pdf_bytes = convert_docx_to_pdf_via_onlyoffice(doc_id, ver, rec["filename"], rec["title"])
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
    pdf_name = os.path.splitext(rec.get("filename") or doc_id)[0] + ".pdf"
    return send_file(io.BytesIO(pdf_bytes), mimetype="application/pdf", as_attachment=True, download_name=pdf_name)


# ---------------------------------------------------------------------------
# Signed file fetch (ONLYOFFICE container) + JWT-verified save callback
# ---------------------------------------------------------------------------

@docs_bp.route("/api/docs/file/<token>", methods=["GET"])
def api_docs_signed_file(token: str):
    try:
        claims = verify_file_token(token, _file_token_secret(), expected_purpose="onlyoffice_fetch")
    except jwt.ExpiredSignatureError:
        return jsonify({"error": "Signed file link expired."}), 401
    except jwt.InvalidTokenError as exc:
        return jsonify({"error": f"Invalid file token: {exc}"}), 403

    try:
        raw, rec, _ = get_doc_bytes(claims["doc_id"], version=claims.get("ver"))
    except FileNotFoundError:
        return jsonify({"error": "Document not found."}), 404
    return send_file(
        io.BytesIO(raw),
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        as_attachment=False,
        download_name=rec.get("filename") or "document.docx",
    )


@docs_bp.route("/api/docs/onlyoffice/callback", methods=["POST"])
def api_docs_onlyoffice_callback():
    payload, err = _extract_callback_payload()
    if err or payload is None:
        return jsonify({"error": 1, "message": err or "Unauthorized"}), 401

    status = int(payload.get("status") or 0)
    doc_id = (request.args.get("doc_id") or "").strip()
    if not doc_id:
        cb_tok = (request.args.get("cb") or "").strip()
        if cb_tok:
            try:
                cb_claims = verify_file_token(cb_tok, _file_token_secret(), expected_purpose="onlyoffice_cb")
                doc_id = str(cb_claims.get("doc_id") or "")
            except jwt.InvalidTokenError:
                return jsonify({"error": 1, "message": "Invalid callback doc token."}), 403

    if status in (2, 6):
        file_url = (payload.get("url") or "").strip()
        if not doc_id or not file_url:
            return jsonify({"error": 1, "message": "Missing doc_id or download url in save callback."}), 400
        try:
            dl = requests.get(file_url, timeout=30)
            if dl.status_code != 200 or not dl.content:
                return jsonify({"error": 1, "message": f"Failed downloading saved file ({dl.status_code})."}), 502
            note = "Force-saved from ONLYOFFICE" if status == 6 else "Saved & closed in ONLYOFFICE"
            users = payload.get("users") or []
            actor = str(users[0]) if users else "onlyoffice"
            save_new_version(doc_id, dl.content, note=note, saved_by=actor)
        except Exception as exc:
            return jsonify({"error": 1, "message": f"Save failed: {exc}"}), 500

    return jsonify({"error": 0})
