"""Offer Letter Studio — Flask backend for live Word editing, DOCX I/O, and SMTP sharing."""

from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import html
import json
import mimetypes
import os
import re
import secrets
import shutil
import smtplib
import ssl
import time
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from functools import wraps
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse

from flask import Flask, g, jsonify, make_response, redirect, render_template, request, send_file, session, url_for
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash

import io

from auth_security import (
    ALL_PERMISSIONS,
    LOCKOUT_MINUTES,
    MAX_LOGIN_ATTEMPTS,
    REMEMBER_DEVICE_SECONDS,
    build_otpauth_uri,
    compute_html_diff,
    decrypt_secret_json,
    encrypt_secret_json,
    generate_email_otp,
    generate_totp_secret,
    has_locked_clause_modification,
    is_ip_allowed,
    run_preflight_checks,
    sign_remember_token,
    verify_remember_token,
    verify_totp,
)
from docx_utils import (
    build_starter_docxtpl_bytes,
    docx_bytes_to_html,
    generate_dual_word_docx,
    html_to_docx_bytes,
    inspect_docxtpl_bytes,
)
from pdf_utils import html_to_pdf_bytes
from storage import (
    clear_dispatch_logs,
    clone_offer,
    delete_offer,
    get_db_status,
    get_db_vault_summary,
    get_offer_by_id,
    get_offer_by_token,
    import_offers_bulk,
    init_db,
    list_dispatch_logs,
    list_offers,
    log_dispatch,
    purge_drafts,
    record_candidate_response,
    restore_offer,
    review_offer,
    soft_delete_offer,
    submit_offer_for_approval,
    update_offer_link_settings,
    update_offer_status,
    upsert_offer,
)
from vault_store import (
    _invalidate_aux_cache,
    create_password_request,
    create_poll_response,
    create_user,
    DEFAULT_POLL_FIELDS,
    delete_email_template,
    delete_newsletter_asset,
    delete_poll,
    delete_role,
    delete_template,
    ensure_default_roles,
    ensure_root_super_admin,
    get_newsletter_asset,
    get_password_request_by_id,
    get_poll_by_token,
    get_role,
    get_setting,
    get_user,
    has_poll_response_email,
    increment_newsletter_download,
    is_session_active,
    issue_request_reset_token,
    list_active_sessions,
    list_announcement_campaigns,
    list_audit_events,
    list_candidate_events,
    list_email_templates,
    list_newsletter_assets,
    list_offer_versions,
    list_password_requests,
    list_poll_responses,
    list_polls,
    list_roles,
    list_templates,
    list_users,
    log_announcement_campaign,
    log_audit_event,
    log_candidate_event,
    mark_poll_responses_batch,
    mark_request_completed,
    register_session,
    revoke_session,
    set_setting,
    update_poll_meta,
    upsert_email_template,
    upsert_newsletter_asset,
    upsert_poll_record,
    upsert_role,
    upsert_template,
    upsert_user_record,
    verify_password_set_token,
)

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"


def _load_env_file() -> None:
    if not ENV_PATH.exists():
        return
    for raw_line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_env_file()

def _resolve_flask_secret_key() -> str:
    explicit = os.getenv("FLASK_SECRET_KEY", "").strip()
    if explicit:
        return explicit
    # Derive a stable fallback key across Vercel serverless instances when FLASK_SECRET_KEY env var is unset.
    seed = os.getenv("SUPABASE_SECRET_KEY") or os.getenv("APP_ADMIN_PASSWORD") or ""
    if seed:
        return hashlib.sha256(seed.encode("utf-8")).hexdigest()
    return secrets.token_hex(32)


class _VercelPathFix:
    """Restore original PATH_INFO when Vercel rewrites routes to /api/index."""

    def __init__(self, wsgi_app):
        self.wsgi_app = wsgi_app

    def __call__(self, environ, start_response):
        path_info = environ.get("PATH_INFO", "")
        if path_info.startswith("/api/index"):
            raw_qs = environ.get("QUERY_STRING", "")
            pairs = parse_qsl(raw_qs, keep_blank_values=True)
            restored_path = None
            kept_pairs = []
            for key, val in pairs:
                if key == "__path" and restored_path is None:
                    restored_path = val
                else:
                    kept_pairs.append((key, val))

            if restored_path is None:
                for hdr in ("HTTP_X_REWRITE_URL", "HTTP_X_FORWARDED_URI", "REQUEST_URI", "RAW_URI"):
                    candidate = (environ.get(hdr) or "").strip()
                    if candidate and not candidate.startswith("/api/index"):
                        restored_path = urlparse(candidate).path or "/"
                        break

            if restored_path is None and path_info in ("/api/index", "/api/index/"):
                restored_path = "/"

            if restored_path is not None:
                if not restored_path.startswith("/"):
                    restored_path = "/" + restored_path
                environ["PATH_INFO"] = restored_path
                environ["QUERY_STRING"] = urlencode(kept_pairs)
        return self.wsgi_app(environ, start_response)


app = Flask(__name__)
app.wsgi_app = _VercelPathFix(ProxyFix(app.wsgi_app, x_proto=1, x_host=1))
app.config["MAX_CONTENT_LENGTH"] = 60 * 1024 * 1024  # 60 MB upload limit
app.secret_key = _resolve_flask_secret_key()
init_db()

from docs_routes import docs_bp
from docs_store import get_doc_bytes as _docs_get_bytes

app.register_blueprint(docs_bp)

_DEFAULT_ADMIN_USER = "admin"


def _verify_db_master_key(key: str) -> bool:
    if not key:
        return False
    stored_hash = get_setting("db_vault_hash", "").strip()
    if stored_hash:
        return check_password_hash(stored_hash, key.strip())
    env_hash = os.getenv("DATABASE_MASTER_KEY_HASH", "").strip()
    if env_hash:
        return check_password_hash(env_hash, key.strip())
    env_key = os.getenv("DATABASE_MASTER_KEY", "").strip()
    if env_key:
        return hmac.compare_digest(key.strip(), env_key)
    return False


def _is_db_vault_unlocked() -> bool:
    ctx = _current_user_ctx()
    return bool(session.get("authenticated") and session.get("db_vault_unlocked") and "can_access_vault" in ctx["permissions"])


def _client_ip() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return forwarded or (request.remote_addr or "")


def _require_db_vault():
    ctx = _current_user_ctx()
    if "can_access_vault" not in ctx["permissions"]:
        return jsonify({"error": "Only Admin or Super Admin can access Database Vault."}), 403
    allowlist = get_setting("vault_ip_allowlist", "") or os.getenv("VAULT_IP_ALLOWLIST", "")
    if allowlist and not is_ip_allowed(_client_ip(), allowlist):
        return jsonify({"error": f"Database Vault blocked for IP {_client_ip()} (not in IP allowlist)."}), 403
    if not _is_db_vault_unlocked():
        return jsonify({"error": "Database Vault is locked. Enter your Master Key first."}), 403
    return None


def _verify_admin_credentials(username: str, password: str) -> bool:
    expected_user = (os.getenv("APP_ADMIN_USER") or _DEFAULT_ADMIN_USER).strip()
    if not hmac.compare_digest(username.strip(), expected_user):
        return False
    env_hash = os.getenv("APP_ADMIN_PASSWORD_HASH", "").strip()
    if env_hash:
        return check_password_hash(env_hash, password)
    env_pwd = os.getenv("APP_ADMIN_PASSWORD", "")
    if env_pwd:
        return hmac.compare_digest(password, env_pwd)
    return False


def _bootstrap_rbac_seed() -> None:
    try:
        ensure_default_roles()
        root_user = (os.getenv("APP_ADMIN_USER") or _DEFAULT_ADMIN_USER).strip()
        env_hash = os.getenv("APP_ADMIN_PASSWORD_HASH", "").strip()
        env_pwd = os.getenv("APP_ADMIN_PASSWORD", "")
        pwd_hash = env_hash or (generate_password_hash(env_pwd) if env_pwd else "")
        if pwd_hash:
            ensure_root_super_admin(root_user, pwd_hash)
    except Exception:
        pass


_bootstrap_rbac_seed()


def _current_user_ctx() -> Dict[str, Any]:
    uname = (session.get("user") or session.get("username") or "").strip()
    if not session.get("authenticated") or not uname:
        return {
            "username": "",
            "full_name": "",
            "email": "",
            "role_key": "",
            "role_name": "",
            "campus_scope": "",
            "permissions": set(),
            "rank_level": 0,
            "two_factor_enabled": False,
            "must_change_password": False,
        }
    user = get_user(uname)
    role_key = (user or {}).get("role_key") or session.get("role_key") or "super_admin"
    role_obj = get_role(role_key) or get_role("advocate") or {"display_name": role_key, "permissions": [], "rank_level": 10}
    perms = set(role_obj.get("permissions") or [])
    if role_key == "super_admin":
        perms.update(p[0] for p in ALL_PERMISSIONS)
    elif "can_send_bulk" in perms or role_key in ("admin", "campus_crew_admin", "hr_recruiter", "campus_coordinator"):
        if role_key in ("admin", "campus_crew_admin", "hr_recruiter", "campus_coordinator"):
            perms.add("can_send_announcements")
    return {
        "username": (user or {}).get("username") or uname,
        "full_name": (user or {}).get("full_name") or uname,
        "email": (user or {}).get("email") or "",
        "role_key": role_key,
        "role_name": role_obj.get("display_name") or role_key,
        "campus_scope": (user or {}).get("campus_scope") or "",
        "permissions": perms,
        "rank_level": int(role_obj.get("rank_level") or 10),
        "two_factor_enabled": bool((user or {}).get("two_factor_enabled")),
        "two_factor_method": (user or {}).get("two_factor_method") or "email",
        "must_change_password": bool((user or {}).get("must_change_password")),
    }


def _has_perm(perm: str) -> bool:
    return perm in _current_user_ctx()["permissions"]


def _require_perm(perm: str):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not _has_perm(perm):
                return jsonify({"error": f"Permission denied ({perm} required for your role)."}), 403
            return fn(*args, **kwargs)

        return wrapper

    return decorator


def _audit(action: str, target_type: str = "", target_id: Any = "", before_state: str = "", after_state: str = "", details: str = "") -> None:
    ctx = _current_user_ctx()
    try:
        log_audit_event(
            actor_user=ctx.get("username") or session.get("pending_2fa_user") or "system",
            actor_role=ctx.get("role_key") or "anonymous",
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            before_state=before_state,
            after_state=after_state,
            details=details,
            ip_address=_client_ip(),
        )
    except Exception:
        pass


@app.before_request
def _require_studio_auth():
    path = request.path or "/"
    if (
        path in ("/login", "/logout", "/login/verify-2fa", "/login/send-email-otp", "/request-access", "/forgot-password")
        or path.startswith("/set-password/")
        or path.startswith("/verify/")
        or path.startswith("/newsletter/")
        or path.startswith("/poll/")
        or path.startswith("/form/")
        or path.startswith("/api/public/poll/")
        or path.startswith("/static/")
        or path.startswith("/offer/")
        or (path.startswith("/api/offer/") and path.endswith("/respond"))
    ):
        return None
    if session.get("authenticated"):
        uname = (session.get("user") or session.get("username") or "").strip()
        user = get_user(uname)
        if user:
            if user.get("status") != "active":
                session.clear()
                return redirect(url_for("login"))
            expected_ver = int(user.get("session_version") or 1)
            if session.get("session_version") is not None and int(session.get("session_version") or 1) != expected_ver:
                session.clear()
                if path.startswith("/api/"):
                    return jsonify({"error": "Session signed out from all devices. Please sign in again."}), 401
                return redirect(url_for("login"))
        sid = session.get("sid")
        if sid and not is_session_active(sid):
            session.clear()
            if path.startswith("/api/"):
                return jsonify({"error": "This session was revoked. Please sign in again."}), 401
            return redirect(url_for("login"))

        # Idle timeout check (configurable, default 90 minutes)
        idle_mins = int(get_setting("idle_timeout_minutes", "90") or 90)
        now_ts = int(time.time())
        last_ts = int(session.get("last_activity_ts") or now_ts)
        if idle_mins > 0 and (now_ts - last_ts) > idle_mins * 60:
            session.clear()
            if path.startswith("/api/"):
                return jsonify({"error": "Session expired due to inactivity."}), 401
            return redirect(url_for("login"))
        session["last_activity_ts"] = now_ts

        ctx = _current_user_ctx()
        g.current_user = ctx
        if ctx.get("must_change_password") and path not in ("/change-password", "/api/account/password", "/logout"):
            if path.startswith("/api/"):
                return jsonify({"error": "Password update required before continuing."}), 403
            return redirect(url_for("change_password"))
        return None
    if path.startswith("/api/"):
        return jsonify({"error": "Authentication required. Please sign in again."}), 401
    return redirect(url_for("login"))


def render_merge_fields(template_text: str, merge_data: Dict[str, Any], escape_html: bool = True) -> str:
    """Replace {{key}} placeholders with candidate values (HTML-escaped by default)."""

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).strip()
        val = merge_data.get(key)
        if val is None or str(val).strip() == "":
            return match.group(0)
        text_val = str(val)
        return html.escape(text_val) if escape_html else text_val

    return re.sub(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", _replace, template_text or "")


def _parse_cc_emails(raw_cc: str) -> Tuple[List[str], str]:
    """Parse optional comma/semicolon-separated CC addresses."""
    if not raw_cc or not raw_cc.strip():
        return [], ""
    emails = [part.strip() for part in re.split(r"[,;]+", raw_cc) if part.strip()]
    for addr in emails:
        if not _is_valid_email(addr):
            return [], f"Invalid CC email address: {addr}"
    return emails, ""


EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def _is_valid_email(addr: str) -> bool:
    return bool(addr and EMAIL_RE.match(addr.strip()))


def _clean_header_value(val: str) -> str:
    return re.sub(r"[\r\n]+", " ", str(val or "")).strip()


def _is_local_host_url(url: str) -> bool:
    host = (urlparse(url or "").hostname or "").lower()
    return host in ("", "127.0.0.1", "localhost", "0.0.0.0")


def _effective_base_url() -> str:
    explicit = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
    return explicit or request.host_url.rstrip("/")


def _aligned_sender_identity(smtp_cfg: Dict[str, Any]) -> Tuple[str, str, str, str]:
    """Align From/envelope domain with authenticated SMTP user for SPF/DKIM/DMARC inbox placement."""
    username = (smtp_cfg.get("username") or "").strip()
    configured_from = (smtp_cfg.get("from_email") or username).strip()
    envelope_from = username if "@" in username else configured_from
    from_addr = envelope_from
    reply_to = configured_from if (configured_from and configured_from.lower() != from_addr.lower()) else from_addr
    sender_domain = envelope_from.split("@", 1)[1] if "@" in envelope_from else "localhost"
    return sender_domain, from_addr, reply_to, envelope_from


def _apply_inbox_safe_headers(
    msg: Any,
    smtp_cfg: Dict[str, Any],
    recipient_email: str,
    recipient_name: str = "",
    subject: str = "",
    cc_list: Optional[List[str]] = None,
) -> Tuple[str, str]:
    """Apply clean RFC-5322 person-to-person headers with SPF/DMARC domain alignment."""
    sender_domain, from_addr, reply_to, envelope_from = _aligned_sender_identity(smtp_cfg)
    msg_id = make_msgid(domain=sender_domain)
    if "MIME-Version" not in msg:
        msg["MIME-Version"] = "1.0"
    msg["Message-ID"] = msg_id
    msg["Date"] = formatdate(localtime=True)
    msg["Subject"] = _clean_header_value(subject)
    msg["From"] = formataddr((_clean_header_value(smtp_cfg.get("from_name") or "HackerRank Campus Crew"), from_addr))
    msg["To"] = formataddr((_clean_header_value(recipient_name), recipient_email)) if recipient_name.strip() else recipient_email
    msg["Reply-To"] = reply_to
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    return msg_id, envelope_from


def _build_offer_email(
    *,
    smtp_cfg: Dict[str, Any],
    candidate_name: str,
    candidate_email: str,
    role_title: str,
    company_name: str,
    subject: str,
    rendered_html: str,
    merge_data: Dict[str, Any],
    portal_url: str,
    email_body_template: str,
    intro_note: str,
    include_letter_text: bool,
    include_confirmation_link: bool,
    cc_list: List[str],
    bcc_list: List[str] | None = None,
    page_margin: str = "normal",
) -> Tuple[MIMEMultipart, bytes, str, str]:
    """Build an RFC-5322 compliant plain-text MIME email with PDF offer letter attached."""
    link_value = portal_url if include_confirmation_link else ""
    plain_merge_data = {**merge_data, "portal_url": link_value}

    if email_body_template:
        plain_text = render_merge_fields(email_body_template, plain_merge_data, escape_html=False)
        if not include_confirmation_link:
            plain_text = re.sub(r"\n*[^\n]*\{\{\s*portal_url\s*\}\}[^\n]*", "", plain_text).strip()
        elif portal_url not in plain_text:
            plain_text = f"{plain_text.rstrip()}\n\nOfficial Confirmation Link (Review & Accept):\n{portal_url}"
    else:
        greeting_name = (merge_data.get("greeting_name") or candidate_name or "Candidate").strip()
        hr_name = (merge_data.get("hr_name") or "HR & Talent Team").strip()
        hr_title = (merge_data.get("hr_title") or "").strip()
        department = (merge_data.get("department") or "").strip()
        dept_suffix = f" ({department})" if department else ""
        signoff_lines = [line for line in [hr_name, hr_title, company_name] if line]
        body_parts = [f"Dear {greeting_name},"]
        if intro_note:
            body_parts.append(render_merge_fields(intro_note, plain_merge_data, escape_html=False))
        else:
            body_parts.append(
                f"We are pleased to share your official Offer Letter for the {role_title} position with {company_name}{dept_suffix}."
            )
            body_parts.append("Please find your official offer letter attached to this email as a PDF document.")
        if include_confirmation_link:
            body_parts.append(f"Official Confirmation Link (Review & Respond):\n{portal_url}")
        body_parts.append("Best regards,\n" + "\n".join(signoff_lines))
        plain_text = "\n\n".join(body_parts)

    if include_letter_text:
        letter_text = strip_html_to_text(rendered_html)
        if letter_text:
            plain_text = f"{plain_text}\n\n{'-' * 48}\n{letter_text}"

    msg = MIMEMultipart("mixed")
    msg_id, _ = _apply_inbox_safe_headers(
        msg,
        smtp_cfg,
        candidate_email,
        recipient_name=candidate_name,
        subject=subject,
        cc_list=cc_list,
    )

    is_completion_mail = "completion letter" in (subject or "").lower()
    if is_completion_mail:
        plain_out = (
            f"{plain_text.rstrip()}\n\n"
            "Sanskruti Joshi                          Harishankaran Karunanidhi\n"
            "Marketing Specialist                     CTO & Co-Founder\n"
            "HackerRank                               HackerRank"
        )
        body_paras_html = "".join(
            f'<p style="margin:0 0 12px;color:#111827;font-size:14px;line-height:1.55;">{html.escape(p).replace(chr(10), "<br>")}</p>'
            for p in plain_text.strip().split("\n\n")
            if p.strip()
        )
        sig_table_html = f"""<!DOCTYPE html>
<html><body style="margin:0;padding:12px 0;font-family:Arial,sans-serif;color:#111827;">
{body_paras_html}
<table width="100%" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px;border-collapse:collapse;border:none;margin-top:14px;">
  <tr>
    <td style="width:50%;vertical-align:top;border:none;padding:6px 16px 0 0;font-size:13.5px;line-height:1.45;color:#111827;">
      <strong>Sanskruti Joshi</strong><br>Marketing Specialist<br>HackerRank
    </td>
    <td style="width:50%;vertical-align:top;border:none;padding:6px 0 0 16px;font-size:13.5px;line-height:1.45;color:#111827;">
      <strong>Harishankaran Karunanidhi</strong><br>CTO &amp; Co-Founder<br>HackerRank
    </td>
  </tr>
</table>
</body></html>"""
        alt_part = MIMEMultipart("alternative")
        alt_part.attach(MIMEText(plain_out, "plain", "utf-8"))
        alt_part.attach(MIMEText(sig_table_html, "html", "utf-8"))
        msg.attach(alt_part)
    else:
        msg.attach(MIMEText(plain_text, "plain", "utf-8"))

    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", candidate_name or "Candidate").strip("_") or "Candidate"
    is_completion_mail = "completion letter" in (subject or "").lower()
    file_prefix = "Completion_Letter" if is_completion_mail else "Offer_Letter"
    pdf_filename = f"{file_prefix}_{safe_name}.pdf"
    pdf_bytes = html_to_pdf_bytes(
        rendered_html,
        title=f"{file_prefix.replace('_', ' ')} - {candidate_name or 'Candidate'}",
        page_margin=page_margin,
    )
    pdf_part = MIMEApplication(pdf_bytes, _subtype="pdf")
    pdf_part.add_header("Content-Disposition", "attachment", filename=pdf_filename)
    msg.attach(pdf_part)
    return msg, pdf_bytes, pdf_filename, msg_id


def strip_html_to_text(raw_html: str) -> str:
    text = re.sub(r"<(br|hr)\s*/?>", "\n", raw_html, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|h1|h2|h3|li|tr)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _format_smtp_error(exc: Exception) -> str:
    raw = str(exc)
    low = raw.lower()
    if "5.7.139" in raw or "smtpclientauthentication is disabled" in low:
        return (
            "Microsoft blocked SMTP login (535 5.7.139: SmtpClientAuthentication is disabled for this mailbox). "
            "Your Microsoft 365 / university IT admin must enable 'Authenticated SMTP' in M365 Admin Center -> "
            "Users -> Mail -> Manage email apps, or switch to the Google (Default) SMTP tab."
        )
    if "5.7.8" in raw or "badcredentials" in low or "username and password not accepted" in low:
        return (
            "SMTP authentication rejected (535 5.7.8). Check your email address and 16-character App Password "
            "(2-Step Verification must be enabled)."
        )
    return raw


def _load_persisted_smtp() -> Dict[str, Any]:
    raw_enc = get_setting("smtp_profile_enc", "").strip()
    if not raw_enc:
        return {}
    return decrypt_secret_json(raw_enc, str(app.secret_key)) or {}


def _save_persisted_smtp(cfg: Dict[str, Any], actor: str = "") -> None:
    enc = encrypt_secret_json(cfg, str(app.secret_key))
    set_setting("smtp_profile_enc", enc, actor=actor or "admin")


def _resolve_smtp_settings(payload: Dict[str, Any]) -> Tuple[Dict[str, Any], str]:
    """Merge UI payload with .env and encrypted DB runtime defaults."""
    saved = _load_persisted_smtp()
    provider = (payload.get("provider") or saved.get("provider") or "google").strip().lower()
    use_saved = bool(saved and (not payload.get("provider") or saved.get("provider") == provider))

    host = (payload.get("host") or (saved.get("host") if use_saved else "") or "").strip()
    if not host:
        if provider == "microsoft":
            host = "smtp.office365.com"
        elif provider == "zoho":
            host = "smtp.zoho.com"
        else:
            host = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()

    port_raw = payload.get("port") or (saved.get("port") if use_saved else "")
    if not port_raw:
        if provider == "zoho":
            port_raw = "465"
        elif provider == "microsoft":
            port_raw = "587"
        else:
            port_raw = os.getenv("SMTP_PORT", "587")

    try:
        port = int(port_raw)
    except (TypeError, ValueError):
        return {}, "SMTP port must be a valid integer (e.g., 587 or 465)."

    use_google_env = provider in ("google", "")
    username = (
        payload.get("username")
        or (saved.get("username") if use_saved else "")
        or (os.getenv("SMTP_USER", "") if use_google_env else "")
    ).strip()
    password = payload.get("password") or ""
    if not password and use_saved:
        password = saved.get("password") or ""
    if not password and use_google_env:
        password = os.getenv("SMTP_PASSWORD", "")

    from_email = (
        payload.get("from_email")
        or (saved.get("from_email") if use_saved else "")
        or (os.getenv("SMTP_FROM_EMAIL", "") if use_google_env else "")
        or username
    ).strip()
    from_name = (
        payload.get("from_name")
        or (saved.get("from_name") if use_saved else "")
        or os.getenv("SMTP_FROM_NAME")
        or "HR & Talent Team"
    ).strip()
    security = (
        payload.get("security")
        or (saved.get("security") if use_saved else "")
        or ("ssl" if port == 465 else (os.getenv("SMTP_SECURITY", "tls") if use_google_env else "tls"))
    ).lower()

    if not host:
        return {}, "SMTP host is required."
    if not username or not password:
        return {}, f"SMTP username and password are required for {provider.title()}."
    if not from_email:
        return {}, "Sender email address is required."

    return {
        "provider": provider,
        "host": host,
        "port": port,
        "username": username,
        "password": password,
        "from_email": from_email,
        "from_name": from_name,
        "security": security,
    }, ""


def _open_smtp_client(cfg: Dict[str, Any]):
    context = ssl.create_default_context()
    if cfg["security"] == "ssl" or cfg["port"] == 465:
        client = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=12, context=context)
    else:
        client = smtplib.SMTP(cfg["host"], cfg["port"], timeout=12)
        client.ehlo()
        if cfg["security"] != "none":
            client.starttls(context=context)
            client.ehlo()
    client.login(cfg["username"], cfg["password"])
    return client


def _asset_version() -> int:
    static_files = [
        BASE_DIR / "static" / "js" / "editor.js",
        BASE_DIR / "static" / "js" / "studio_rbac.js",
        BASE_DIR / "static" / "js" / "studio_announcements.js",
        BASE_DIR / "static" / "css" / "style.css",
    ]
    return max((int(p.stat().st_mtime) for p in static_files if p.exists()), default=1)


def _complete_login_session(user: Dict[str, Any], remember_180d: bool = False):
    sid = secrets.token_hex(16)
    session.permanent = bool(remember_180d)
    if remember_180d:
        app.permanent_session_lifetime = timedelta(seconds=REMEMBER_DEVICE_SECONDS)
    session["authenticated"] = True
    session["user"] = user["username"]
    session["role_key"] = user.get("role_key") or "advocate"
    session["session_version"] = int(user.get("session_version") or 1)
    session["sid"] = sid
    session["last_activity_ts"] = int(time.time())
    session.pop("pending_2fa_user", None)
    session.pop("pending_2fa_remember", None)
    session.pop("pending_email_otp", None)
    session.pop("pending_email_otp_exp", None)

    user["failed_attempts"] = 0
    user["locked_until"] = ""
    user["last_login_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    upsert_user_record(user)
    register_session(sid, user["username"], user.get("role_key", ""), _client_ip(), request.headers.get("User-Agent", ""))
    _audit("login_success", "user", user["username"], details=f"remember_180d={remember_180d}")

    dest = url_for("change_password") if user.get("must_change_password") else url_for("index")
    resp = make_response(redirect(dest))
    if remember_180d:
        token = sign_remember_token(user["username"], int(user.get("session_version") or 1), str(app.secret_key))
        resp.set_cookie(
            "hr_trusted_2fa",
            token,
            max_age=REMEMBER_DEVICE_SECONDS,
            httponly=True,
            samesite="Lax",
            secure=request.is_secure,
        )
    return resp


def _build_official_system_letter(
    *,
    heading: str,
    recipient_name: str,
    paragraphs: List[str],
    code_label: str = "",
    code_value: str = "",
    action_label: str = "",
    action_url: str = "",
    footer_note: str = "If you did not request this action, please notify your Super Admin immediately.",
) -> Tuple[str, str]:
    """Build official HackerRank OfferLetter Studio plain-text and HTML letter email."""
    stamp = datetime.now(timezone.utc).strftime("%d %B %Y · %H:%M UTC")
    plain_lines = [
        "HackerRank OfferLetter Studio — Official Communication",
        f"Date: {stamp}",
        "-" * 54,
        f"Dear {recipient_name},",
        "",
    ]
    plain_lines.extend(paragraphs)
    if code_value:
        plain_lines.extend(["", f"{code_label or 'Verification Code'}: {code_value}"])
    if action_url:
        plain_lines.extend(["", f"{action_label or 'Action Link'}: {action_url}"])
    plain_lines.extend([
        "",
        footer_note,
        "",
        "Regards,",
        "HackerRank OfferLetter Studio · Administration & Security",
    ])
    plain_text = "\n".join(plain_lines)

    body_html_paras = "".join(
        f'<p style="margin:0 0 12px;color:#1e293b;font-size:14px;line-height:1.6;">{html.escape(p)}</p>'
        for p in paragraphs
    )
    code_block = ""
    if code_value:
        code_block = f"""
        <div style="margin:18px 0;padding:16px;background:#f0fdf4;border:1px solid #86efac;border-radius:10px;text-align:center;">
          <div style="font-size:11px;font-weight:700;letter-spacing:0.08em;text-transform:uppercase;color:#065f46;margin-bottom:6px;">{html.escape(code_label or 'One-Time Passcode (OTP)')}</div>
          <div style="font-size:28px;font-weight:800;letter-spacing:0.22em;color:#0e141e;font-family:'Courier New',monospace;">{html.escape(code_value)}</div>
        </div>"""
    action_block = ""
    if action_url:
        safe_url = html.escape(action_url)
        action_block = f"""
        <p style="margin:14px 0;">
          <a href="{safe_url}" style="display:inline-block;padding:10px 18px;background:#068932;color:#ffffff;text-decoration:none;border-radius:8px;font-weight:700;font-size:13.5px;">{html.escape(action_label or 'Complete Setup')}</a><br>
          <span style="font-size:11.5px;color:#475569;word-break:break-all;">Direct link: <a href="{safe_url}" style="color:#2563eb;">{safe_url}</a></span>
        </p>"""

    official_html = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:24px;background:#f1f5f9;font-family:'Segoe UI',Arial,sans-serif;">
  <div style="max-width:600px;margin:0 auto;background:#ffffff;border:1px solid #cbd5e1;border-radius:12px;overflow:hidden;">
    <div style="background:#0b111a;padding:18px 24px;border-bottom:3px solid #00ea64;">
      <span style="color:#ffffff;font-size:19px;font-weight:800;letter-spacing:-0.02em;">HackerRank</span>
      <span style="display:inline-block;width:10px;height:14px;background:#00ea64;margin-left:4px;vertical-align:middle;border-radius:2px;"></span>
      <span style="color:#94a3b8;font-size:12px;margin-left:10px;">OfferLetter Studio · Official Notice</span>
    </div>
    <div style="padding:24px;">
      <div style="font-size:11.5px;color:#64748b;margin-bottom:8px;">Date: {html.escape(stamp)}</div>
      <h2 style="margin:0 0 14px;color:#0f172a;font-size:18px;">{html.escape(heading)}</h2>
      <p style="margin:0 0 12px;color:#0f172a;font-size:14px;">Dear <strong>{html.escape(recipient_name)}</strong>,</p>
      {body_html_paras}
      {code_block}
      {action_block}
      <hr style="border:0;border-top:1px solid #e2e8f0;margin:18px 0;">
      <p style="margin:0 0 10px;font-size:12px;color:#64748b;">{html.escape(footer_note)}</p>
      <p style="margin:0;font-size:13px;color:#0f172a;">Sincerely,<br><strong>HackerRank OfferLetter Studio</strong><br><span style="color:#475569;">Administration &amp; Security Team</span></p>
    </div>
  </div>
</body>
</html>"""
    return plain_text, official_html


def _send_system_email(
    to_email: str,
    subject: str,
    body_text: str,
    body_html: str = "",
    smtp_payload: Optional[Dict[str, Any]] = None,
) -> Tuple[bool, str]:
    cfg, err = _resolve_smtp_settings(smtp_payload or {})
    if err:
        return False, err
    if body_html:
        msg: Any = MIMEMultipart("alternative")
        msg.attach(MIMEText(body_text, "plain", "utf-8"))
        msg.attach(MIMEText(body_html, "html", "utf-8"))
    else:
        msg = MIMEText(body_text, "plain", "utf-8")
    _, envelope_from = _apply_inbox_safe_headers(msg, cfg, to_email, subject=subject)
    try:
        with _open_smtp_client(cfg) as client:
            client.sendmail(envelope_from, [to_email], msg.as_string())
        return True, ""
    except Exception as exc:
        return False, _format_smtp_error(exc)


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("authenticated"):
        return redirect(url_for("index"))
    error = ""
    entered_user = ""
    if request.method == "POST":
        entered_user = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        remember_180d = bool(request.form.get("remember_180d"))

        user = get_user(entered_user)
        now_dt = datetime.now(timezone.utc)
        if user and user.get("locked_until"):
            try:
                lock_dt = datetime.strptime(user["locked_until"], "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
                if lock_dt > now_dt:
                    mins = max(1, int((lock_dt - now_dt).total_seconds() // 60) + 1)
                    return render_template(
                        "login.html",
                        error=f"Account temporarily locked due to failed logins. Try again in {mins} min.",
                        entered_user=entered_user,
                        asset_v=_asset_version(),
                    )
            except ValueError:
                pass

        valid = False
        if user and user.get("status") != "active":
            return render_template("login.html", error="Account is pending activation or disabled.", entered_user=entered_user, asset_v=_asset_version())

        if user and user.get("password_hash"):
            valid = check_password_hash(user["password_hash"], password)
        if not valid and _verify_admin_credentials(entered_user, password):
            valid = True
            if not user:
                user = ensure_root_super_admin(entered_user, generate_password_hash(password))

        if not valid or not user:
            if user:
                fails = int(user.get("failed_attempts") or 0) + 1
                user["failed_attempts"] = fails
                if fails >= MAX_LOGIN_ATTEMPTS:
                    user["locked_until"] = (now_dt + timedelta(minutes=LOCKOUT_MINUTES)).strftime("%Y-%m-%d %H:%M:%S UTC")
                    _audit("account_locked", "user", user["username"], details=f"{fails} failed attempts")
                upsert_user_record(user)
            else:
                _audit("login_failed", "user", entered_user, details="Unknown user or invalid password")
            return render_template("login.html", error="Invalid User ID or Password.", entered_user=entered_user, asset_v=_asset_version())

        # Mandatory 2FA for Admin & Super Admin (or user-enabled 2FA), bypassed for 180 days on trusted device cookie
        needs_2fa = bool(user.get("two_factor_enabled") or user.get("role_key") in ("super_admin", "admin"))
        trusted_cookie = request.cookies.get("hr_trusted_2fa", "")
        if needs_2fa and trusted_cookie and verify_remember_token(
            trusted_cookie, user["username"], int(user.get("session_version") or 1), str(app.secret_key)
        ):
            needs_2fa = False

        if needs_2fa:
            session["pending_2fa_user"] = user["username"]
            session["pending_2fa_remember"] = remember_180d
            return redirect(url_for("login_verify_2fa"))

        return _complete_login_session(user, remember_180d=remember_180d)

    return render_template("login.html", error=error, entered_user=entered_user, asset_v=_asset_version())


@app.route("/login/verify-2fa", methods=["GET", "POST"])
def login_verify_2fa():
    uname = session.get("pending_2fa_user")
    if not uname:
        return redirect(url_for("login"))
    user = get_user(uname)
    if not user:
        return redirect(url_for("login"))

    if not user.get("totp_secret"):
        user["totp_secret"] = generate_totp_secret()
        user["two_factor_enabled"] = True
        upsert_user_record(user)

    error = ""
    notice = ""
    if request.method == "POST":
        code = (request.form.get("otp_code") or "").strip()
        remember_180d = bool(request.form.get("remember_180d") or session.get("pending_2fa_remember"))

        verified = verify_totp(user.get("totp_secret", ""), code)
        if not verified and session.get("pending_email_otp"):
            if int(time.time()) <= int(session.get("pending_email_otp_exp") or 0):
                verified = hmac.compare_digest(str(session.get("pending_email_otp")), code)

        if verified:
            return _complete_login_session(user, remember_180d=remember_180d)
        error = "Invalid or expired 6-digit verification code."

    otp_uri = build_otpauth_uri(user["username"], user["totp_secret"])
    return render_template(
        "auth_action.html",
        mode="verify_2fa",
        user=user,
        otp_uri=otp_uri,
        totp_secret=user["totp_secret"],
        remember_checked=bool(session.get("pending_2fa_remember")),
        error=error,
        notice=notice,
        asset_v=_asset_version(),
    )


@app.route("/login/send-email-otp", methods=["POST"])
def login_send_email_otp():
    uname = session.get("pending_2fa_user")
    if not uname:
        return jsonify({"error": "No pending login challenge."}), 400
    user = get_user(uname)
    target_email = (user or {}).get("email") or os.getenv("SMTP_FROM_EMAIL", "") or os.getenv("SMTP_USER", "")
    if not _is_valid_email(target_email):
        return jsonify({"error": "No email configured for this account. Use your Authenticator 6-digit code."}), 400
    code = generate_email_otp()
    plain_body, html_body = _build_official_system_letter(
        heading="Official Security Verification — One-Time Passcode",
        recipient_name=(user or {}).get("full_name") or uname,
        paragraphs=[
            "A sign-in attempt to HackerRank OfferLetter Studio requires two-factor verification.",
            f"Requested for User ID: {uname} (IP: {_client_ip() or 'local'}). Please enter the official 6-digit verification code below within 10 minutes to complete sign-in.",
        ],
        code_label="One-Time Passcode (Valid 10 Minutes)",
        code_value=code,
    )
    ok, err = _send_system_email(
        target_email,
        "Official Verification Code (OTP) — HackerRank OfferLetter Studio",
        plain_body,
        body_html=html_body,
    )
    if not ok:
        return jsonify({"error": f"Could not send OTP email ({err}). Use your Authenticator 6-digit code."}), 400
    session["pending_email_otp"] = code
    session["pending_email_otp_exp"] = int(time.time()) + 600
    return jsonify({"sent": True, "to": target_email})


@app.route("/request-access", methods=["GET", "POST"])
def request_access():
    error = ""
    notice = ""
    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        username = (request.form.get("username") or "").strip() or (email.split("@")[0] if "@" in email else "")
        desired_role = (request.form.get("requested_role") or "advocate").strip()
        campus = (request.form.get("campus_scope") or "").strip()
        reason = (request.form.get("reason") or "").strip()

        if not full_name or not _is_valid_email(email) or not username:
            error = "Please enter your full name, valid email, and preferred User ID."
        elif desired_role in ("super_admin", "guest"):
            error = "Invalid role selected."
        else:
            create_password_request(
                request_type="activation",
                username=username,
                email=email,
                full_name=full_name,
                requested_role=desired_role,
                campus_scope=campus,
                reason=reason,
            )
            _audit("activation_requested", "user", username, details=f"role={desired_role}, email={email}")
            notice = "Activation request submitted to Admin. Once approved, you will receive your setup link/password to set a permanent password."
    roles = [r for r in list_roles() if r.get("role_key") != "super_admin"]
    return render_template("auth_action.html", mode="request_access", roles=roles, error=error, notice=notice, asset_v=_asset_version())


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    error = ""
    notice = ""
    if request.method == "POST":
        ident = (request.form.get("identifier") or "").strip()
        user = get_user(ident)
        if not user or user.get("status") != "active":
            error = "Account not found or inactive in database. Check your User ID/Email or request account activation."
        else:
            create_password_request(
                request_type="forgot_password",
                username=user["username"],
                email=user.get("email", ""),
                full_name=user.get("full_name", user["username"]),
                requested_role=user.get("role_key", "advocate"),
                campus_scope=user.get("campus_scope", ""),
                reason="User initiated Forgot Password request",
            )
            _audit("forgot_password_requested", "user", user["username"])
            notice = "Verified in database. Your reset request has been sent to Admin; once approved, your new password will be dispatched."
    return render_template("auth_action.html", mode="forgot_password", error=error, notice=notice, asset_v=_asset_version())


@app.route("/set-password/<raw_token>", methods=["GET", "POST"])
def set_password_page(raw_token: str):
    req = verify_password_set_token(raw_token)
    if not req:
        return render_template("auth_action.html", mode="set_password", invalid_token=True, error="This activation / password link is invalid or expired.", asset_v=_asset_version()), 404
    error = ""
    notice = ""
    if request.method == "POST":
        pwd = request.form.get("password") or ""
        confirm = request.form.get("confirm_password") or ""
        if len(pwd) < 8:
            error = "Permanent password must be at least 8 characters."
        elif pwd != confirm:
            error = "Passwords do not match."
        else:
            user = get_user(req["username"]) or get_user(req.get("email", ""))
            if not user:
                user = create_user(
                    username=req["username"],
                    email=req.get("email", ""),
                    full_name=req.get("full_name") or req["username"],
                    role_key=req.get("requested_role") or "advocate",
                    password=pwd,
                    campus_scope=req.get("campus_scope", ""),
                    status="active",
                    must_change_password=False,
                    created_by=req.get("handled_by") or "admin",
                )
            else:
                user["password_hash"] = generate_password_hash(pwd)
                user["status"] = "active"
                user["must_change_password"] = False
                user["failed_attempts"] = 0
                user["locked_until"] = ""
                user["session_version"] = int(user.get("session_version") or 1) + 1
                upsert_user_record(user)
            mark_request_completed(str(req["id"]), status="Completed")
            log_audit_event(
                actor_user=user["username"],
                actor_role=user.get("role_key", "advocate"),
                action="permanent_password_set",
                target_type="user",
                target_id=user["username"],
                ip_address=_client_ip(),
            )
            notice = "Permanent password saved! You can now sign in to OfferLetter Studio."
            return render_template("auth_action.html", mode="set_password", completed=True, notice=notice, asset_v=_asset_version())
    return render_template("auth_action.html", mode="set_password", req=req, error=error, notice=notice, asset_v=_asset_version())


@app.route("/change-password", methods=["GET", "POST"])
def change_password():
    if not session.get("authenticated"):
        return redirect(url_for("login"))
    ctx = _current_user_ctx()
    error = ""
    if request.method == "POST":
        pwd = request.form.get("password") or ""
        confirm = request.form.get("confirm_password") or ""
        if len(pwd) < 8:
            error = "New permanent password must be at least 8 characters."
        elif pwd != confirm:
            error = "Passwords do not match."
        else:
            user = get_user(ctx["username"])
            if user:
                user["password_hash"] = generate_password_hash(pwd)
                user["must_change_password"] = False
                upsert_user_record(user)
                _audit("password_changed_permanent", "user", user["username"])
            return redirect(url_for("index"))
    return render_template("auth_action.html", mode="change_password", user=ctx, error=error, asset_v=_asset_version())


@app.route("/logout", methods=["GET", "POST"])
def logout():
    if session.get("sid"):
        revoke_session(session["sid"])
    _audit("logout", "user", session.get("user", ""))
    session.clear()
    return redirect(url_for("login"))


@app.route("/")
def index():
    resp = make_response(render_template("index.html", current_user=_current_user_ctx(), asset_v=_asset_version()))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp


def _is_offer_portal_blocked(offer: Dict[str, Any]) -> Tuple[bool, str]:
    if offer.get("is_deleted"):
        return True, "This offer letter is no longer available."
    if offer.get("is_revoked") or offer.get("status") == "Revoked":
        return True, "This offer letter link was withdrawn/revoked by the HR team."
    exp = (offer.get("expires_at") or "").strip()
    if exp:
        now_s = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if exp[:10] < now_s:
            return True, f"This offer link expired on {exp[:10]}. Contact HR Support for an extension."
    return False, ""


@app.route("/verify/<token>")
def verify_offer_authenticity(token: str):
    offer = get_offer_by_token(token)
    if not offer or offer.get("is_deleted"):
        return render_template("auth_action.html", mode="verify_offer", offer=None, asset_v=_asset_version()), 404
    blocked, reason = _is_offer_portal_blocked(offer)
    return render_template("auth_action.html", mode="verify_offer", offer=offer, blocked=blocked, blocked_reason=reason, asset_v=_asset_version())


@app.route("/offer/<token>")
def offer_portal(token: str):
    offer = get_offer_by_token(token)
    if not offer or offer.get("is_deleted"):
        return render_template("offer_portal.html", offer=None, asset_v=_asset_version()), 404
    blocked, reason = _is_offer_portal_blocked(offer)
    if blocked:
        return render_template("offer_portal.html", offer=None, blocked_reason=reason, asset_v=_asset_version()), 410
    try:
        log_candidate_event(
            offer_id=offer.get("id"),
            offer_token=token,
            event_type="portal_opened",
            actor_name=offer.get("candidate_name", ""),
            metadata={"ip": _client_ip(), "ua": request.headers.get("User-Agent", "")[:120]},
        )
    except Exception:
        pass
    return render_template("offer_portal.html", offer=offer, asset_v=_asset_version())


@app.route("/offer/<token>/download-docx")
def download_offer_docx(token: str):
    offer = get_offer_by_token(token)
    if not offer or offer.get("is_deleted"):
        return jsonify({"error": "Offer not found"}), 404
    blocked, reason = _is_offer_portal_blocked(offer)
    if blocked:
        return jsonify({"error": reason}), 410
    try:
        log_candidate_event(offer_id=offer.get("id"), offer_token=token, event_type="downloaded_docx", actor_name=offer.get("candidate_name", ""))
    except Exception:
        pass
    gen_doc_id = str((offer.get("merge_data") or {}).get("__generated_doc_id") or "").strip()
    docx_bytes = b""
    if gen_doc_id:
        try:
            docx_bytes, _, _ = _docs_get_bytes(gen_doc_id)
        except FileNotFoundError:
            docx_bytes = b""
    if not docx_bytes:
        docx_bytes = html_to_docx_bytes(
            offer["rendered_html"],
            title=f"Offer Letter - {offer['candidate_name']}",
        )
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", offer["candidate_name"]).strip("_") or "Candidate"
    return send_file(
        io.BytesIO(docx_bytes),
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        as_attachment=True,
        download_name=f"Offer_Letter_{safe_name}.docx",
    )


@app.route("/offer/<token>/download-pdf")
def download_offer_pdf(token: str):
    offer = get_offer_by_token(token)
    if not offer or offer.get("is_deleted"):
        return jsonify({"error": "Offer not found"}), 404
    blocked, reason = _is_offer_portal_blocked(offer)
    if blocked:
        return jsonify({"error": reason}), 410
    try:
        log_candidate_event(offer_id=offer.get("id"), offer_token=token, event_type="downloaded_pdf", actor_name=offer.get("candidate_name", ""))
    except Exception:
        pass
    watermark = "" if offer.get("status") in ("Approved", "Sent", "Accepted") else "DRAFT - NOT APPROVED"
    pdf_bytes = html_to_pdf_bytes(
        offer["rendered_html"],
        title=f"Offer Letter - {offer['candidate_name']}",
        watermark=watermark,
    )
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", offer["candidate_name"]).strip("_") or "Candidate"
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"Offer_Letter_{safe_name}.pdf",
    )


@app.route("/api/offer/<token>/respond", methods=["POST"])
def respond_to_offer(token: str):
    offer = get_offer_by_token(token)
    if not offer or offer.get("is_deleted"):
        return jsonify({"error": "Offer not found"}), 404
    blocked, reason = _is_offer_portal_blocked(offer)
    if blocked:
        return jsonify({"error": reason}), 410

    data = request.get_json(silent=True) or {}
    decision = (data.get("decision") or "").strip().lower()
    signer_name = (data.get("signer_name") or "").strip()
    note = (data.get("note") or "").strip()

    if decision not in ("accept", "decline"):
        return jsonify({"error": "Decision must be 'accept' or 'decline'."}), 400
    if not signer_name:
        return jsonify({"error": "Please type your full name as digital confirmation."}), 400

    updated = record_candidate_response(token, decision, signer_name, note)
    try:
        log_candidate_event(
            offer_id=offer.get("id"),
            offer_token=token,
            event_type=f"candidate_{decision}ed",
            actor_name=signer_name,
            note=note,
            metadata={"ip": _client_ip()},
        )
    except Exception:
        pass
    return jsonify({"offer": updated})


def _visible_offers_for_ctx(ctx: Dict[str, Any], summary_only: bool = False) -> List[Dict[str, Any]]:
    perms = ctx["permissions"]
    if "can_view_offers" not in perms and "can_view_payroll" not in perms:
        return []
    scope = "" if "can_view_all_campuses" in perms else ctx.get("campus_scope", "")
    offers = list_offers(campus_scope=scope, summary_only=summary_only)
    if "can_view_offers" not in perms and "can_view_payroll" in perms:
        offers = [o for o in offers if o.get("status") == "Accepted"]
    return offers


@app.route("/api/me", methods=["GET"])
def api_me():
    ctx = _current_user_ctx()
    offers = _visible_offers_for_ctx(ctx, summary_only=True)
    pending_approvals = [o for o in offers if o.get("status") == "Pending Approval"]
    needs_revision = [o for o in offers if o.get("status") == "Needs Revision"]
    pending_pwd_reqs = (
        [r for r in list_password_requests() if r.get("status") == "Pending"]
        if "can_manage_users" in ctx["permissions"]
        else []
    )
    items: List[Dict[str, Any]] = []
    for rq in pending_pwd_reqs:
        req_label = "Forgot Password Reset" if rq.get("request_type") == "forgot_password" else "Account Activation"
        items.append({
            "kind": "request",
            "title": f"{req_label}: {rq.get('username')}",
            "subtitle": f"{rq.get('email')} · Role: {rq.get('requested_role')}",
            "time": rq.get("created_at", ""),
            "badge": "Action Needed",
            "tab": "team",
        })
    for o in pending_approvals:
        items.append({
            "kind": "approval",
            "title": f"Approval Needed: {o.get('candidate_name')}",
            "subtitle": f"{o.get('role_title')} · By {o.get('created_by') or 'team'}",
            "time": o.get("updated_at", ""),
            "badge": "Pending",
            "tab": "approvals",
        })
    for o in needs_revision:
        items.append({
            "kind": "revision",
            "title": f"Revision Requested: {o.get('candidate_name')}",
            "subtitle": o.get("review_note") or "Check reviewer feedback",
            "time": o.get("updated_at", ""),
            "badge": "Revision",
            "tab": "approvals",
        })
    for ev in list_candidate_events(limit=8):
        if ev.get("event_type") in ("candidate_accepted", "candidate_declined"):
            items.append({
                "kind": "portal",
                "title": f"{ev.get('actor_name') or 'Candidate'} {ev.get('event_type').replace('candidate_', '')}",
                "subtitle": ev.get("note") or "Candidate Portal Response",
                "time": ev.get("created_at", ""),
                "badge": "Portal",
                "tab": "analytics",
            })

    action_count = len(pending_approvals) + len(pending_pwd_reqs) + len(needs_revision)
    return jsonify(
        {
            "user": {
                "username": ctx["username"],
                "full_name": ctx["full_name"],
                "email": ctx["email"],
                "role_key": ctx["role_key"],
                "role_name": ctx["role_name"],
                "campus_scope": ctx["campus_scope"],
                "permissions": sorted(ctx["permissions"]),
                "rank_level": ctx["rank_level"],
                "two_factor_enabled": ctx["two_factor_enabled"],
            },
            "notifications": {
                "pending_approvals": len(pending_approvals),
                "needs_revision": len(needs_revision),
                "pending_password_requests": len(pending_pwd_reqs),
                "total": action_count,
                "items": items[:25],
            },
        }
    )


@app.route("/api/offers", methods=["GET"])
def api_list_offers():
    ctx = _current_user_ctx()
    return jsonify({"offers": _visible_offers_for_ctx(ctx)})


@app.route("/api/offers", methods=["POST"])
def api_save_offer():
    ctx = _current_user_ctx()
    perms = ctx["permissions"]
    if "can_draft_offers" not in perms and "can_edit_locked_clauses" not in perms:
        return jsonify({"error": "Permission denied (draft or legal clause edit required)."}), 403
    data = request.get_json(silent=True) or {}
    merge_data = data.get("merge_data") or {}
    template_html = data.get("template_html") or ""

    offer_id = data.get("id")
    if offer_id is None and "can_draft_offers" not in perms:
        return jsonify({"error": "Only draft authors can create brand new offers."}), 403
    if offer_id:
        existing = get_offer_by_id(offer_id)
        if existing and "can_edit_locked_clauses" not in ctx["permissions"]:
            if has_locked_clause_modification(existing.get("template_html", ""), template_html):
                return jsonify({"error": "Locked legal/compensation clauses cannot be modified by your role."}), 403

    rendered_html = render_merge_fields(template_html, merge_data)
    requested_status = data.get("status") or "Draft"
    if requested_status == "Approved" and "can_approve_offers" not in ctx["permissions"]:
        requested_status = "Draft"

    offer = upsert_offer(
        offer_id=offer_id,
        candidate_name=(merge_data.get("candidate_name") or data.get("candidate_name") or "Candidate").strip(),
        candidate_email=(merge_data.get("candidate_email") or data.get("candidate_email") or "").strip(),
        role_title=(merge_data.get("role_title") or data.get("role_title") or "Role").strip(),
        company_name=(merge_data.get("company_name") or data.get("company_name") or "Company").strip(),
        subject=(data.get("subject") or "Official Offer of Employment").strip(),
        template_html=template_html,
        rendered_html=rendered_html,
        merge_data=merge_data,
        status=requested_status,
        mark_sent=False,
        actor=ctx["username"],
        actor_role=ctx["role_key"],
        version_note=data.get("version_note") or f"Saved by {ctx['username']}",
    )
    _audit("offer_saved", "offer", offer.get("id"), after_state=requested_status, details=offer.get("candidate_name", ""))
    return jsonify({"offer": offer})


@app.route("/api/offers/<offer_id>/submit", methods=["POST"])
@_require_perm("can_submit_approval")
def api_submit_offer(offer_id: str):
    ctx = _current_user_ctx()
    before = get_offer_by_id(offer_id)
    updated = submit_offer_for_approval(offer_id, actor=ctx["username"])
    if not updated:
        return jsonify({"error": "Offer not found"}), 404
    _audit("offer_submitted_approval", "offer", offer_id, before_state=(before or {}).get("status", ""), after_state="Pending Approval")
    return jsonify({"offer": updated})


@app.route("/api/offers/<offer_id>/review", methods=["POST"])
@_require_perm("can_approve_offers")
def api_review_offer(offer_id: str):
    ctx = _current_user_ctx()
    data = request.get_json(silent=True) or {}
    decision = (data.get("decision") or "").strip().lower()
    if decision not in ("approve", "reject"):
        return jsonify({"error": "Decision must be 'approve' or 'reject'."}), 400
    before = get_offer_by_id(offer_id)
    updated = review_offer(offer_id, decision, reviewer=ctx["username"], note=data.get("note") or "")
    if not updated:
        return jsonify({"error": "Offer not found"}), 404
    _audit(f"offer_{decision}d", "offer", offer_id, before_state=(before or {}).get("status", ""), after_state=updated.get("status", ""), details=data.get("note") or "")
    return jsonify({"offer": updated})


@app.route("/api/offers/<offer_id>/clone", methods=["POST"])
@_require_perm("can_draft_offers")
def api_clone_offer(offer_id: str):
    ctx = _current_user_ctx()
    cloned = clone_offer(offer_id, actor=ctx["username"], actor_role=ctx["role_key"])
    if not cloned:
        return jsonify({"error": "Source offer not found"}), 404
    _audit("offer_cloned", "offer", cloned.get("id"), details=f"from #{offer_id}")
    return jsonify({"offer": cloned})


@app.route("/api/offers/<offer_id>/link", methods=["PATCH"])
@_require_perm("can_manage_links")
def api_offer_link_control(offer_id: str):
    data = request.get_json(silent=True) or {}
    updated = update_offer_link_settings(
        offer_id,
        expires_at=data.get("expires_at"),
        is_revoked=data.get("is_revoked"),
    )
    if not updated:
        return jsonify({"error": "Offer not found"}), 404
    _audit("offer_link_updated", "offer", offer_id, details=f"revoked={updated.get('is_revoked')}, exp={updated.get('expires_at')}")
    return jsonify({"offer": updated})


@app.route("/api/offers/<offer_id>/versions", methods=["GET"])
def api_offer_versions(offer_id: str):
    versions = list_offer_versions(offer_id)
    return jsonify({"versions": versions})


@app.route("/api/offers/<offer_id>/diff", methods=["GET"])
def api_offer_diff(offer_id: str):
    versions = list_offer_versions(offer_id)
    if len(versions) < 2:
        return jsonify({"diff": [{"kind": "meta", "text": "Only one version exists so far."}]})
    v_new = request.args.get("new")
    v_old = request.args.get("old")
    new_rec = next((v for v in versions if str(v.get("version_no")) == str(v_new)), versions[0])
    old_rec = next((v for v in versions if str(v.get("version_no")) == str(v_old)), versions[1])
    diff_rows = compute_html_diff(old_rec.get("rendered_html") or old_rec.get("template_html", ""), new_rec.get("rendered_html") or new_rec.get("template_html", ""))
    return jsonify({"diff": diff_rows, "old_version": old_rec.get("version_no"), "new_version": new_rec.get("version_no")})


@app.route("/api/offers/<offer_id>/restore-version", methods=["POST"])
@_require_perm("can_draft_offers")
def api_restore_offer_version(offer_id: str):
    ctx = _current_user_ctx()
    data = request.get_json(silent=True) or {}
    target_v = data.get("version_no")
    versions = list_offer_versions(offer_id)
    snap = next((v for v in versions if str(v.get("version_no")) == str(target_v)), None)
    if not snap:
        return jsonify({"error": "Version not found"}), 404
    existing = get_offer_by_id(offer_id)
    if not existing:
        return jsonify({"error": "Offer not found"}), 404
    updated = upsert_offer(
        offer_id=offer_id,
        candidate_name=existing.get("candidate_name", ""),
        candidate_email=existing.get("candidate_email", ""),
        role_title=existing.get("role_title", ""),
        company_name=existing.get("company_name", ""),
        subject=existing.get("subject", ""),
        template_html=snap.get("template_html", ""),
        rendered_html=snap.get("rendered_html", ""),
        merge_data=snap.get("merge_data") or existing.get("merge_data") or {},
        status="Draft",
        actor=ctx["username"],
        actor_role=ctx["role_key"],
        version_note=f"Restored v{target_v}",
    )
    _audit("offer_version_restored", "offer", offer_id, details=f"restored v{target_v}")
    return jsonify({"offer": updated})


@app.route("/api/offers/recycle-bin", methods=["GET"])
@_require_perm("can_soft_delete")
def api_recycle_bin():
    return jsonify({"offers": list_offers(only_deleted=True)})


@app.route("/api/offers/<offer_id>/restore", methods=["POST"])
@_require_perm("can_soft_delete")
def api_restore_offer(offer_id: str):
    restored = restore_offer(offer_id)
    if not restored:
        return jsonify({"error": "Offer not found"}), 404
    _audit("offer_restored", "offer", offer_id, details=restored.get("candidate_name", ""))
    return jsonify({"offer": restored})


@app.route("/api/offers/<offer_id>/purge", methods=["DELETE"])
def api_purge_offer(offer_id: str):
    denied = _require_db_vault()
    if denied:
        return denied
    deleted = delete_offer(offer_id)
    if not deleted:
        return jsonify({"error": "Offer not found"}), 404
    _audit("offer_hard_purged", "offer", offer_id)
    return jsonify({"purged": True})


@app.route("/api/preflight", methods=["POST"])
def api_preflight():
    data = request.get_json(silent=True) or {}
    merge_data = data.get("merge_data") or {}
    rendered_html = render_merge_fields(data.get("template_html") or "", merge_data)
    subject = render_merge_fields(data.get("subject") or "", merge_data, escape_html=False)
    warnings = run_preflight_checks(rendered_html, subject, merge_data.get("candidate_email") or "", list_offers())
    return jsonify({"warnings": warnings, "clean": len(warnings) == 0})


@app.route("/api/templates", methods=["GET", "POST"])
def api_templates():
    if request.method == "GET":
        return jsonify({"templates": list_templates()})
    if not _has_perm("can_manage_templates"):
        return jsonify({"error": "Permission denied (can_manage_templates required)."}), 403
    ctx = _current_user_ctx()
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Template name is required."}), 400
    slug = (data.get("slug") or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")) or f"tpl-{int(time.time())}"
    tpl = upsert_template(
        slug=slug,
        name=name,
        category=data.get("category") or "general",
        template_html=data.get("template_html") or "",
        default_subject=data.get("default_subject") or "",
        default_email_body=data.get("default_email_body") or "",
        default_merge_data=data.get("default_merge_data") or {},
        is_locked=bool(data.get("is_locked", False)),
        created_by=ctx["username"],
    )
    _audit("template_saved", "template", slug, details=name)
    return jsonify({"template": tpl})


@app.route("/api/templates/<slug>", methods=["DELETE"])
@_require_perm("can_manage_templates")
def api_delete_template(slug: str):
    delete_template(slug)
    _audit("template_deleted", "template", slug)
    return jsonify({"deleted": True})


@app.route("/api/roles", methods=["GET", "POST"])
def api_roles():
    if request.method == "GET":
        return jsonify({"roles": list_roles(), "all_permissions": [{"key": k, "label": lbl} for k, lbl in ALL_PERMISSIONS]})
    if not _has_perm("can_manage_roles"):
        return jsonify({"error": "Only Super Admin can create or modify custom roles."}), 403
    data = request.get_json(silent=True) or {}
    display_name = (data.get("display_name") or "").strip()
    role_key = (data.get("role_key") or re.sub(r"[^a-z0-9_]+", "_", display_name.lower()).strip("_"))
    if not role_key or not display_name or role_key == "guest":
        return jsonify({"error": "Invalid role key or display name."}), 400
    role = upsert_role(
        role_key=role_key,
        display_name=display_name,
        description=data.get("description") or "",
        permissions=data.get("permissions") or [],
        rank_level=int(data.get("rank_level") or 40),
    )
    _audit("role_saved", "role", role_key, details=f"perms={len(role['permissions'])}")
    return jsonify({"role": role})


@app.route("/api/roles/<role_key>", methods=["DELETE"])
@_require_perm("can_manage_roles")
def api_delete_role(role_key: str):
    ok = delete_role(role_key)
    if not ok:
        return jsonify({"error": "System roles cannot be deleted."}), 400
    _audit("role_deleted", "role", role_key)
    return jsonify({"deleted": True})


def _issue_user_set_password_url(
    base_url: str,
    user_record: Dict[str, Any],
    handled_by: str,
    request_type: str = "activation",
    reason: str = "",
) -> str:
    """Create a 48h password setup/reset request and return the direct `/set-password/<token>` URL."""
    req_rec = create_password_request(
        request_type=request_type,
        username=user_record["username"],
        email=(user_record.get("email") or "").strip(),
        full_name=user_record.get("full_name") or user_record["username"],
        requested_role=user_record.get("role_key") or "advocate",
        campus_scope=user_record.get("campus_scope") or "",
        reason=reason or f"Issued by {handled_by}",
    )
    raw_token = issue_request_reset_token(str(req_rec["id"]), handled_by=handled_by)
    return f"{base_url}/set-password/{raw_token}"


@app.route("/api/users", methods=["GET", "POST", "PATCH"])
@_require_perm("can_manage_users")
def api_users():
    ctx = _current_user_ctx()
    if request.method == "GET":
        return jsonify({"users": list_users(), "requests": list_password_requests()})

    data = request.get_json(silent=True) or {}
    target_role = (data.get("role_key") or "advocate").strip()
    if target_role in ("super_admin", "admin") and "can_manage_admins" not in ctx["permissions"]:
        return jsonify({"error": "Only Super Admin can create or modify Admin/Super Admin roles."}), 403

    if request.method == "POST":
        username = (data.get("username") or "").strip()
        email = (data.get("email") or "").strip().lower()
        if not username:
            return jsonify({"error": "Username is required."}), 400
        if get_user(username):
            return jsonify({"error": "User ID already exists."}), 400
        pwd = (data.get("password") or "").strip() or secrets.token_urlsafe(10)
        full_name = (data.get("full_name") or username).strip()
        campus_scope = (data.get("campus_scope") or "").strip()
        created = create_user(
            username=username,
            email=email,
            full_name=full_name,
            role_key=target_role,
            password=pwd,
            campus_scope=campus_scope,
            status=data.get("status") or "active",
            must_change_password=bool(data.get("must_change_password", True)),
            two_factor_enabled=bool(data.get("two_factor_enabled", target_role in ("admin", "super_admin"))),
            created_by=ctx["username"],
        )
        _audit("user_created", "user", username, after_state=target_role)

        email_sent = False
        email_note = ""
        if _is_valid_email(email):
            role_obj = get_role(target_role) or {}
            role_title = role_obj.get("display_name") or target_role
            base_url = request.host_url.rstrip("/")
            reset_url = _issue_user_set_password_url(
                base_url,
                created,
                ctx["username"],
                request_type="activation",
                reason=f"Account created by {ctx['username']}",
            )
            scope_line = f"Assigned Campus: {campus_scope}. " if campus_scope else ""
            plain_body, html_body = _build_official_system_letter(
                heading="Welcome to HackerRank OfferLetter Studio — Official Account Credentials",
                recipient_name=full_name,
                paragraphs=[
                    f"An administrator ({ctx['username']}) has provisioned your OfferLetter Studio account with role: {role_title}. {scope_line}",
                    f"Click the button below (valid 48 hours) to open the Password Reset page and set your permanent password for User ID '{username}'. A temporary password is also included below if needed.",
                ],
                code_label=f"User ID: {username} · Temporary Password",
                code_value=pwd,
                action_label="Reset & Set Permanent Password",
                action_url=reset_url,
            )
            email_sent, email_note = _send_system_email(
                email,
                "Your HackerRank OfferLetter Studio Account & Temporary Password",
                plain_body,
                body_html=html_body,
                smtp_payload=data.get("smtp") or {},
            )
        else:
            email_note = "No valid email provided for user."

        out = dict(created)
        out.pop("password_hash", None)
        out.pop("totp_secret", None)
        return jsonify({"user": out, "email_sent": email_sent, "email_note": email_note})

    username = (data.get("username") or "").strip()
    user = get_user(username)
    if not user:
        return jsonify({"error": "User not found."}), 404
    if user.get("role_key") in ("super_admin", "admin") and "can_manage_admins" not in ctx["permissions"]:
        return jsonify({"error": "Only Super Admin can modify Admin accounts."}), 403
    if "role_key" in data:
        user["role_key"] = target_role
    if "email" in data:
        user["email"] = (data.get("email") or "").strip().lower()
    if "full_name" in data:
        user["full_name"] = (data.get("full_name") or "").strip()
    if "campus_scope" in data:
        user["campus_scope"] = (data.get("campus_scope") or "").strip()
    if "status" in data and data["status"] in ("active", "disabled"):
        user["status"] = data["status"]
    if data.get("unlock"):
        user["failed_attempts"] = 0
        user["locked_until"] = ""

    email_sent = False
    email_note = ""
    new_pwd = (data.get("new_password") or "").strip()
    if new_pwd:
        user["password_hash"] = generate_password_hash(new_pwd)
        user["must_change_password"] = bool(data.get("must_change_password", True))
        user["session_version"] = int(user.get("session_version") or 1) + 1
    upsert_user_record(user)

    if new_pwd and _is_valid_email(user.get("email", "")):
        base_url = request.host_url.rstrip("/")
        reset_url = _issue_user_set_password_url(
            base_url,
            user,
            ctx["username"],
            request_type="forgot_password",
            reason=f"Password reset by {ctx['username']}",
        )
        plain_body, html_body = _build_official_system_letter(
            heading="Official Password Reset Dispatch",
            recipient_name=user.get("full_name") or user["username"],
            paragraphs=[
                f"Administrator ({ctx['username']}) has issued a password reset for User ID '{user['username']}'.",
                "Click the official button below (valid 48 hours) to open the Password Reset page directly and set your new permanent password.",
            ],
            code_label=f"User ID: {user['username']} · Temporary Password",
            code_value=new_pwd,
            action_label="Reset & Set Permanent Password",
            action_url=reset_url,
        )
        email_sent, email_note = _send_system_email(
            user["email"],
            "Password Updated — HackerRank OfferLetter Studio",
            plain_body,
            body_html=html_body,
            smtp_payload=data.get("smtp") or {},
        )
    elif new_pwd:
        email_note = "User has no valid email on file."

    _audit("user_updated", "user", username, after_state=f"role={user.get('role_key')}, status={user.get('status')}")
    return jsonify({"ok": True, "email_sent": email_sent, "email_note": email_note})


@app.route("/api/users/<username>/resend-email", methods=["POST"])
@_require_perm("can_manage_users")
def api_resend_user_email(username: str):
    ctx = _current_user_ctx()
    user = get_user(username)
    if not user:
        return jsonify({"error": "User not found."}), 404
    target_email = (user.get("email") or "").strip()
    if not _is_valid_email(target_email):
        return jsonify({"error": f"User '{username}' does not have a valid email address saved."}), 400

    data = request.get_json(silent=True) or {}
    role_obj = get_role(user.get("role_key") or "advocate") or {}
    role_title = role_obj.get("display_name") or user.get("role_key") or "Member"
    base_url = request.host_url.rstrip("/")

    set_url = _issue_user_set_password_url(
        base_url,
        user,
        ctx["username"],
        request_type="activation",
        reason=f"Resent account email by {ctx['username']}",
    )

    plain_body, html_body = _build_official_system_letter(
        heading="Official OfferLetter Studio Account Credentials & Setup",
        recipient_name=user.get("full_name") or user["username"],
        paragraphs=[
            f"Administrator ({ctx['username']}) has resent your OfferLetter Studio account invitation.",
            f"Assigned User ID: {user['username']} · Role: {role_title}" + (f" · Campus: {user['campus_scope']}" if user.get("campus_scope") else ""),
            "Click the official button below (valid 48 hours) to open the Password Reset page and set your permanent password.",
        ],
        code_label="Assigned User ID",
        code_value=user["username"],
        action_label="Reset & Set Permanent Password",
        action_url=set_url,
    )
    email_sent, email_note = _send_system_email(
        target_email,
        "Your HackerRank OfferLetter Studio Account & Setup Link",
        plain_body,
        body_html=html_body,
        smtp_payload=data.get("smtp") or {},
    )
    _audit("user_email_resent", "user", user["username"], details=f"sent={email_sent} to={target_email}")
    return jsonify({"ok": True, "email_sent": email_sent, "email_note": email_note, "set_url": set_url, "to": target_email})


@app.route("/api/users/requests/<req_id>/approve", methods=["POST"])
@_require_perm("can_manage_users")
def api_approve_password_request(req_id: str):
    ctx = _current_user_ctx()
    req = get_password_request_by_id(req_id)
    if not req:
        return jsonify({"error": "Request not found."}), 404
    data = request.get_json(silent=True) or {}
    assigned_role = (data.get("role_key") or req.get("requested_role") or "advocate").strip()
    if assigned_role in ("super_admin", "admin") and "can_manage_admins" not in ctx["permissions"]:
        return jsonify({"error": "Only Super Admin can assign Admin/Super Admin roles."}), 403

    base_url = request.host_url.rstrip("/")
    temp_pwd = (data.get("temp_password") or "").strip()
    email_sent = False
    email_note = ""

    if req.get("request_type") == "forgot_password":
        user = get_user(req["username"]) or get_user(req.get("email", ""))
        if not user:
            return jsonify({"error": "User does not exist in database."}), 404
        if temp_pwd:
            user["password_hash"] = generate_password_hash(temp_pwd)
            user["must_change_password"] = True
            user["session_version"] = int(user.get("session_version") or 1) + 1
            upsert_user_record(user)
            raw_token = issue_request_reset_token(req_id, handled_by=ctx["username"])
            reset_url = f"{base_url}/set-password/{raw_token}" if raw_token else f"{base_url}/forgot-password"
            if _is_valid_email(user.get("email", "")):
                plain_body, html_body = _build_official_system_letter(
                    heading="Official Password Reset Dispatch",
                    recipient_name=user.get("full_name") or user["username"],
                    paragraphs=[
                        f"Your Forgot Password request was verified and approved by {ctx['username']}.",
                        "Click the official button below (valid 48 hours) to open the Password Reset page directly and set your permanent password.",
                    ],
                    code_label="Temporary Reset Password",
                    code_value=temp_pwd,
                    action_label="Reset & Set Permanent Password",
                    action_url=reset_url,
                )
                email_sent, email_note = _send_system_email(
                    user["email"],
                    "Official Password Reset — HackerRank OfferLetter Studio",
                    plain_body,
                    body_html=html_body,
                    smtp_payload=data.get("smtp") or {},
                )
            _audit("forgot_password_dispatched", "user", user["username"])
            return jsonify({"ok": True, "mode": "temp_password", "email_sent": email_sent, "email_note": email_note})

    # Activation or set-password link dispatch
    if req.get("request_type") == "activation":
        if not get_user(req["username"]):
            create_user(
                username=req["username"],
                email=req.get("email", ""),
                full_name=req.get("full_name") or req["username"],
                role_key=assigned_role,
                password="",
                campus_scope=data.get("campus_scope", req.get("campus_scope", "")),
                status="active",
                must_change_password=False,
                created_by=ctx["username"],
            )
    raw_token = issue_request_reset_token(req_id, handled_by=ctx["username"])
    set_url = f"{base_url}/set-password/{raw_token}"
    db_user = get_user(req["username"]) or {}
    target_email = (req.get("email") or db_user.get("email") or "").strip()
    if _is_valid_email(target_email):
        plain_body, html_body = _build_official_system_letter(
            heading="Official Account Activation & Permanent Password Setup",
            recipient_name=req.get("full_name") or req["username"],
            paragraphs=[
                f"Your access request for HackerRank OfferLetter Studio ({assigned_role}) has been approved by {ctx['username']}.",
                "Use the official setup link below (valid for 48 hours) to configure your permanent password.",
            ],
            action_label="Set Permanent Password",
            action_url=set_url,
        )
        email_sent, email_note = _send_system_email(
            target_email,
            "Activate Account & Set Password — HackerRank OfferLetter Studio",
            plain_body,
            body_html=html_body,
            smtp_payload=data.get("smtp") or {},
        )
    _audit("password_request_approved", "password_request", req_id, after_state=assigned_role)
    return jsonify({"ok": True, "mode": "set_link", "set_url": set_url, "email_sent": email_sent, "email_note": email_note})


@app.route("/api/users/requests/<req_id>/reject", methods=["POST"])
@_require_perm("can_manage_users")
def api_reject_password_request(req_id: str):
    ctx = _current_user_ctx()
    mark_request_completed(req_id, status="Rejected", handled_by=ctx["username"])
    _audit("password_request_rejected", "password_request", req_id)
    return jsonify({"ok": True})


@app.route("/api/sessions", methods=["GET"])
def api_sessions():
    ctx = _current_user_ctx()
    all_sess = list_active_sessions(None if "can_manage_users" in ctx["permissions"] else ctx["username"])
    return jsonify({"sessions": all_sess, "current_sid": session.get("sid", "")})


@app.route("/api/sessions/sign-out-all", methods=["POST"])
def api_sign_out_all():
    ctx = _current_user_ctx()
    user = get_user(ctx["username"])
    if user:
        user["session_version"] = int(user.get("session_version") or 1) + 1
        upsert_user_record(user)
    _audit("sign_out_all_devices", "user", ctx["username"])
    session.clear()
    resp = make_response(jsonify({"ok": True}))
    resp.delete_cookie("hr_trusted_2fa")
    return resp


@app.route("/api/sessions/<sid>/revoke", methods=["POST"])
def api_revoke_session(sid: str):
    revoke_session(sid)
    _audit("session_revoked", "session", sid)
    return jsonify({"ok": True})


@app.route("/api/account/2fa", methods=["GET", "POST"])
def api_account_2fa():
    ctx = _current_user_ctx()
    user = get_user(ctx["username"])
    if not user:
        return jsonify({"error": "User not found."}), 404
    if not user.get("totp_secret"):
        user["totp_secret"] = generate_totp_secret()
        upsert_user_record(user)
    if request.method == "POST":
        data = request.get_json(silent=True) or {}
        if user.get("role_key") in ("super_admin", "admin") and not data.get("enabled", True):
            return jsonify({"error": "2FA is mandatory for Admin and Super Admin roles."}), 400
        user["two_factor_enabled"] = bool(data.get("enabled", True))
        upsert_user_record(user)
        _audit("two_factor_updated", "user", user["username"], after_state=str(user["two_factor_enabled"]))
    return jsonify(
        {
            "enabled": bool(user.get("two_factor_enabled")),
            "totp_secret": user.get("totp_secret", ""),
            "otp_uri": build_otpauth_uri(user["username"], user.get("totp_secret", "")),
        }
    )


@app.route("/api/audit-events", methods=["GET"])
@_require_perm("can_view_audit")
def api_audit_events():
    return jsonify({"events": list_audit_events(limit=120)})


@app.route("/api/analytics", methods=["GET"])
@_require_perm("can_view_analytics")
def api_analytics():
    ctx = _current_user_ctx()
    offers = _visible_offers_for_ctx(ctx, summary_only=True)
    events = list_candidate_events(limit=300)
    by_status: Dict[str, int] = {}
    by_campus: Dict[str, int] = {}
    for o in offers:
        st = o.get("status") or "Draft"
        by_status[st] = by_status.get(st, 0) + 1
        inst = (o.get("institution") or "Unspecified").strip()
        by_campus[inst] = by_campus.get(inst, 0) + 1
    opened_tokens = {e.get("offer_token") for e in events if e.get("event_type") == "portal_opened"}
    sent_total = sum(by_status.get(k, 0) for k in ("Sent", "Accepted", "Declined"))
    accepted = by_status.get("Accepted", 0)
    return jsonify(
        {
            "total_offers": len(offers),
            "by_status": by_status,
            "opened_count": len(opened_tokens),
            "sent_total": sent_total,
            "accepted_count": accepted,
            "acceptance_rate": round((accepted / sent_total) * 100, 1) if sent_total else 0.0,
            "top_campuses": sorted(by_campus.items(), key=lambda x: x[1], reverse=True)[:10],
            "recent_events": events[:40],
        }
    )


@app.route("/api/payroll-csv", methods=["GET"])
@_require_perm("can_view_payroll")
def api_payroll_csv():
    ctx = _current_user_ctx()
    offers = [o for o in _visible_offers_for_ctx(ctx) if o.get("status") == "Accepted"]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["ID", "Candidate Name", "Email", "Role", "Institution", "Company", "Compensation", "Start Date", "Accepted At", "Digital Signature"])
    for o in offers:
        md = o.get("merge_data") or {}
        writer.writerow([
            o.get("id", ""),
            o.get("candidate_name", ""),
            o.get("candidate_email", ""),
            o.get("role_title", ""),
            o.get("institution", ""),
            o.get("company_name", ""),
            md.get("compensation", ""),
            md.get("start_date", ""),
            o.get("responded_at", ""),
            o.get("signer_name", ""),
        ])
    _audit("payroll_csv_exported", "payroll", str(len(offers)))
    return send_file(
        io.BytesIO(buf.getvalue().encode("utf-8-sig")),
        mimetype="text/csv; charset=utf-8",
        as_attachment=True,
        download_name="Accepted_Offers_Payroll.csv",
    )


@app.route("/api/db-status", methods=["GET"])
def api_db_status():
    return jsonify(get_db_status())


def _build_vault_payload() -> Dict[str, Any]:
    return {
        "unlocked": True,
        "summary": get_db_vault_summary(),
        "offers": list_offers(include_deleted=True),
        "dispatch_logs": list_dispatch_logs(limit=60),
        "security_settings": {
            "vault_ip_allowlist": get_setting("vault_ip_allowlist", "") or os.getenv("VAULT_IP_ALLOWLIST", ""),
            "idle_timeout_minutes": get_setting("idle_timeout_minutes", "90"),
        },
    }


@app.route("/api/db/state", methods=["GET"])
def api_db_vault_state():
    return jsonify({"unlocked": _is_db_vault_unlocked()})


@app.route("/api/db/unlock", methods=["POST"])
@_require_perm("can_access_vault")
def api_db_vault_unlock():
    ctx = _current_user_ctx()
    allowlist = get_setting("vault_ip_allowlist", "") or os.getenv("VAULT_IP_ALLOWLIST", "")
    if allowlist and not is_ip_allowed(_client_ip(), allowlist):
        return jsonify({"error": f"IP {_client_ip()} is not in the Database Vault IP allowlist."}), 403
    data = request.get_json(silent=True) or {}
    master_key = (data.get("key") or "").strip()
    is_configured = bool(
        get_setting("db_vault_hash", "").strip()
        or os.getenv("DATABASE_MASTER_KEY_HASH", "").strip()
        or os.getenv("DATABASE_MASTER_KEY", "").strip()
    )
    if not is_configured:
        if "can_rotate_master_key" not in ctx["permissions"]:
            return jsonify({"error": "Vault Master Key is not configured yet. Ask Super Admin (Owner) to initialize it or set DATABASE_MASTER_KEY."}), 503
        if len(master_key) < 10:
            return jsonify({"error": "No Master Key configured yet. Enter a new Master Key (10+ characters) to initialize & unlock the Vault."}), 400
        set_setting("db_vault_hash", generate_password_hash(master_key), actor=ctx["username"])
        session["db_vault_unlocked"] = True
        _audit("vault_master_key_initialized", "vault", ctx["username"])
        return jsonify(_build_vault_payload())
    if not _verify_db_master_key(master_key):
        session["db_vault_unlocked"] = False
        _audit("vault_unlock_failed", "vault", "")
        return jsonify({"error": "Invalid Master Key. Access denied."}), 403
    session["db_vault_unlocked"] = True
    _audit("vault_unlocked", "vault", "")
    return jsonify(_build_vault_payload())


@app.route("/api/db/rotate-key", methods=["POST"])
@_require_perm("can_rotate_master_key")
def api_db_rotate_key():
    denied = _require_db_vault()
    if denied:
        return denied
    ctx = _current_user_ctx()
    data = request.get_json(silent=True) or {}
    new_key = (data.get("new_key") or "").strip()
    if len(new_key) < 10:
        return jsonify({"error": "New Master Key must be at least 10 characters."}), 400
    set_setting("db_vault_hash", generate_password_hash(new_key), actor=ctx["username"])
    _audit("vault_master_key_rotated", "vault", ctx["username"])
    return jsonify({"ok": True})


@app.route("/api/db/security-settings", methods=["POST"])
@_require_perm("can_rotate_master_key")
def api_db_security_settings():
    denied = _require_db_vault()
    if denied:
        return denied
    ctx = _current_user_ctx()
    data = request.get_json(silent=True) or {}
    if "vault_ip_allowlist" in data:
        set_setting("vault_ip_allowlist", (data.get("vault_ip_allowlist") or "").strip(), actor=ctx["username"])
    if "idle_timeout_minutes" in data:
        set_setting("idle_timeout_minutes", str(max(5, int(data.get("idle_timeout_minutes") or 90))), actor=ctx["username"])
    _audit("security_settings_updated", "vault", ctx["username"])
    return jsonify(_build_vault_payload())


@app.route("/api/db/lock", methods=["POST"])
def api_db_vault_lock():
    session["db_vault_unlocked"] = False
    return jsonify({"unlocked": False})


@app.route("/api/db/overview", methods=["GET"])
def api_db_vault_overview():
    denied = _require_db_vault()
    if denied:
        return denied
    return jsonify(_build_vault_payload())


@app.route("/api/db/import", methods=["POST"])
def api_db_vault_import():
    denied = _require_db_vault()
    if denied:
        return denied

    records: List[Dict[str, Any]] = []
    uploaded = request.files.get("file")
    if uploaded and uploaded.filename:
        fname = uploaded.filename.lower()
        raw_text = uploaded.read().decode("utf-8-sig", errors="replace")
        if fname.endswith(".csv"):
            reader = csv.DictReader(io.StringIO(raw_text))
            records = [dict(row) for row in reader]
        else:
            parsed = json.loads(raw_text or "[]")
            records = parsed.get("offers", []) if isinstance(parsed, dict) else parsed
    else:
        data = request.get_json(silent=True) or {}
        records = data.get("records") if isinstance(data, dict) else []

    if not isinstance(records, list) or not records:
        return jsonify({"error": "No valid offer or candidate records found to import."}), 400

    result = import_offers_bulk(records)
    payload = _build_vault_payload()
    payload["import_result"] = result
    return jsonify(payload)


@app.route("/api/db/export", methods=["GET"])
def api_db_vault_export():
    denied = _require_db_vault()
    if denied:
        return denied

    backup = {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "summary": get_db_vault_summary(),
        "offers": list_offers(),
        "dispatch_logs": list_dispatch_logs(limit=250),
    }
    raw = json.dumps(backup, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    return send_file(
        io.BytesIO(raw),
        mimetype="application/json",
        as_attachment=True,
        download_name=f"OfferLetter_DB_Backup_{stamp}.json",
    )


@app.route("/api/db/export-responses-csv", methods=["GET"])
def api_db_export_responses_csv():
    denied = _require_db_vault()
    if denied:
        return denied

    base_url = request.host_url.rstrip("/")
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["ID", "Candidate Name", "Candidate Email", "Role", "Company", "Status", "Digital Signature", "Candidate Note", "Responded At", "Portal URL"]
    )
    for offer in list_offers():
        writer.writerow(
            [
                offer.get("id", ""),
                offer.get("candidate_name", ""),
                offer.get("candidate_email", ""),
                offer.get("role_title", ""),
                offer.get("company_name", ""),
                offer.get("status", "Draft"),
                offer.get("signer_name", ""),
                offer.get("candidate_note", ""),
                offer.get("responded_at", ""),
                f"{base_url}/offer/{offer.get('token', '')}" if offer.get("token") else "",
            ]
        )
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    return send_file(
        io.BytesIO(buf.getvalue().encode("utf-8-sig")),
        mimetype="text/csv; charset=utf-8",
        as_attachment=True,
        download_name=f"Candidate_Portal_Responses_{stamp}.csv",
    )


@app.route("/api/db/offers/<offer_id>/status", methods=["PATCH"])
def api_db_update_offer_status(offer_id: str):
    denied = _require_db_vault()
    if denied:
        return denied
    data = request.get_json(silent=True) or {}
    new_status = (data.get("status") or "").strip()
    if new_status not in ("Draft", "Sent", "Accepted", "Declined"):
        return jsonify({"error": "Invalid status value."}), 400
    updated = update_offer_status(offer_id, new_status)
    if not updated:
        return jsonify({"error": "Offer record not found."}), 404
    return jsonify({"offer": updated, "summary": get_db_vault_summary()})


@app.route("/api/db/purge-drafts", methods=["POST"])
def api_db_purge_drafts():
    denied = _require_db_vault()
    if denied:
        return denied
    removed = purge_drafts()
    payload = _build_vault_payload()
    payload["removed_count"] = removed
    return jsonify(payload)


@app.route("/api/db/clear-logs", methods=["POST"])
def api_db_clear_logs():
    denied = _require_db_vault()
    if denied:
        return denied
    removed = clear_dispatch_logs()
    payload = _build_vault_payload()
    payload["removed_count"] = removed
    return jsonify(payload)


@app.route("/api/offers/<offer_id>", methods=["DELETE"])
@_require_perm("can_soft_delete")
def api_delete_offer(offer_id: str):
    ctx = _current_user_ctx()
    soft = soft_delete_offer(offer_id, actor=ctx["username"])
    if not soft:
        return jsonify({"error": "Offer not found"}), 404
    _audit("offer_soft_deleted", "offer", offer_id, details=soft.get("candidate_name", ""))
    return jsonify({"deleted": True, "recycle_bin": True})


def _list_word_templates_index() -> List[Dict[str, Any]]:
    _invalidate_aux_cache("studio_settings")
    raw = get_setting("word_docx_templates_index", "[]")
    try:
        items = json.loads(raw or "[]")
        return items if isinstance(items, list) else []
    except Exception:
        return []


def _save_word_templates_index(items: List[Dict[str, Any]], actor: str = "") -> None:
    set_setting("word_docx_templates_index", json.dumps(items), actor=actor)


def _get_word_template_bytes(slug: str) -> Optional[bytes]:
    clean = re.sub(r"[^a-zA-Z0-9_-]+", "", (slug or "").strip())
    if not clean:
        return None
    _invalidate_aux_cache("studio_settings")
    b64 = get_setting(f"word_docx_bin::{clean}", "")
    if not b64:
        return None
    try:
        return base64.b64decode(b64)
    except Exception:
        return None


@app.route("/api/export-docx", methods=["POST"])
def api_export_docx():
    data = request.get_json(silent=True) or {}
    html_content = data.get("html") or ""
    merge_data = data.get("merge_data") or {}
    engine = (data.get("engine") or "auto").strip().lower()
    tpl_slug = (data.get("word_template_slug") or "").strip()
    page_margin = (data.get("page_margin") or "normal").strip().lower()

    if data.get("apply_merge", True):
        html_content = render_merge_fields(html_content, merge_data)

    tpl_bytes: Optional[bytes] = None
    if tpl_slug and engine != "openxml":
        tpl_bytes = _get_word_template_bytes(tpl_slug)

    candidate_name = (merge_data.get("candidate_name") or "Candidate").strip()
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", candidate_name).strip("_") or "Offer_Letter"
    try:
        docx_bytes, used_engine = generate_dual_word_docx(
            engine=engine,
            html_content=html_content,
            merge_data=merge_data,
            template_bytes=tpl_bytes,
            title=f"Offer Letter - {candidate_name}",
            page_margin=page_margin,
        )
    except Exception as exc:
        return jsonify({"error": f"Dual Word Engine failed: {exc}"}), 400

    resp = send_file(
        io.BytesIO(docx_bytes),
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        as_attachment=True,
        download_name=f"Offer_Letter_{safe_name}.docx",
    )
    resp.headers["X-Word-Engine"] = used_engine
    return resp


@app.route("/api/export-pdf", methods=["POST"])
def api_export_pdf():
    data = request.get_json(silent=True) or {}
    html_content = data.get("html") or ""
    merge_data = data.get("merge_data") or {}
    if data.get("apply_merge", True):
        html_content = render_merge_fields(html_content, merge_data)

    status_val = (data.get("status") or "Draft").strip()
    page_margin = (data.get("page_margin") or "normal").strip().lower()
    watermark = "" if status_val in ("Approved", "Sent", "Accepted") else f"{status_val.upper()} - NOT APPROVED"
    candidate_name = (merge_data.get("candidate_name") or "Candidate").strip()
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", candidate_name).strip("_") or "Offer_Letter"
    pdf_bytes = html_to_pdf_bytes(
        html_content,
        title=f"Offer Letter - {candidate_name}",
        watermark=watermark,
        page_margin=page_margin,
    )

    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"Offer_Letter_{safe_name}.pdf",
    )


@app.route("/api/word-templates", methods=["GET", "POST"])
@_require_perm("can_draft_offers")
def api_word_templates():
    ctx = _current_user_ctx()
    if request.method == "GET":
        return jsonify({"templates": _list_word_templates_index()})

    if "file" not in request.files:
        return jsonify({"error": "Upload a valid .docx Word template file."}), 400
    f = request.files["file"]
    fname = (f.filename or "").strip()
    if not fname.lower().endswith(".docx"):
        return jsonify({"error": "Only .docx Word template files are supported."}), 400
    raw = f.read()
    if len(raw) > 5 * 1024 * 1024:
        return jsonify({"error": "Word template exceeds 5 MB limit."}), 400

    try:
        info = inspect_docxtpl_bytes(raw)
    except Exception as exc:
        return jsonify({"error": f"Invalid .docx template: {exc}"}), 400

    label = (request.form.get("name") or os.path.splitext(os.path.basename(fname))[0] or "Word Template").strip()[:80]
    slug = f"wtpl-{secrets.token_hex(4)}"
    rec = {
        "slug": slug,
        "name": label,
        "filename": os.path.basename(fname),
        "size_bytes": len(raw),
        "variables": info.get("variables") or [],
        "paragraph_count": info.get("paragraph_count") or 0,
        "table_count": info.get("table_count") or 0,
        "uploaded_by": ctx["username"],
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }
    set_setting(f"word_docx_bin::{slug}", base64.b64encode(raw).decode("ascii"), actor=ctx["username"])
    items = _list_word_templates_index()
    items.insert(0, rec)
    _save_word_templates_index(items[:25], actor=ctx["username"])
    _audit("word_template_uploaded", "word_template", slug, details=f"{label} ({len(raw)} bytes)")
    return jsonify({"ok": True, "template": rec})


@app.route("/api/word-templates/<slug>", methods=["DELETE"])
@_require_perm("can_draft_offers")
def api_delete_word_template(slug: str):
    ctx = _current_user_ctx()
    items = _list_word_templates_index()
    kept = [x for x in items if x.get("slug") != slug]
    if len(kept) == len(items):
        return jsonify({"error": "Word template not found."}), 404
    _save_word_templates_index(kept, actor=ctx["username"])
    set_setting(f"word_docx_bin::{slug}", "", actor=ctx["username"])
    _audit("word_template_deleted", "word_template", slug)
    return jsonify({"deleted": True})


@app.route("/api/word-templates/starter.docx", methods=["GET"])
@_require_perm("can_draft_offers")
def api_download_starter_docxtpl():
    raw = build_starter_docxtpl_bytes()
    return send_file(
        io.BytesIO(raw),
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        as_attachment=True,
        download_name="HackerRank_Dual_Engine_Starter_Template.docx",
    )


@app.route("/api/import-docx", methods=["POST"])
@_require_perm("can_draft_offers")
def api_import_docx():
    if "file" not in request.files:
        return jsonify({"error": "No .docx file uploaded"}), 400
    f = request.files["file"]
    if not f.filename or not f.filename.lower().endswith(".docx"):
        return jsonify({"error": "Please upload a valid .docx Word document"}), 400
    try:
        imported_html = docx_bytes_to_html(f.read())
    except Exception as exc:
        return jsonify({"error": f"Could not parse .docx file: {exc}"}), 400
    return jsonify({"html": imported_html, "filename": f.filename})


@app.route("/api/smtp-config", methods=["GET", "POST"])
def api_smtp_config():
    if request.method == "GET":
        saved = _load_persisted_smtp()
        return jsonify(
            {
                "provider": saved.get("provider") or "google",
                "host": os.getenv("SMTP_HOST") or saved.get("host") or "smtp.gmail.com",
                "port": os.getenv("SMTP_PORT") or str(saved.get("port") or "587"),
                "username": os.getenv("SMTP_USER") or saved.get("username") or "",
                "from_name": os.getenv("SMTP_FROM_NAME") or saved.get("from_name") or "HR & Talent Team",
                "from_email": os.getenv("SMTP_FROM_EMAIL") or saved.get("from_email") or "",
                "security": os.getenv("SMTP_SECURITY") or saved.get("security") or "tls",
                "has_env_password": bool(os.getenv("SMTP_PASSWORD") or saved.get("password")),
            }
        )

    data = request.get_json(silent=True) or {}
    provider = (data.get("provider") or "google").strip().lower()
    saved_prev = _load_persisted_smtp()
    password = data.get("password") or saved_prev.get("password") or (os.getenv("SMTP_PASSWORD", "") if provider == "google" else "")
    updates = {
        "SMTP_HOST": (data.get("host") or "").strip(),
        "SMTP_PORT": str(data.get("port") or "587").strip(),
        "SMTP_USER": (data.get("username") or "").strip(),
        "SMTP_FROM_NAME": (data.get("from_name") or "HR & Talent Team").strip(),
        "SMTP_FROM_EMAIL": (data.get("from_email") or "").strip(),
        "SMTP_SECURITY": (data.get("security") or "tls").strip(),
    }
    if password:
        updates["SMTP_PASSWORD"] = password

    # Persist encrypted runtime SMTP across serverless Vercel containers & cold starts
    ctx = _current_user_ctx()
    _save_persisted_smtp(
        {
            "provider": provider,
            "host": updates["SMTP_HOST"],
            "port": updates["SMTP_PORT"],
            "username": updates["SMTP_USER"],
            "from_name": updates["SMTP_FROM_NAME"],
            "from_email": updates["SMTP_FROM_EMAIL"],
            "security": updates["SMTP_SECURITY"],
            "password": password,
        },
        actor=ctx.get("username") or "admin",
    )

    persisted_to_env = True
    if provider == "google":
        existing_lines: List[str] = []
        seen_keys = set()
        if ENV_PATH.exists():
            for raw_line in ENV_PATH.read_text(encoding="utf-8").splitlines():
                stripped = raw_line.strip()
                if stripped and not stripped.startswith("#") and "=" in stripped:
                    key = stripped.split("=", 1)[0].strip()
                    if key in updates:
                        existing_lines.append(f'{key}="{updates[key]}"')
                        seen_keys.add(key)
                        continue
                existing_lines.append(raw_line)
        for key, val in updates.items():
            if key not in seen_keys:
                existing_lines.append(f'{key}="{val}"')

        try:
            ENV_PATH.write_text("\n".join(existing_lines).rstrip() + "\n", encoding="utf-8")
        except OSError:
            persisted_to_env = False
        for key, val in updates.items():
            os.environ[key] = val

    return jsonify(
        {
            "saved": True,
            "provider": provider,
            "persisted_to_env": persisted_to_env,
            "persisted_to_db": True,
            "has_env_password": bool(password or os.environ.get("SMTP_PASSWORD")),
        }
    )


@app.route("/api/smtp-test", methods=["POST"])
def api_smtp_test():
    data = request.get_json(silent=True) or {}
    cfg, err = _resolve_smtp_settings(data)
    if err:
        return jsonify({"ok": False, "error": err}), 400
    try:
        with _open_smtp_client(cfg) as client:
            code, resp_bytes = client.noop()
        resp_msg = resp_bytes.decode("utf-8", "ignore") if isinstance(resp_bytes, (bytes, bytearray)) else str(resp_bytes)
        return jsonify(
            {
                "ok": True,
                "provider": cfg["provider"],
                "message": f"Verified {cfg['provider'].title()} SMTP ({cfg['host']}:{cfg['port']}) — Server response: {code} {resp_msg}",
            }
        )
    except Exception as exc:
        return jsonify({"ok": False, "error": _format_smtp_error(exc)}), 400


@app.route("/api/dispatch-logs", methods=["GET"])
def api_dispatch_logs():
    return jsonify({"logs": list_dispatch_logs()})


CAMPUS_CREW_CC_EMAIL = "campuscrew@hackerrank.com"


def _merge_cc_emails(raw_cc: str = "", include_campus_crew: bool = False) -> Tuple[List[str], str]:
    cc_list, err = _parse_cc_emails(raw_cc or "")
    if err:
        return [], err
    if include_campus_crew:
        seen = {e.lower() for e in cc_list}
        if CAMPUS_CREW_CC_EMAIL.lower() not in seen:
            cc_list.append(CAMPUS_CREW_CC_EMAIL)
    return cc_list, ""


@app.route("/api/send-offer", methods=["POST"])
@_require_perm("can_send_single")
def api_send_offer():
    ctx = _current_user_ctx()
    data = request.get_json(silent=True) or {}
    if "can_approve_offers" not in ctx["permissions"]:
        oid = data.get("offer_id")
        existing = get_offer_by_id(oid) if oid else None
        if not existing or existing.get("status") not in ("Approved", "Sent"):
            return jsonify({"error": "Only Approved offers can be sent by your role. Submit for approval first."}), 403
    merge_data = data.get("merge_data") or {}
    template_html = data.get("template_html") or ""
    rendered_html = render_merge_fields(template_html, merge_data)

    candidate_name = (merge_data.get("candidate_name") or "").strip()
    candidate_email = (merge_data.get("candidate_email") or "").strip()
    role_title = (merge_data.get("role_title") or "Role").strip()
    company_name = (merge_data.get("company_name") or "Company").strip()
    subject = render_merge_fields(
        data.get("subject") or f"Offer Letter - {company_name} {role_title}",
        merge_data,
        escape_html=False,
    )

    if not _is_valid_email(candidate_email):
        return jsonify({"error": "Please enter a valid End-User (Candidate) email address."}), 400

    cc_list, cc_err = _merge_cc_emails(data.get("cc") or "", bool(data.get("cc_campus_crew", False)))
    if cc_err:
        return jsonify({"error": cc_err}), 400

    cc_list, cc_err = _merge_cc_emails(data.get("cc") or "", bool(data.get("cc_campus_crew", False)))
    if cc_err:
        return jsonify({"error": cc_err}), 400

    smtp_cfg, err = _resolve_smtp_settings(data.get("smtp") or {})
    if err:
        return jsonify({"error": err}), 400

    include_confirmation_link = bool(data.get("include_confirmation_link", False))
    bcc_self = bool(data.get("bcc_self", False))
    bcc_list = [smtp_cfg["username"]] if bcc_self and _is_valid_email(smtp_cfg["username"]) else []

    offer = upsert_offer(
        offer_id=data.get("offer_id"),
        candidate_name=candidate_name or "Candidate",
        candidate_email=candidate_email,
        role_title=role_title,
        company_name=company_name,
        subject=subject,
        template_html=template_html,
        rendered_html=rendered_html,
        merge_data=merge_data,
        status="Sent",
        mark_sent=True,
        actor=ctx["username"],
        actor_role=ctx["role_key"],
    )

    base_url = request.host_url.rstrip("/")
    portal_url = f"{base_url}/offer/{offer['token']}"
    msg, pdf_bytes, pdf_filename, msg_id = _build_offer_email(
        smtp_cfg=smtp_cfg,
        candidate_name=candidate_name or "Candidate",
        candidate_email=candidate_email,
        role_title=role_title,
        company_name=company_name,
        subject=subject,
        rendered_html=rendered_html,
        merge_data=merge_data,
        portal_url=portal_url,
        email_body_template=(data.get("email_body") or "").strip(),
        intro_note=(data.get("intro_note") or "").strip(),
        include_letter_text=bool(data.get("include_letter_text", False)),
        include_confirmation_link=include_confirmation_link,
        cc_list=cc_list,
        bcc_list=bcc_list,
        page_margin=(data.get("page_margin") or "normal").strip().lower(),
    )

    envelope_from = smtp_cfg["username"] if "@" in smtp_cfg["username"] else smtp_cfg["from_email"]
    recipients = [candidate_email] + cc_list + bcc_list
    try:
        with _open_smtp_client(smtp_cfg) as client:
            refused = client.sendmail(envelope_from, recipients, msg.as_string())
        if refused and candidate_email in refused:
            raise RuntimeError(f"Recipient mailbox rejected email: {refused[candidate_email]}")
    except Exception as exc:
        err_msg = _format_smtp_error(exc)
        update_offer_status(offer["id"], "Draft")
        log_dispatch(
            offer_id=offer["id"],
            batch_id="single",
            recipient_email=candidate_email,
            cc_emails=", ".join(cc_list),
            subject=subject,
            attachment_name=pdf_filename,
            delivery_status="failed",
            error_message=err_msg,
        )
        return jsonify(
            {
                "error": f"SMTP send failed: {err_msg}",
                "offer": offer,
                "portal_url": portal_url,
            }
        ), 500

    sent_offer = offer
    _audit("offer_sent", "offer", sent_offer["id"], after_state="Sent", details=candidate_email)
    log_dispatch(
        offer_id=sent_offer["id"],
        batch_id="single",
        recipient_email=candidate_email,
        cc_emails=", ".join(cc_list),
        subject=subject,
        attachment_name=pdf_filename,
        delivery_status="sent",
    )

    return jsonify(
        {
            "sent": True,
            "offer": sent_offer,
            "portal_url": portal_url,
            "verification": {
                "server_accepted": True,
                "message_id": msg_id,
                "provider": smtp_cfg["provider"],
                "smtp_host": f"{smtp_cfg['host']}:{smtp_cfg['port']}",
                "from_email": envelope_from,
                "to_email": candidate_email,
                "cc": cc_list,
                "bcc_self": bcc_self,
                "pdf_filename": pdf_filename,
                "pdf_size_kb": round(len(pdf_bytes) / 1024, 1),
                "confirmation_link_included": include_confirmation_link,
                "portal_url": portal_url if include_confirmation_link else "",
                "sent_at": sent_offer.get("sent_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            },
        }
    )


@app.route("/api/bulk-send-offers", methods=["POST"])
@_require_perm("can_send_bulk")
def api_bulk_send_offers():
    ctx = _current_user_ctx()
    data = request.get_json(silent=True) or {}
    template_html = data.get("template_html") or ""
    base_merge_data = dict(data.get("base_merge_data") or {})
    candidates = data.get("candidates") or []
    if not isinstance(candidates, list) or not candidates:
        return jsonify({"error": "Please add at least one candidate row before bulk dispatching."}), 400

    cc_list, cc_err = _merge_cc_emails(data.get("cc") or "", bool(data.get("cc_campus_crew", False)))
    if cc_err:
        return jsonify({"error": cc_err}), 400

    cc_list, cc_err = _merge_cc_emails(data.get("cc") or "", bool(data.get("cc_campus_crew", False)))
    if cc_err:
        return jsonify({"error": cc_err}), 400

    smtp_cfg, err = _resolve_smtp_settings(data.get("smtp") or {})
    if err:
        return jsonify({"error": err}), 400

    subject_tpl = (data.get("subject") or "").strip()
    email_body_tpl = (data.get("email_body") or "").strip()
    include_letter_text = bool(data.get("include_letter_text", False))
    include_confirmation_link = bool(data.get("include_confirmation_link", False))
    bcc_self = bool(data.get("bcc_self", False))
    bcc_list = [smtp_cfg["username"]] if bcc_self and _is_valid_email(smtp_cfg["username"]) else []
    base_url = request.host_url.rstrip("/")
    batch_id = f"bulk-{int(time.time())}"

    # Validate every candidate row upfront so malformed entries are reported clearly
    prepared: List[Dict[str, Any]] = []
    for idx, row in enumerate(candidates):
        if not isinstance(row, dict):
            return jsonify({"error": f"Row {idx + 1}: invalid candidate payload."}), 400
        c_name = (row.get("candidate_name") or "").strip()
        g_name = (row.get("greeting_name") or "").strip() or c_name
        c_email = (row.get("candidate_email") or "").strip()
        inst = (row.get("institution") or "").strip()

        if not c_name:
            return jsonify({"error": f"Row {idx + 1}: Candidate Full Name is required."}), 400
        if not _is_valid_email(c_email):
            return jsonify({"error": f"Row {idx + 1}: Invalid email address '{c_email}'."}), 400

        row_merge = {
            **base_merge_data,
            "candidate_name": c_name,
            "greeting_name": g_name,
            "candidate_email": c_email,
        }
        if inst:
            row_merge["institution"] = inst

        prepared.append(
            {
                "index": idx,
                "candidate_name": c_name,
                "greeting_name": g_name,
                "candidate_email": c_email,
                "institution": row_merge.get("institution", ""),
                "merge_data": row_merge,
            }
        )

    results: List[Dict[str, Any]] = []
    sent_count = 0
    failed_count = 0
    envelope_from = smtp_cfg["username"] if "@" in smtp_cfg["username"] else smtp_cfg["from_email"]

    try:
        client = _open_smtp_client(smtp_cfg)
    except Exception as exc:
        return jsonify({"error": f"SMTP connection failed: {_format_smtp_error(exc)}"}), 400

    try:
        for pos, item in enumerate(prepared):
            row_merge = item["merge_data"]
            role_title = (row_merge.get("role_title") or "Role").strip()
            company_name = (row_merge.get("company_name") or "Company").strip()
            rendered_html = render_merge_fields(template_html, row_merge)
            subject = render_merge_fields(
                subject_tpl or f"Offer Letter - {company_name} {role_title}",
                row_merge,
                escape_html=False,
            )

            offer = upsert_offer(
                offer_id=None,
                candidate_name=item["candidate_name"],
                candidate_email=item["candidate_email"],
                role_title=role_title,
                company_name=company_name,
                subject=subject,
                template_html=template_html,
                rendered_html=rendered_html,
                merge_data=row_merge,
                status="Draft",
                mark_sent=False,
            )
            portal_url = f"{base_url}/offer/{offer['token']}"
            msg, pdf_bytes, pdf_filename, msg_id = _build_offer_email(
                smtp_cfg=smtp_cfg,
                candidate_name=item["candidate_name"],
                candidate_email=item["candidate_email"],
                role_title=role_title,
                company_name=company_name,
                subject=subject,
                rendered_html=rendered_html,
                merge_data=row_merge,
                portal_url=portal_url,
                email_body_template=email_body_tpl,
                intro_note="",
                include_letter_text=include_letter_text,
                include_confirmation_link=include_confirmation_link,
                cc_list=cc_list,
                bcc_list=bcc_list,
            )

            recipients = [item["candidate_email"]] + cc_list + bcc_list
            try:
                try:
                    refused = client.sendmail(envelope_from, recipients, msg.as_string())
                except smtplib.SMTPServerDisconnected:
                    client = _open_smtp_client(smtp_cfg)
                    refused = client.sendmail(envelope_from, recipients, msg.as_string())

                if refused and item["candidate_email"] in refused:
                    raise RuntimeError(f"Mailbox rejected: {refused[item['candidate_email']]}")

                sent_offer = upsert_offer(
                    offer_id=offer["id"],
                    candidate_name=item["candidate_name"],
                    candidate_email=item["candidate_email"],
                    role_title=role_title,
                    company_name=company_name,
                    subject=subject,
                    template_html=template_html,
                    rendered_html=rendered_html,
                    merge_data=row_merge,
                    status="Sent",
                    mark_sent=True,
                )
                log_dispatch(
                    offer_id=sent_offer["id"],
                    batch_id=batch_id,
                    recipient_email=item["candidate_email"],
                    cc_emails=", ".join(cc_list),
                    subject=subject,
                    attachment_name=pdf_filename,
                    delivery_status="sent",
                )
                sent_count += 1
                results.append(
                    {
                        "index": item["index"],
                        "candidate_name": item["candidate_name"],
                        "candidate_email": item["candidate_email"],
                        "ok": True,
                        "message_id": msg_id,
                        "pdf_filename": pdf_filename,
                        "pdf_size_kb": round(len(pdf_bytes) / 1024, 1),
                        "portal_url": portal_url if include_confirmation_link else "",
                        "offer": sent_offer,
                    }
                )
            except Exception as exc:
                err_msg = _format_smtp_error(exc)
                log_dispatch(
                    offer_id=offer["id"],
                    batch_id=batch_id,
                    recipient_email=item["candidate_email"],
                    cc_emails=", ".join(cc_list),
                    subject=subject,
                    attachment_name=pdf_filename,
                    delivery_status="failed",
                    error_message=err_msg,
                )
                failed_count += 1
                results.append(
                    {
                        "index": item["index"],
                        "candidate_name": item["candidate_name"],
                        "candidate_email": item["candidate_email"],
                        "ok": False,
                        "error": err_msg,
                    }
                )

            if pos < len(prepared) - 1:
                time.sleep(0.55)
    finally:
        try:
            client.quit()
        except Exception:
            pass

    return jsonify(
        {
            "total": len(prepared),
            "batch_id": batch_id,
            "provider": smtp_cfg["provider"],
            "smtp_host": f"{smtp_cfg['host']}:{smtp_cfg['port']}",
            "from_email": envelope_from,
            "confirmation_link_included": include_confirmation_link,
            "sent_count": sent_count,
            "failed_count": failed_count,
            "results": results,
        }
    )


ANNOUNCEMENT_CATEGORIES: List[Dict[str, str]] = [
    {
        "key": "formal",
        "label": "Formal Announcement",
        "badge": "FORMAL ANNOUNCEMENT",
        "emoji": "📋",
        "header_title": "HackerRank Campus Crew · Formal Announcement",
        "accent": "#068932",
        "tint": "#f0fdf4",
        "border": "#86efac",
        "default_subject": "Official Update from HackerRank Campus Crew",
        "default_body": "Hope you're having a great week!\n\nWe wanted to share an important formal update with our Campus Ambassadors and Campus Crew members. Please review the details below and reply directly if you have any questions.",
    },
    {
        "key": "test",
        "label": "Test Announcement",
        "badge": "TEST ANNOUNCEMENT",
        "emoji": "🧪",
        "header_title": "HackerRank Campus Crew · Test Announcement",
        "accent": "#0284c7",
        "tint": "#f0f9ff",
        "border": "#7dd3fc",
        "default_subject": "[TEST] Preview Check — HackerRank Campus Crew Announcement",
        "default_body": "This is a **test announcement** sent to verify email formatting, greeting merge fields, and link/QR rendering before formal dispatch.",
    },
]
ANNOUNCEMENT_TOPIC_PRESETS: List[Dict[str, str]] = [
    {"key": "general", "label": "General Notice", "default_subject": "Quick update from HackerRank Campus Crew", "default_body": "Hope you're having a great week!\n\nWe wanted to share an important update with our Campus Ambassadors and Campus Crew members. Please take a quick look when you have a moment."},
    {"key": "event", "label": "Event & Workshop Drive", "default_subject": "Upcoming HackerRank campus session & workshop", "default_body": "We're putting together an upcoming HackerRank campus workshop and would love to have you and your peers join us.\n\nGo ahead and save your spot early — let us know if you need help coordinating on your campus."},
    {"key": "deadline", "label": "Deadline / Submission Reminder", "default_subject": "Friendly reminder on your upcoming submission", "default_body": "Just a quick heads-up that the current submission window is closing soon.\n\nWhenever you get a chance today, please wrap up your pending step so everything stays on track."},
    {"key": "policy", "label": "Policy & Guidelines", "default_subject": "Note on updated Campus Crew guidelines", "default_body": "We made a few updates to our HackerRank Campus Crew guidelines and wanted to keep you in the loop right away.\n\nPlease review the notes when you get a minute, and reply back if you have any questions."},
    {"key": "recognition", "label": "Recognition & Results", "default_subject": "Recognition & shortlist update from HackerRank Campus Crew", "default_body": "We're delighted to recognize our standout Campus Ambassadors and newest Campus Crew contributors!\n\nThank you for the energy, leadership, and effort you've brought to your campus community."},
]
ANNOUNCEMENT_CATEGORY_MAP: Dict[str, Dict[str, str]] = {
    **{c["key"]: c for c in ANNOUNCEMENT_CATEGORIES},
    **{t["key"]: {**ANNOUNCEMENT_CATEGORIES[0], **t} for t in ANNOUNCEMENT_TOPIC_PRESETS},
}
POLL_FIELD_TYPES = {"string", "phone", "number", "email", "url", "date", "select", "textarea"}
NEWSLETTER_MAX_BYTES = 50 * 1024 * 1024
NEWSLETTER_DIRECT_ATTACH_MAX = 18 * 1024 * 1024
NEWSLETTER_CHUNK_BYTES = 1572864  # 1.5 MB chunks (safe under Vercel 4.5 MB request cap)
NEWSLETTER_ALLOWED_EXTS = {".pdf", ".pptx", ".ppt", ".docx", ".doc", ".zip", ".png", ".jpg", ".jpeg", ".webp", ".txt"}


def _uploads_root() -> Path:
    base = Path("/tmp/offer_studio_uploads") if os.getenv("VERCEL") else (BASE_DIR / "uploads")
    target = base / "newsletters"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _chunks_root() -> Path:
    base = Path("/tmp/offer_studio_uploads") if os.getenv("VERCEL") else (BASE_DIR / "uploads")
    target = base / "newsletter_chunks"
    target.mkdir(parents=True, exist_ok=True)
    return target


def _format_size_label(size_bytes: int) -> str:
    b = max(0, int(size_bytes or 0))
    if b >= 1024 * 1024:
        return f"{b / (1024 * 1024):.2f} MB"
    if b >= 1024:
        return f"{b / 1024:.1f} KB"
    return f"{b} B"


def _xlsx_to_matrix(raw_bytes: bytes) -> List[List[str]]:
    """Parse first worksheet of an .xlsx workbook using Python stdlib zipfile + ElementTree."""
    matrix: List[List[str]] = []
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        shared_strings: List[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.iter():
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = [t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"]
                    shared_strings.append("".join(parts))

        sheet_names = sorted(
            [n for n in zf.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")]
        )
        if not sheet_names:
            return matrix
        sheet_root = ET.fromstring(zf.read(sheet_names[0]))
        for row_el in sheet_root.iter():
            if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                continue
            row_vals: Dict[int, str] = {}
            max_col = -1
            for c_el in row_el:
                if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                    continue
                ref = c_el.attrib.get("r", "")
                col_letters = "".join(ch for ch in ref if ch.isalpha()).upper()
                col_idx = 0
                for ch in col_letters:
                    col_idx = col_idx * 26 + (ord(ch) - ord("A") + 1)
                col_idx = (col_idx - 1) if col_idx > 0 else (max_col + 1)
                max_col = max(max_col, col_idx)

                c_type = c_el.attrib.get("t", "")
                val = ""
                if c_type == "inlineStr":
                    val = "".join(t.text or "" for t in c_el.iter() if t.tag.endswith("}t") or t.tag == "t")
                else:
                    v_el = next((ch for ch in c_el if ch.tag.endswith("}v") or ch.tag == "v"), None)
                    raw_v = (v_el.text or "") if v_el is not None else ""
                    if c_type == "s" and raw_v.isdigit():
                        idx_s = int(raw_v)
                        val = shared_strings[idx_s] if 0 <= idx_s < len(shared_strings) else ""
                    else:
                        val = raw_v
                row_vals[col_idx] = val.strip()
            if max_col >= 0:
                matrix.append([row_vals.get(i, "") for i in range(max_col + 1)])
    return matrix


def _parse_name_email_rows(raw_text: str = "", filename: str = "", raw_bytes: bytes = b"") -> Dict[str, Any]:
    """Parse pasted text, CSV/TSV, or XLSX strictly extracting Name and Email ID."""
    matrix: List[List[str]] = []
    ext = Path(filename or "").suffix.lower()
    if raw_bytes and ext == ".xlsx":
        matrix = _xlsx_to_matrix(raw_bytes)
    else:
        text_data = raw_text or raw_bytes.decode("utf-8-sig", errors="replace")
        lines = [ln for ln in text_data.splitlines() if ln.strip()]
        if lines:
            sample = "\n".join(lines[:10])
            delim = "\t" if "\t" in sample else ("," if "," in sample else ";")
            reader = csv.reader(lines, delimiter=delim)
            matrix = [[c.strip() for c in row] for row in reader if any(c.strip() for c in row)]

    if not matrix:
        return {"rows": [], "duplicates_skipped": 0, "invalid_rows": []}

    name_idx = 0
    email_idx = 1
    univ_idx = 2
    start_row = 0
    first_lower = [c.lower().strip() for c in matrix[0]]
    has_header = any(
        any(tok in cell for tok in ("email", "e-mail", "mail", "name", "student", "candidate", "university", "college", "institution"))
        for cell in first_lower
    ) and not any(_is_valid_email(cell) for cell in matrix[0])
    if has_header:
        start_row = 1
        univ_idx = -1
        for idx, hdr in enumerate(first_lower):
            if any(k in hdr for k in ("email", "e-mail", "mail id")):
                email_idx = idx
            elif any(k in hdr for k in ("university", "institution", "college", "campus")):
                univ_idx = idx
            elif "name" in hdr:
                name_idx = idx
        if name_idx == email_idx:
            name_idx = 1 if email_idx == 0 else 0

    rows: List[Dict[str, str]] = []
    seen_emails: set[str] = set()
    duplicates_skipped = 0
    invalid_rows: List[str] = []

    for r_num, cells in enumerate(matrix[start_row:], start=start_row + 1):
        clean_cells = [c.strip() for c in cells]
        if not any(clean_cells):
            continue
        raw_name = clean_cells[name_idx] if name_idx < len(clean_cells) else ""
        raw_email = clean_cells[email_idx] if email_idx < len(clean_cells) else ""
        raw_univ = clean_cells[univ_idx] if (0 <= univ_idx < len(clean_cells)) else ""
        # Handle reversed 2-column row gracefully
        if not _is_valid_email(raw_email) and _is_valid_email(raw_name):
            raw_name, raw_email = raw_email, raw_name
        elif len(clean_cells) >= 2 and not raw_email and _is_valid_email(clean_cells[1]):
            raw_email = clean_cells[1]

        email_norm = raw_email.strip().lower()
        name_clean = re.sub(r"\s+", " ", raw_name).strip()
        univ_clean = re.sub(r"\s+", " ", raw_univ).strip()
        if not _is_valid_email(email_norm):
            invalid_rows.append(f"Row {r_num}: invalid Email ID '{raw_email or '-'}'")
            continue
        if not name_clean:
            invalid_rows.append(f"Row {r_num}: missing Name for '{email_norm}'")
            continue
        if email_norm in seen_emails:
            duplicates_skipped += 1
            continue
        seen_emails.add(email_norm)
        rows.append({"name": name_clean, "email": email_norm, "university": univ_clean})

    return {"rows": rows, "duplicates_skipped": duplicates_skipped, "invalid_rows": invalid_rows}


def _markdown_inline_html(escaped_line: str) -> str:
    """Convert inline Markdown (**bold**, *italic*, `code`, [label](url), bare URLs) on already-escaped text."""
    # Markdown links [label](https://...)
    def _md_link(m: re.Match) -> str:
        lbl = m.group(1)
        url = html.unescape(m.group(2)).strip()
        if not re.match(r"^https?://", url, re.IGNORECASE):
            return lbl
        safe_u = html.escape(url, quote=True)
        return f'<a href="{safe_u}" style="color:#068932;text-decoration:underline;">{lbl}</a>'

    out = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", _md_link, escaped_line)
    # Bare URLs not already inside href="..." or >...</a>
    out = re.sub(
        r'(?<![">=/])(https?://[^\s<]+)',
        lambda m: f'<a href="{html.escape(html.unescape(m.group(1)), quote=True)}" style="color:#068932;text-decoration:underline;">{m.group(1)}</a>',
        out,
    )
    out = re.sub(r"`([^`]+)`", r'<code style="background:#f1f5f9;padding:1px 4px;border-radius:3px;">\1</code>', out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"__(.+?)__", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<em>\1</em>", out)
    out = re.sub(r"(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"<em>\1</em>", out)
    return out


def _render_human_markdown_html(raw_text: str) -> str:
    """Render Markdown cleanly into simple, natural Gmail-style paragraphs and bullet lists."""
    blocks = re.split(r"\n\s*\n", (raw_text or "").strip())
    html_parts: List[str] = []
    for block in blocks:
        lines = [ln.rstrip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        is_list = all(re.match(r"^\s*[-*•]\s+", ln) for ln in lines)
        if is_list:
            items = "".join(
                f'<li style="margin:0 0 4px;">{_markdown_inline_html(html.escape(re.sub(r"^\s*[-*•]\s+", "", ln)))}</li>'
                for ln in lines
            )
            html_parts.append(f'<ul style="margin:0 0 12px 18px;padding:0;color:#1f2937;">{items}</ul>')
        else:
            joined = "<br>".join(_markdown_inline_html(html.escape(ln)) for ln in lines)
            html_parts.append(f'<p style="margin:0 0 12px;color:#1f2937;font-size:14px;line-height:1.6;">{joined}</p>')
    return "".join(html_parts)


def _markdown_to_plain(raw_text: str) -> str:
    """Convert Markdown links to clean plain-text format while preserving emphasis markers naturally."""
    return re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r"\1 (\2)", raw_text or "")


def _has_markdown_markup(text: str) -> bool:
    return bool(re.search(r"(\*\*[^*]+\*\*|__[^_]+__|(?<!\*)\*[^*\n]+\*(?!\*)|\[[^\]]+\]\(https?://|`[^`]+`|^\s*[-*•]\s+)", text or "", re.MULTILINE))


def _extract_primary_link(*texts: str, explicit_url: str = "") -> str:
    cand = (explicit_url or "").strip()
    if cand and re.match(r"^https?://", cand, re.IGNORECASE):
        return cand
    for txt in texts:
        m_md = re.search(r"\[[^\]]+\]\((https?://[^\s)]+)\)", txt or "")
        if m_md and not _is_local_host_url(m_md.group(1)):
            return m_md.group(1)
        m_raw = re.search(r"(https?://[^\s<>)\]]+)", txt or "")
        if m_raw and not _is_local_host_url(m_raw.group(1)):
            return m_raw.group(1)
    return ""


def _generate_qr_png_bytes(url: str) -> Optional[bytes]:
    """Generate compact QR PNG locally; returns None cleanly if URL empty or QR generation fails."""
    if not url or not re.match(r"^https?://", url.strip(), re.IGNORECASE):
        return None
    try:
        import qrcode  # pure-Python QR matrix generator using Pillow
        qr = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=4,
            border=2,
        )
        qr.add_data(url.strip())
        qr.make(fit=True)
        img = qr.make_image(fill_color="#111827", back_color="#ffffff")
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception:
        return None


def _hr_icon_png_bytes() -> Optional[bytes]:
    p = BASE_DIR / "static" / "img" / "hackerrank-h-icon.png"
    try:
        return p.read_bytes() if p.exists() else None
    except Exception:
        return None


def _render_recipient_greeting(greeting_tpl: str, recipient_name: str, recipient_university: str) -> str:
    """Format '<Content> Name <Content> <University>' opening line cleanly without dangling blank text."""
    safe_name = recipient_name.strip() or "there"
    safe_univ = recipient_university.strip()
    tpl = (greeting_tpl or "").strip()
    if not tpl:
        return (
            f"Hello {safe_name} from {safe_univ}, hope you're doing great! Warm greetings from the HackerRank Campus Crew Team."
            if safe_univ
            else f"Hello {safe_name}, hope you're doing great! Warm greetings from the HackerRank Campus Crew Team."
        )
    if safe_univ:
        return (
            tpl.replace("{{name}}", safe_name)
            .replace("{{Name}}", safe_name)
            .replace("{{university}}", safe_univ)
            .replace("{{University}}", safe_univ)
            .strip()
        )
    # Preserve trailing comma cleanly when stripping optional university preposition phrase
    cleaned = re.sub(r"\s+(?:from|at|of|representing|@|-|·)\s*\{\{\s*university\s*\}\}", "", tpl, flags=re.IGNORECASE)
    cleaned = re.sub(r",?\s*\{\{\s*university\s*\}\}[!.]?", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.replace("{{name}}", safe_name).replace("{{Name}}", safe_name).strip()
    return cleaned or f"Hello {safe_name},"


def _apply_merge_vars(raw: str, safe_name: str, safe_univ: str) -> str:
    out = (raw or "").replace("{{name}}", safe_name).replace("{{Name}}", safe_name)
    out = out.replace("{{university}}", safe_univ).replace("{{University}}", safe_univ)
    return out.strip()


def _build_humanoid_html_doc(
    *,
    greeting_line: str,
    body_markdown_text: str,
    extra_lines: Optional[List[str]] = None,
    link_url: str = "",
    link_label: str = "",
    qr_src: str = "",
    logo_src: str = "",
    category_tag: str = "",
) -> str:
    """Build pure humanoid Gmail-like HTML supporting Markdown Bold/Italic, HackerRank emblem, and corner QR."""
    body_html = _render_human_markdown_html(body_markdown_text)
    extra_html = "".join(
        f'<p style="margin:0 0 12px;color:#1f2937;font-size:14px;line-height:1.6;">{_markdown_inline_html(html.escape(ln))}</p>'
        for ln in (extra_lines or []) if ln
    )
    logo_bar = ""
    if logo_src:
        tag_html = f'<span style="margin-left:8px;font-size:11px;font-weight:700;color:#065f46;background:#ecfdf5;border:1px solid #86efac;padding:2px 8px;border-radius:999px;">{html.escape(category_tag)}</span>' if category_tag else ""
        logo_bar = (
            f'<div style="display:flex;align-items:center;margin-bottom:14px;padding-bottom:10px;border-bottom:1px solid #e5e7eb;">'
            f'<img src="{logo_src}" width="26" height="26" alt="HackerRank" style="display:inline-block;border-radius:5px;vertical-align:middle;" />'
            f'<span style="margin-left:8px;font-size:14px;font-weight:700;color:#0f172a;vertical-align:middle;">HackerRank Campus Crew</span>'
            f'{tag_html}'
            f'</div>'
        )

    fallback_block = ""
    if link_url:
        safe_u = html.escape(link_url, quote=True)
        lbl = html.escape(link_label.strip() or "Open Link")
        fallback_block = (
            f'<div style="margin-top:8px;font-size:12.5px;color:#4b5563;">'
            f'{lbl}: <a href="{safe_u}" style="color:#068932;text-decoration:underline;word-break:break-all;">{html.escape(link_url)}</a>'
            f'</div>'
        )

    qr_cell = ""
    if link_url and qr_src:
        safe_u = html.escape(link_url, quote=True)
        qr_cell = (
            f'<td align="right" valign="bottom" style="padding-left:16px;width:104px;">'
            f'<a href="{safe_u}" style="text-decoration:none;">'
            f'<img src="{qr_src}" width="88" height="88" alt="Scan QR ({safe_u})" '
            f'style="display:block;border:1px solid #d1d5db;border-radius:6px;padding:3px;background:#ffffff;" />'
            f'</a>'
            f'<div style="font-size:10px;color:#6b7280;text-align:center;margin-top:3px;">Scan or use link</div>'
            f'</td>'
        )

    footer_table = f"""
<table width="100%" cellpadding="0" cellspacing="0" border="0" style="margin-top:16px;border-collapse:collapse;">
  <tr>
    <td align="left" valign="bottom" style="font-size:14px;color:#1f2937;line-height:1.5;">
      Warmly,<br>HackerRank Campus Crew Team
      {fallback_block}
    </td>
    {qr_cell}
  </tr>
</table>"""

    return f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:18px;background:#ffffff;font-family:Arial,Helvetica,sans-serif;color:#1f2937;">
  <div style="max-width:600px;">
    {logo_bar}
    <p style="margin:0 0 12px;font-size:14px;color:#1f2937;">{html.escape(greeting_line)}</p>
    {body_html}
    {extra_html}
    {footer_table}
  </div>
</body>
</html>"""


def _build_newsletter_email(
    *,
    recipient_name: str,
    subject_tpl: str,
    body_tpl: str,
    newsletter_asset: Optional[Dict[str, Any]] = None,
    newsletter_url: str = "",
    is_attached: bool = False,
) -> Dict[str, Any]:
    """Render pure humanoid Newsletter email with Markdown Bold/Italic support & corner QR."""
    safe_name = recipient_name.strip() or "there"
    subject = subject_tpl.replace("{{name}}", safe_name).replace("{{Name}}", safe_name).strip() or "HackerRank Campus Newsletter"
    body_rendered = body_tpl.replace("{{name}}", safe_name).replace("{{Name}}", safe_name).strip() or (
        "We've put together the latest edition of our HackerRank Campus Crew Newsletter and wanted to share it directly with you."
    )
    file_name = (newsletter_asset or {}).get("original_name") or "Newsletter_Edition.pdf"
    size_lbl = _format_size_label((newsletter_asset or {}).get("size_bytes", 0)) if newsletter_asset else ""

    extra_plain: List[str] = []
    if is_attached and newsletter_asset:
        extra_plain.append(f"I've attached {file_name} ({size_lbl}) right to this email so you can read it whenever you have a minute.")
        if newsletter_url and not _is_local_host_url(newsletter_url):
            extra_plain.append(f"You can also view it online here: {newsletter_url}")
    elif newsletter_url:
        lbl = f" ({size_lbl})" if size_lbl else ""
        extra_plain.append(f"Since {file_name}{lbl} is a larger edition, you can view or download it directly here: {newsletter_url}")

    usable_link = _extract_primary_link(
        body_rendered,
        explicit_url=(newsletter_url if (newsletter_url and (not is_attached or not _is_local_host_url(newsletter_url))) else ""),
    )
    qr_png = _generate_qr_png_bytes(usable_link) if usable_link else None

    plain_lines = [f"Hi {safe_name},", "", _markdown_to_plain(body_rendered), ""]
    for ex in extra_plain:
        plain_lines.extend([ex, ""])
    if usable_link and usable_link not in "\n".join(plain_lines):
        plain_lines.extend([f"Direct Link: {usable_link}", ""])
    plain_lines.extend([
        "If you have any thoughts or campus stories to share for the next one, just hit reply — would love to hear from you.",
        "",
        "Warmly,",
        "HackerRank Campus Crew Team",
    ])

    extra_html_lines = extra_plain + [
        "If you have any thoughts or campus stories to share for the next one, just hit reply — would love to hear from you."
    ]
    use_html = bool(_has_markdown_markup(body_rendered) or usable_link)
    qr_b64 = f"data:image/png;base64,{base64.b64encode(qr_png).decode('ascii')}" if qr_png else ""
    email_html = _build_humanoid_html_doc(
        greeting_line=f"Hi {safe_name},",
        body_markdown_text=body_rendered,
        extra_lines=extra_html_lines,
        link_url=usable_link,
        link_label="Direct link (if QR doesn't open)",
        qr_src=("cid:link_qr@hackerrank.studio" if qr_png else ""),
    ) if use_html else ""
    preview_html = _build_humanoid_html_doc(
        greeting_line=f"Hi {safe_name},",
        body_markdown_text=body_rendered,
        extra_lines=extra_html_lines,
        link_url=usable_link,
        link_label="Direct link (if QR doesn't open)",
        qr_src=qr_b64,
    )
    return {
        "subject": subject,
        "plain_body": "\n".join(plain_lines),
        "email_html": email_html,
        "preview_html": preview_html,
        "qr_png": qr_png,
        "link_url": usable_link,
    }


def _build_category_announcement_email(
    *,
    category_key: str,
    recipient_name: str,
    recipient_university: str = "",
    greeting_tpl: str = "",
    subject_tpl: str,
    body_tpl: str,
    action_label: str = "",
    action_url: str = "",
    include_logo: bool = True,
) -> Dict[str, Any]:
    """Render Announcement v2 supporting Formal/Test categories, University greeting, Logo, Markdown & corner QR."""
    cat = ANNOUNCEMENT_CATEGORY_MAP.get(category_key) or ANNOUNCEMENT_CATEGORIES[0]
    safe_name = recipient_name.strip() or "there"
    safe_univ = recipient_university.strip()
    subject = _apply_merge_vars(subject_tpl, safe_name, safe_univ) or cat["default_subject"]
    if category_key == "test" and "[test]" not in subject.lower():
        subject = f"[TEST] {subject}"
    greeting_line = _render_recipient_greeting(greeting_tpl, safe_name, safe_univ)
    body_rendered = _apply_merge_vars(body_tpl, safe_name, safe_univ) or cat["default_body"]

    usable_link = _extract_primary_link(body_rendered, explicit_url=action_url.strip())
    qr_png = _generate_qr_png_bytes(usable_link) if usable_link else None
    logo_png = _hr_icon_png_bytes() if include_logo else None

    plain_lines = [greeting_line, "", _markdown_to_plain(body_rendered), ""]
    if usable_link:
        lbl = action_label.strip() or "Here's the link"
        plain_lines.extend([f"{lbl}: {usable_link}", ""])
    plain_lines.extend(["Warmly,", "HackerRank Campus Crew Team"])

    use_html = bool(_has_markdown_markup(body_rendered) or usable_link or logo_png)
    qr_b64 = f"data:image/png;base64,{base64.b64encode(qr_png).decode('ascii')}" if qr_png else ""
    logo_b64 = f"data:image/png;base64,{base64.b64encode(logo_png).decode('ascii')}" if logo_png else ""
    link_lbl = action_label.strip() or "Direct link (if QR doesn't open)"
    cat_tag = "TEST ANNOUNCEMENT" if category_key == "test" else "Formal Announcement"
    email_html = _build_humanoid_html_doc(
        greeting_line=greeting_line,
        body_markdown_text=body_rendered,
        link_url=usable_link,
        link_label=link_lbl,
        qr_src=("cid:link_qr@hackerrank.studio" if qr_png else ""),
        logo_src=("cid:hr_icon@hackerrank.studio" if logo_png else ""),
        category_tag=cat_tag if category_key == "test" else "",
    ) if use_html else ""
    preview_html = _build_humanoid_html_doc(
        greeting_line=greeting_line,
        body_markdown_text=body_rendered,
        link_url=usable_link,
        link_label=link_lbl,
        qr_src=qr_b64,
        logo_src=logo_b64,
        category_tag=cat_tag if category_key == "test" else "",
    )
    return {
        "subject": subject,
        "plain_body": "\n".join(plain_lines),
        "email_html": email_html,
        "preview_html": preview_html,
        "qr_png": qr_png,
        "logo_png": logo_png,
        "link_url": usable_link,
    }


def _build_campaign_email_content(
    *,
    mode: str,
    category_key: str,
    recipient_name: str,
    recipient_university: str = "",
    greeting_tpl: str = "",
    subject_tpl: str,
    body_tpl: str,
    action_label: str = "",
    action_url: str = "",
    newsletter_asset: Optional[Dict[str, Any]] = None,
    newsletter_url: str = "",
    is_attached: bool = False,
    include_logo: bool = True,
) -> Tuple[str, str, str]:
    """Backwards-compatible wrapper returning (subject, plain_body, preview_html)."""
    bundle = _build_campaign_email_bundle(
        mode=mode,
        category_key=category_key,
        recipient_name=recipient_name,
        recipient_university=recipient_university,
        greeting_tpl=greeting_tpl,
        subject_tpl=subject_tpl,
        body_tpl=body_tpl,
        action_label=action_label,
        action_url=action_url,
        newsletter_asset=newsletter_asset,
        newsletter_url=newsletter_url,
        is_attached=is_attached,
        include_logo=include_logo,
    )
    return bundle["subject"], bundle["plain_body"], bundle["preview_html"]


def _build_campaign_email_bundle(
    *,
    mode: str,
    category_key: str,
    recipient_name: str,
    recipient_university: str = "",
    greeting_tpl: str = "",
    subject_tpl: str,
    body_tpl: str,
    action_label: str = "",
    action_url: str = "",
    newsletter_asset: Optional[Dict[str, Any]] = None,
    newsletter_url: str = "",
    is_attached: bool = False,
    include_logo: bool = True,
) -> Dict[str, Any]:
    if mode == "newsletter":
        return _build_newsletter_email(
            recipient_name=recipient_name,
            subject_tpl=subject_tpl,
            body_tpl=body_tpl,
            newsletter_asset=newsletter_asset,
            newsletter_url=newsletter_url,
            is_attached=is_attached,
        )
    return _build_category_announcement_email(
        category_key=category_key,
        recipient_name=recipient_name,
        recipient_university=recipient_university,
        greeting_tpl=greeting_tpl,
        subject_tpl=subject_tpl,
        body_tpl=body_tpl,
        action_label=action_label,
        action_url=action_url,
        include_logo=include_logo,
    )


def _supabase_storage_cfg() -> Tuple[str, str]:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    secret = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    return url, secret


def _ensure_sb_newsletter_bucket() -> bool:
    import requests as http_req
    sb_url, sb_secret = _supabase_storage_cfg()
    if not (sb_url and sb_secret and "•" not in sb_secret):
        return False
    hdrs = {"apikey": sb_secret, "Content-Type": "application/json"}
    if sb_secret.startswith("eyJ"):
        hdrs["Authorization"] = f"Bearer {sb_secret}"
    try:
        r = http_req.post(
            f"{sb_url}/storage/v1/bucket",
            headers=hdrs,
            json={"id": "newsletters", "name": "newsletters", "public": False},
            timeout=5,
        )
        return r.status_code in (200, 201, 409)
    except Exception:
        return False


BUILTIN_OFFER_TEMPLATES_SEED = [
    {
        "slug": "offer-letter-default",
        "name": "Offer Letter (Default)",
        "scope": "offer",
        "category": "offer",
        "subject": "Offer Letter - {{company_name}} {{department}}",
        "body": "\n".join([
            "Dear {{greeting_name}},",
            "",
            "Congratulations! We are pleased to share your official Offer Letter for the {{role_title}} position with {{company_name}} ({{department}}).",
            "",
            "Please find your official offer letter attached to this email as a PDF document.",
            "",
            "If you have any questions, feel free to reply directly to this email.",
            "",
            "Best regards,",
            "{{hr_name}}",
            "{{hr_title}}",
            "{{company_name}}",
        ]),
        "cc": "",
        "cc_campus_crew": False,
        "builtin": True,
    },
    {
        "slug": "completion-letter-sanskruti-hari",
        "name": "Completion Letter (Sanskruti & Hari Sir)",
        "scope": "offer",
        "category": "completion",
        "subject": "Completion Letter - {{company_name}} {{department}}",
        "body": "\n".join([
            "Dear {{greeting_name}},",
            "",
            "Congratulations on successfully completing your six-month term as a {{role_title}} in the {{company_name}} {{department}}!",
            "",
            "Thank you for your dedication, leadership, and meaningful contributions toward driving student engagement, promoting technical initiatives, and growing the developer community at {{institution}}.",
            "",
            "Please find your official Program Completion Letter attached to this email as a PDF document.",
            "",
            "We wish you continued success in all your future endeavors!",
            "",
            "Warm regards,",
        ]),
        "cc": "",
        "cc_campus_crew": False,
        "builtin": True,
    },
]


@app.route("/api/email-templates", methods=["GET", "POST"])
def api_email_templates():
    ctx = _current_user_ctx()
    if request.method == "GET":
        scope = (request.args.get("scope") or "").strip().lower()
        rows = list_email_templates(scope=scope)
        if scope in ("", "offer"):
            seen_slugs = {str(r.get("slug") or "") for r in rows}
            merged = [dict(t) for t in BUILTIN_OFFER_TEMPLATES_SEED if t["slug"] not in seen_slugs] + rows
            return jsonify({"templates": merged})
        return jsonify({"templates": rows})

    data = request.get_json(silent=True) or {}
    name = re.sub(r"\s+", " ", (data.get("name") or "")).strip()
    if not name:
        return jsonify({"error": "Please enter a name for this Email Template."}), 400
    scope = (data.get("scope") or "offer").strip().lower()
    if scope not in ("offer", "announcement", "newsletter"):
        scope = "offer"
    slug_base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "template"
    slug = (data.get("slug") or f"{scope}-{slug_base}").strip()
    saved = upsert_email_template(
        slug=slug,
        name=name,
        scope=scope,
        subject=(data.get("subject") or "").strip(),
        body=data.get("body") or "",
        cc=(data.get("cc") or "").strip(),
        cc_campus_crew=bool(data.get("cc_campus_crew", False)),
        category=(data.get("category") or "").strip(),
        created_by=ctx["username"],
    )
    _audit("email_template_saved", "email_template", slug, details=f"scope={scope}, name={name}")
    return jsonify({"ok": True, "template": saved})


@app.route("/api/email-templates/<slug>", methods=["DELETE"])
def api_delete_email_template(slug: str):
    if not delete_email_template(slug):
        return jsonify({"error": "Saved email template not found."}), 404
    _audit("email_template_deleted", "email_template", slug)
    return jsonify({"deleted": True})


@app.route("/api/announcements/meta", methods=["GET"])
@_require_perm("can_send_announcements")
def api_announcements_meta():
    _invalidate_aux_cache("studio_polls")
    _invalidate_aux_cache("poll_responses")
    assets = list_newsletter_assets(limit=30)
    base_url = request.host_url.rstrip("/")
    enriched = []
    for a in assets:
        row = dict(a)
        row["size_label"] = _format_size_label(row.get("size_bytes", 0))
        row["download_url"] = f"{base_url}/newsletter/{row['slug']}"
        enriched.append(row)
    return jsonify({
        "categories": ANNOUNCEMENT_CATEGORIES,
        "topic_presets": ANNOUNCEMENT_TOPIC_PRESETS,
        "newsletters": enriched,
        "campaigns": list_announcement_campaigns(limit=20),
        "polls": list_polls(limit=30),
        "default_poll_fields": DEFAULT_POLL_FIELDS,
        "max_upload_mb": NEWSLETTER_MAX_BYTES // (1024 * 1024),
        "direct_attach_limit_mb": NEWSLETTER_DIRECT_ATTACH_MAX // (1024 * 1024),
        "chunk_bytes": NEWSLETTER_CHUNK_BYTES,
    })


@app.route("/api/announcements/stored-recipients", methods=["GET"])
@_require_perm("can_send_announcements")
def api_announcements_stored_recipients():
    group = (request.args.get("group") or "all").strip().lower()
    rows: List[Dict[str, str]] = []
    seen: set[str] = set()

    if group in ("all", "ambassadors"):
        for off in list_offers(include_deleted=False):
            c_name = re.sub(r"\s+", " ", (off.get("candidate_name") or "")).strip()
            c_email = (off.get("candidate_email") or "").strip().lower()
            c_univ = re.sub(r"\s+", " ", (off.get("institution") or "")).strip()
            if c_name and _is_valid_email(c_email) and c_email not in seen:
                seen.add(c_email)
                rows.append({"name": c_name, "email": c_email, "university": c_univ, "source": "Campus Ambassador"})

    if group in ("all", "crew"):
        for usr in list_users():
            if (usr.get("status") or "active") != "active":
                continue
            u_name = re.sub(r"\s+", " ", (usr.get("full_name") or usr.get("username") or "")).strip()
            u_email = (usr.get("email") or "").strip().lower()
            u_univ = re.sub(r"\s+", " ", (usr.get("campus_scope") or "")).strip()
            if u_name and _is_valid_email(u_email) and u_email not in seen:
                seen.add(u_email)
                rows.append({"name": u_name, "email": u_email, "university": u_univ, "source": "Campus Crew"})

    return jsonify({"rows": rows, "total": len(rows), "group": group})


@app.route("/api/announcements/parse-recipients", methods=["POST"])
@_require_perm("can_send_announcements")
def api_parse_announcement_recipients():
    raw_text = ""
    filename = ""
    raw_bytes = b""
    if request.files and "file" in request.files:
        f = request.files["file"]
        filename = f.filename or "recipients.csv"
        raw_bytes = f.read()
        if len(raw_bytes) > 10 * 1024 * 1024:
            return jsonify({"error": "Recipient list file must be under 10 MB."}), 400
    else:
        payload = request.get_json(silent=True) or {}
        raw_text = payload.get("text") or ""

    parsed = _parse_name_email_rows(raw_text=raw_text, filename=filename, raw_bytes=raw_bytes)
    return jsonify(parsed)


@app.route("/api/announcements/newsletter/upload-init", methods=["POST"])
@_require_perm("can_send_announcements")
def api_newsletter_upload_init():
    data = request.get_json(silent=True) or {}
    raw_name = Path(data.get("filename") or "newsletter.pdf").name
    ext = Path(raw_name).suffix.lower()
    if ext not in NEWSLETTER_ALLOWED_EXTS:
        return jsonify({"error": f"Unsupported file format '{ext}'. Allowed: {', '.join(sorted(NEWSLETTER_ALLOWED_EXTS))}"}), 400
    size_bytes = int(data.get("size_bytes") or 0)
    if size_bytes <= 0 or size_bytes > NEWSLETTER_MAX_BYTES:
        return jsonify({"error": f"File size must be between 1 byte and {NEWSLETTER_MAX_BYTES // (1024 * 1024)} MB."}), 400

    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", Path(raw_name).stem).strip("_") or "Newsletter"
    slug = f"nl-{int(time.time())}-{secrets.token_hex(3)}"
    stored_name = f"{slug}_{safe_stem}{ext}"
    content_type = (data.get("content_type") or "").strip() or (mimetypes.guess_type(raw_name)[0] or "application/octet-stream")

    # Prefer Supabase Storage Signed Upload URL when configured (bypasses Vercel 4.5 MB limit for 20+ MB files)
    if not bool(data.get("force_chunked")) and _ensure_sb_newsletter_bucket():
        import requests as http_req
        sb_url, sb_secret = _supabase_storage_cfg()
        hdrs = {"apikey": sb_secret, "Content-Type": "application/json"}
        if sb_secret.startswith("eyJ"):
            hdrs["Authorization"] = f"Bearer {sb_secret}"
        try:
            r = http_req.post(
                f"{sb_url}/storage/v1/object/upload/sign/newsletters/{stored_name}",
                headers=hdrs,
                timeout=6,
            )
            if r.ok:
                sign_data = r.json() or {}
                rel_url = sign_data.get("url") or ""
                full_upload_url = rel_url if rel_url.startswith("http") else f"{sb_url}/storage/v1{rel_url}"
                return jsonify({
                    "mode": "supabase_signed",
                    "upload_url": full_upload_url,
                    "storage_path": stored_name,
                    "slug": slug,
                    "content_type": content_type,
                    "chunk_bytes": NEWSLETTER_CHUNK_BYTES,
                })
        except Exception:
            pass

    if os.getenv("VERCEL") and size_bytes > 4 * 1024 * 1024:
        # On Vercel ephemeral /tmp won't persist across serverless invocations cleanly,
        # so still allow chunked temp testing unless Supabase Storage is ready.
        pass

    upload_id = secrets.token_hex(12)
    (_chunks_root() / upload_id).mkdir(parents=True, exist_ok=True)
    return jsonify({
        "mode": "chunked",
        "upload_id": upload_id,
        "slug": slug,
        "storage_path": stored_name,
        "content_type": content_type,
        "chunk_bytes": NEWSLETTER_CHUNK_BYTES,
    })


@app.route("/api/announcements/newsletter/upload-chunk", methods=["POST"])
@_require_perm("can_send_announcements")
def api_newsletter_upload_chunk():
    upload_id = re.sub(r"[^a-f0-9]", "", request.form.get("upload_id") or "")
    chunk_index = request.form.get("chunk_index", "")
    if not upload_id or not str(chunk_index).isdigit() or "chunk" not in request.files:
        return jsonify({"error": "Invalid chunk upload payload."}), 400
    chunk_dir = _chunks_root() / upload_id
    if not chunk_dir.exists():
        return jsonify({"error": "Upload session expired or missing."}), 404
    part_path = chunk_dir / f"part_{int(chunk_index):06d}"
    request.files["chunk"].save(part_path)
    return jsonify({"ok": True, "chunk_index": int(chunk_index)})


@app.route("/api/announcements/newsletter/upload-complete", methods=["POST"])
@_require_perm("can_send_announcements")
def api_newsletter_upload_complete():
    ctx = _current_user_ctx()
    data = request.get_json(silent=True) or {}
    mode = (data.get("mode") or "chunked").strip()
    slug = re.sub(r"[^a-zA-Z0-9_-]", "", data.get("slug") or "")
    original_name = Path(data.get("filename") or "newsletter.pdf").name
    content_type = (data.get("content_type") or "application/pdf").strip()
    storage_path = Path(data.get("storage_path") or f"{slug}_{original_name}").name
    size_bytes = int(data.get("size_bytes") or 0)

    if not slug:
        return jsonify({"error": "Missing newsletter slug."}), 400

    if mode == "chunked":
        upload_id = re.sub(r"[^a-f0-9]", "", data.get("upload_id") or "")
        total_chunks = int(data.get("total_chunks") or 0)
        chunk_dir = _chunks_root() / upload_id
        if not upload_id or not chunk_dir.exists() or total_chunks <= 0:
            return jsonify({"error": "Chunk session missing."}), 400
        dest_file = _uploads_root() / storage_path
        written = 0
        with open(dest_file, "wb") as out_f:
            for idx in range(total_chunks):
                part_file = chunk_dir / f"part_{idx:06d}"
                if not part_file.exists():
                    return jsonify({"error": f"Missing upload chunk {idx}."}), 400
                chunk_bytes = part_file.read_bytes()
                written += len(chunk_bytes)
                out_f.write(chunk_bytes)
        shutil.rmtree(chunk_dir, ignore_errors=True)
        size_bytes = written
        storage_kind = "local"
    else:
        storage_kind = "supabase_storage"

    asset = upsert_newsletter_asset(
        slug=slug,
        original_name=original_name,
        content_type=content_type,
        size_bytes=size_bytes,
        storage_kind=storage_kind,
        storage_path=storage_path,
        uploaded_by=ctx["username"],
    )
    asset = dict(asset)
    asset["size_label"] = _format_size_label(size_bytes)
    asset["download_url"] = f"{request.host_url.rstrip('/')}/newsletter/{slug}"
    _audit("newsletter_uploaded", "newsletter", slug, details=f"{original_name} ({asset['size_label']}, {storage_kind})")
    return jsonify({"ok": True, "asset": asset})


@app.route("/api/announcements/newsletter/<slug>", methods=["DELETE"])
@_require_perm("can_send_announcements")
def api_delete_newsletter(slug: str):
    asset = get_newsletter_asset(slug)
    if not asset:
        return jsonify({"error": "Newsletter file not found."}), 404
    if asset.get("storage_kind") == "local":
        p = _uploads_root() / Path(asset.get("storage_path") or "").name
        if p.exists():
            p.unlink(missing_ok=True)
    elif asset.get("storage_kind") == "supabase_storage":
        import requests as http_req
        sb_url, sb_secret = _supabase_storage_cfg()
        if sb_url and sb_secret:
            hdrs = {"apikey": sb_secret}
            if sb_secret.startswith("eyJ"):
                hdrs["Authorization"] = f"Bearer {sb_secret}"
            try:
                http_req.delete(f"{sb_url}/storage/v1/object/newsletters/{asset['storage_path']}", headers=hdrs, timeout=5)
            except Exception:
                pass
    delete_newsletter_asset(slug)
    _audit("newsletter_deleted", "newsletter", slug)
    return jsonify({"deleted": True})


@app.route("/newsletter/<slug>", methods=["GET"])
def download_newsletter_asset(slug: str):
    asset = get_newsletter_asset(slug)
    if not asset:
        return "Newsletter file not found.", 404
    increment_newsletter_download(slug)

    if asset.get("storage_kind") == "supabase_storage":
        import requests as http_req
        sb_url, sb_secret = _supabase_storage_cfg()
        hdrs = {"apikey": sb_secret, "Content-Type": "application/json"}
        if sb_secret.startswith("eyJ"):
            hdrs["Authorization"] = f"Bearer {sb_secret}"
        try:
            r = http_req.post(
                f"{sb_url}/storage/v1/object/sign/newsletters/{asset['storage_path']}",
                headers=hdrs,
                json={"expiresIn": 600},
                timeout=6,
            )
            if r.ok:
                signed_rel = (r.json() or {}).get("signedURL") or ""
                if signed_rel:
                    signed_abs = signed_rel if signed_rel.startswith("http") else f"{sb_url}/storage/v1{signed_rel}"
                    return redirect(signed_abs)
        except Exception:
            pass
        return "Unable to retrieve hosted newsletter file.", 502

    local_path = _uploads_root() / Path(asset.get("storage_path") or "").name
    if not local_path.exists():
        return "Newsletter file missing on server storage.", 404
    return send_file(
        local_path,
        mimetype=asset.get("content_type") or "application/octet-stream",
        as_attachment=True,
        download_name=asset.get("original_name") or local_path.name,
    )


@app.route("/api/announcements/preview", methods=["POST"])
@_require_perm("can_send_announcements")
def api_preview_announcement_email():
    data = request.get_json(silent=True) or {}
    mode = (data.get("mode") or "announcement").strip()
    category_key = (data.get("category") or "general").strip()
    recipient_name = (data.get("sample_name") or "Aarav Sharma").strip()
    subject_tpl = (data.get("subject") or "").strip()
    body_tpl = (data.get("body") or "").strip()
    newsletter_slug = (data.get("newsletter_slug") or "").strip()
    asset = get_newsletter_asset(newsletter_slug) if (mode == "newsletter" and newsletter_slug) else None
    newsletter_url = f"{_effective_base_url()}/newsletter/{asset['slug']}" if asset else ""
    attach_preview = bool(asset and int(asset.get("size_bytes") or 0) <= NEWSLETTER_DIRECT_ATTACH_MAX and data.get("attach_file", True))

    bundle = _build_campaign_email_bundle(
        mode=mode,
        category_key=category_key,
        recipient_name=recipient_name,
        recipient_university=(data.get("sample_university") or "ITM SLS Baroda University").strip(),
        greeting_tpl=(data.get("greeting_tpl") or "").strip(),
        subject_tpl=subject_tpl,
        body_tpl=body_tpl,
        action_label=(data.get("action_label") or "").strip(),
        action_url=(data.get("action_url") or "").strip(),
        newsletter_asset=asset,
        newsletter_url=newsletter_url,
        is_attached=attach_preview,
        include_logo=bool(data.get("include_logo", True)),
    )
    return jsonify({
        "subject": bundle["subject"],
        "plain_body": bundle["plain_body"],
        "html_body": bundle["preview_html"],
        "has_qr": bool(bundle["qr_png"]),
        "link_url": bundle["link_url"],
    })


@app.route("/api/announcements/send-batch", methods=["POST"])
@_require_perm("can_send_announcements")
def api_send_announcement_batch():
    ctx = _current_user_ctx()
    data = request.get_json(silent=True) or {}
    mode = "newsletter" if (data.get("mode") or "").strip() == "newsletter" else "announcement"
    category_key = (data.get("category") or "general").strip()
    if mode == "announcement" and category_key not in ANNOUNCEMENT_CATEGORY_MAP:
        return jsonify({"error": "Invalid announcement category (select 1 of the 5 categories)."}), 400

    subject_tpl = (data.get("subject") or "").strip()
    body_tpl = (data.get("body") or "").strip()
    if not subject_tpl or not body_tpl:
        return jsonify({"error": "Subject and Email Message are required."}), 400

    newsletter_slug = (data.get("newsletter_slug") or "").strip()
    attach_requested = data.get("attach_file", None)
    asset: Optional[Dict[str, Any]] = None
    attach_bytes: Optional[bytes] = None
    if mode == "newsletter":
        asset = get_newsletter_asset(newsletter_slug)
        if not asset:
            return jsonify({"error": "Please upload and select a Newsletter file first."}), 400
        size_val = int(asset.get("size_bytes") or 0)
        # Auto-attach PDF/file when <= 18 MB unless user explicitly turned off attachment
        should_attach = (size_val <= NEWSLETTER_DIRECT_ATTACH_MAX) if attach_requested is None else bool(attach_requested)
        if should_attach:
            if size_val > NEWSLETTER_DIRECT_ATTACH_MAX:
                return jsonify({"error": f"Direct attachment exceeds {NEWSLETTER_DIRECT_ATTACH_MAX // (1024 * 1024)} MB SMTP safe limit; 20+ MB files must use Hosted Download Link."}), 400
            if asset.get("storage_kind") == "local":
                p = _uploads_root() / Path(asset.get("storage_path") or "").name
                if p.exists():
                    attach_bytes = p.read_bytes()
            elif asset.get("storage_kind") == "supabase_storage":
                import requests as http_req
                sb_url, sb_secret = _supabase_storage_cfg()
                if sb_url and sb_secret:
                    hdrs = {"apikey": sb_secret}
                    if sb_secret.startswith("eyJ"):
                        hdrs["Authorization"] = f"Bearer {sb_secret}"
                    try:
                        dl_r = http_req.get(f"{sb_url}/storage/v1/object/newsletters/{asset['storage_path']}", headers=hdrs, timeout=20)
                        if dl_r.ok:
                            attach_bytes = dl_r.content
                    except Exception:
                        pass

    recipients_in = data.get("recipients") or []
    if not isinstance(recipients_in, list) or not recipients_in:
        return jsonify({"error": "Add at least one recipient with Name and Email ID."}), 400

    cleaned: List[Dict[str, str]] = []
    seen: set[str] = set()
    for idx, row in enumerate(recipients_in, start=1):
        if not isinstance(row, dict):
            return jsonify({"error": f"Row {idx}: invalid recipient payload."}), 400
        r_name = re.sub(r"\s+", " ", (row.get("name") or "")).strip()
        r_email = (row.get("email") or "").strip().lower()
        r_univ = re.sub(r"\s+", " ", (row.get("university") or "")).strip()
        if not r_name:
            return jsonify({"error": f"Row {idx}: Name is required."}), 400
        if not _is_valid_email(r_email):
            return jsonify({"error": f"Row {idx}: Invalid Email ID '{r_email}'."}), 400
        if r_email in seen:
            continue
        seen.add(r_email)
        cleaned.append({"name": r_name, "email": r_email, "university": r_univ})

    cc_list, cc_err = _merge_cc_emails(data.get("cc") or "", bool(data.get("cc_campus_crew", False)))
    if cc_err:
        return jsonify({"error": cc_err}), 400

    smtp_cfg, err = _resolve_smtp_settings(data.get("smtp") or {})
    if err:
        return jsonify({"error": err}), 400

    batch_id = re.sub(r"[^a-zA-Z0-9_-]", "", data.get("batch_id") or "") or f"{'nl' if mode == 'newsletter' else 'ann'}-{int(time.time())}"
    base_url = _effective_base_url()
    newsletter_url = f"{base_url}/newsletter/{asset['slug']}" if asset else ""
    _, _, _, envelope_from = _aligned_sender_identity(smtp_cfg)

    try:
        client = _open_smtp_client(smtp_cfg)
    except Exception as exc:
        return jsonify({"error": f"SMTP connection failed: {_format_smtp_error(exc)}"}), 400

    results: List[Dict[str, Any]] = []
    sent_count = 0
    failed_count = 0
    try:
        for pos, rec in enumerate(cleaned):
            bundle = _build_campaign_email_bundle(
                mode=mode,
                category_key=category_key,
                recipient_name=rec["name"],
                recipient_university=rec.get("university", ""),
                greeting_tpl=(data.get("greeting_tpl") or "").strip(),
                subject_tpl=subject_tpl,
                body_tpl=body_tpl,
                action_label=(data.get("action_label") or "").strip(),
                action_url=(data.get("action_url") or "").strip(),
                newsletter_asset=asset,
                newsletter_url=newsletter_url,
                is_attached=bool(attach_bytes),
                include_logo=bool(data.get("include_logo", True)),
            )
            subj = bundle["subject"]
            plain_body = bundle["plain_body"]
            email_html = bundle["email_html"]
            qr_png = bundle["qr_png"]
            logo_png = bundle.get("logo_png")

            if email_html:
                alt = MIMEMultipart("alternative")
                alt.attach(MIMEText(plain_body, "plain", "utf-8"))
                alt.attach(MIMEText(email_html, "html", "utf-8"))
                if qr_png or logo_png:
                    rel = MIMEMultipart("related")
                    rel.attach(alt)
                    if qr_png:
                        qr_img = MIMEImage(qr_png, _subtype="png")
                        qr_img.add_header("Content-ID", "<link_qr@hackerrank.studio>")
                        qr_img.add_header("Content-Disposition", "inline", filename="link-qr.png")
                        rel.attach(qr_img)
                    if logo_png:
                        logo_img = MIMEImage(logo_png, _subtype="png")
                        logo_img.add_header("Content-ID", "<hr_icon@hackerrank.studio>")
                        logo_img.add_header("Content-Disposition", "inline", filename="hackerrank-icon.png")
                        rel.attach(logo_img)
                    core_part: Any = rel
                else:
                    core_part = alt
            else:
                core_part = MIMEText(plain_body, "plain", "utf-8")

            if attach_bytes and asset:
                msg = MIMEMultipart("mixed")
                msg.attach(core_part)
                maintype, subtype = (asset.get("content_type") or "application/octet-stream").split("/", 1) if "/" in (asset.get("content_type") or "") else ("application", "octet-stream")
                part = MIMEApplication(attach_bytes, _subtype=subtype)
                part.add_header("Content-Disposition", "attachment", filename=asset.get("original_name") or "newsletter.pdf")
                msg.attach(part)
            else:
                msg = core_part

            _apply_inbox_safe_headers(
                msg,
                smtp_cfg,
                rec["email"],
                recipient_name=rec["name"],
                subject=subj,
                cc_list=cc_list,
            )

            recipients_envelope = [rec["email"]] + cc_list
            try:
                try:
                    refused = client.sendmail(envelope_from, recipients_envelope, msg.as_string())
                except smtplib.SMTPServerDisconnected:
                    client = _open_smtp_client(smtp_cfg)
                    refused = client.sendmail(envelope_from, recipients_envelope, msg.as_string())
                if refused and rec["email"] in refused:
                    raise RuntimeError(f"Mailbox rejected: {refused[rec['email']]}")
                log_dispatch(
                    offer_id=None,
                    batch_id=batch_id,
                    recipient_email=rec["email"],
                    cc_emails=", ".join(cc_list),
                    subject=subj,
                    attachment_name=(asset.get("original_name") if asset else f"cat:{category_key}"),
                    delivery_status="sent",
                )
                sent_count += 1
                results.append({"name": rec["name"], "email": rec["email"], "ok": True})
            except Exception as exc:
                err_txt = _format_smtp_error(exc)
                log_dispatch(
                    offer_id=None,
                    batch_id=batch_id,
                    recipient_email=rec["email"],
                    cc_emails=", ".join(cc_list),
                    subject=subj,
                    attachment_name=(asset.get("original_name") if asset else f"cat:{category_key}"),
                    delivery_status="failed",
                    error_message=err_txt,
                )
                failed_count += 1
                results.append({"name": rec["name"], "email": rec["email"], "ok": False, "error": err_txt})

            if pos < len(cleaned) - 1:
                time.sleep(0.65)
    finally:
        try:
            client.quit()
        except Exception:
            pass

    log_announcement_campaign(
        batch_id=batch_id,
        mode=mode,
        category=("newsletter" if mode == "newsletter" else category_key),
        subject=subject_tpl,
        newsletter_slug=newsletter_slug,
        total_count=len(cleaned),
        sent_count=sent_count,
        failed_count=failed_count,
        sent_by=ctx["username"],
    )
    _audit(f"{mode}_batch_sent", mode, batch_id, details=f"sent={sent_count}, failed={failed_count}")
    return jsonify({
        "ok": True,
        "batch_id": batch_id,
        "sent_count": sent_count,
        "failed_count": failed_count,
        "results": results,
    })


def _normalize_poll_fields(raw_fields: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_fields, list) or not raw_fields:
        return [dict(f) for f in DEFAULT_POLL_FIELDS]
    out: List[Dict[str, Any]] = []
    seen_keys: set[str] = set()
    for idx, f in enumerate(raw_fields, start=1):
        if not isinstance(f, dict):
            continue
        label = re.sub(r"\s+", " ", (f.get("label") or "")).strip()
        if not label:
            continue
        raw_key = re.sub(r"[^a-z0-9_]+", "_", (f.get("key") or label).lower()).strip("_") or f"field_{idx}"
        key = raw_key
        suffix = 2
        while key in seen_keys:
            key = f"{raw_key}_{suffix}"
            suffix += 1
        seen_keys.add(key)
        ftype = (f.get("type") or "string").strip().lower()
        if ftype not in POLL_FIELD_TYPES:
            ftype = "string"
        out.append({
            "key": key,
            "label": label,
            "type": ftype,
            "required": bool(f.get("required", True)),
            "options": (f.get("options") or "").strip(),
        })
    return out or [dict(f) for f in DEFAULT_POLL_FIELDS]


def _validate_typed_answers(fields_schema: List[Dict[str, Any]], raw_answers: Dict[str, Any]) -> Tuple[Dict[str, str], str]:
    """Validate and clean dynamic form answers strictly against configured field types."""
    cleaned: Dict[str, str] = {}
    for field in fields_schema:
        key = field["key"]
        label = field["label"]
        ftype = field.get("type", "string")
        req = bool(field.get("required", True))
        val = str(raw_answers.get(key) if raw_answers.get(key) is not None else "").strip()
        if not val:
            if req:
                return {}, f"{label} is required."
            cleaned[key] = ""
            continue
        if ftype == "email":
            if not _is_valid_email(val):
                return {}, f"{label} must be a valid Email ID."
            val = val.lower()
        elif ftype == "phone":
            digits = re.sub(r"[^0-9]", "", val)
            if len(digits) < 7 or len(digits) > 15:
                return {}, f"{label} must be a valid phone number (7–15 digits)."
        elif ftype == "number":
            if not re.match(r"^-?\d+(\.\d+)?$", val):
                return {}, f"{label} must be a valid number."
        elif ftype == "url":
            if not re.match(r"^https?://[^\s]+$", val, re.IGNORECASE):
                return {}, f"{label} must start with http:// or https://."
        elif ftype == "select":
            opts = [o.strip() for o in (field.get("options") or "").split(",") if o.strip()]
            if opts and val not in opts:
                return {}, f"{label} must match one of the available options."
        cleaned[key] = val
    return cleaned, ""


def _build_poll_batch_csv(fields_schema: List[Dict[str, Any]], rows: List[Dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    headers = ["#", "Choice"] + [f["label"] for f in fields_schema] + ["Submitted At"]
    writer.writerow(headers)
    for idx, row in enumerate(rows, start=1):
        ans = row.get("answers_json") or {}
        writer.writerow(
            [idx, row.get("choice", "")] + [ans.get(f["key"], "") for f in fields_schema] + [row.get("created_at", "")]
        )
    return buf.getvalue().encode("utf-8-sig")


def _dispatch_poll_digest_batch(poll: Dict[str, Any], batch_rows: List[Dict[str, Any]], batch_no: int) -> Tuple[bool, str]:
    """Email one batch of responses (e.g. 20 rows) + CSV to Admin notify_email and all notify_cc addresses."""
    cfg, err = _resolve_smtp_settings({})
    if err:
        return False, err
    to_email = (poll.get("notify_email") or cfg.get("from_email") or cfg.get("username") or "").strip().lower()
    if not _is_valid_email(to_email):
        return False, "No valid notification To Email ID configured on this Poll/Form."
    cc_list, cc_err = _parse_cc_emails(poll.get("notify_cc") or "")
    if cc_err:
        return False, cc_err

    fields_schema = _normalize_poll_fields(poll.get("fields_json"))
    lines = [
        f"Hi,",
        "",
        f"Here is Batch #{batch_no} ({len(batch_rows)} new responses) collected from '{poll.get('title', 'Announcement Form')}'.",
        "",
    ]
    for idx, row in enumerate(batch_rows, start=1):
        ans = row.get("answers_json") or {}
        parts = [f"{f['label']}: {ans.get(f['key'], '-') or '-'}" for f in fields_schema]
        lines.append(f"{idx}. [{row.get('choice', 'Submitted')}] " + " | ".join(parts) + f" ({row.get('created_at', '')})")
    lines.extend([
        "",
        f"A ready-to-open CSV sheet ({poll['token']}_batch_{batch_no}.csv) is also attached.",
        "",
        "Warmly,",
        "HackerRank OfferLetter Studio",
    ])
    plain_body = "\n".join(lines)
    subj = f"Poll Responses Batch #{batch_no} ({len(batch_rows)} New) - {poll.get('title', 'Campus Survey')}"

    msg = MIMEMultipart("mixed")
    msg.attach(MIMEText(plain_body, "plain", "utf-8"))
    csv_bytes = _build_poll_batch_csv(fields_schema, batch_rows)
    csv_part = MIMEApplication(csv_bytes, _subtype="csv")
    csv_part.add_header("Content-Disposition", "attachment", filename=f"{poll['token']}_batch_{batch_no}.csv")
    msg.attach(csv_part)

    _, envelope_from = _apply_inbox_safe_headers(msg, cfg, to_email, subject=subj, cc_list=cc_list)
    recipients_env = [to_email] + [e for e in cc_list if e.lower() != to_email]
    try:
        with _open_smtp_client(cfg) as client:
            client.sendmail(envelope_from, recipients_env, msg.as_string())
        return True, ""
    except Exception as exc:
        return False, _format_smtp_error(exc)


def _maybe_dispatch_poll_batch_digest(poll_token: str, force_send_partial: bool = False) -> Tuple[int, str]:
    """Dispatch pending responses automatically in batches of poll['batch_size'] (default 20)."""
    poll = get_poll_by_token(poll_token)
    if not poll:
        return 0, "Poll not found."
    batch_size = max(1, int(poll.get("batch_size") or 20))
    all_rows = list_poll_responses(poll_token, limit=1000)
    if poll.get("mode") == "poll":
        eligible_pending = [r for r in all_rows if int(r.get("digest_batch_no") or 0) == 0 and (r.get("choice") or "") == "Yes"]
    else:
        eligible_pending = [r for r in all_rows if int(r.get("digest_batch_no") or 0) == 0]

    batches_sent = 0
    last_err = ""
    current_batch_no = int(poll.get("last_batch_no") or 0)
    while len(eligible_pending) >= batch_size or (force_send_partial and eligible_pending):
        take = eligible_pending[:batch_size]
        next_batch_no = current_batch_no + 1
        ok, err_msg = _dispatch_poll_digest_batch(poll, take, next_batch_no)
        if not ok:
            last_err = err_msg
            update_poll_meta(poll_token, last_digest_error=err_msg)
            _audit("poll_digest_failed", "poll", poll_token, details=err_msg)
            break
        mark_poll_responses_batch([str(r["id"]) for r in take], next_batch_no)
        current_batch_no = next_batch_no
        update_poll_meta(poll_token, last_batch_no=current_batch_no, last_digest_error="")
        _audit("poll_digest_sent", "poll", poll_token, details=f"batch={current_batch_no}, count={len(take)}")
        batches_sent += 1
        eligible_pending = eligible_pending[len(take):]
    return batches_sent, last_err


@app.route("/api/polls", methods=["GET", "POST"])
@_require_perm("can_send_announcements")
def api_polls():
    ctx = _current_user_ctx()
    base_url = _effective_base_url()
    if request.method == "GET":
        _invalidate_aux_cache("studio_polls")
        _invalidate_aux_cache("poll_responses")
        all_resps = list_poll_responses("", limit=2000)
        resp_by_tok: Dict[str, List[Dict[str, Any]]] = {}
        for r in all_resps:
            tok = (r.get("poll_token") or "").strip()
            if tok:
                resp_by_tok.setdefault(tok, []).append(r)
        items = []
        for p in list_polls(limit=100):
            resps = resp_by_tok.get(p["token"], [])
            yes_rows = [r for r in resps if (r.get("choice") or "") == "Yes"] if p.get("mode") == "poll" else resps
            pending_count = sum(1 for r in yes_rows if int(r.get("digest_batch_no") or 0) == 0)
            row = dict(p)
            row["total_responses"] = len(resps)
            row["eligible_count"] = len(yes_rows)
            row["pending_count"] = pending_count
            route_prefix = "form" if p.get("mode") == "form" else "poll"
            row["public_url"] = f"{base_url}/{route_prefix}/{p['token']}"
            items.append(row)
        items.sort(key=lambda x: (1 if x.get("total_responses", 0) > 0 else 0, x.get("total_responses", 0)), reverse=True)
        return jsonify({"polls": items, "default_fields": DEFAULT_POLL_FIELDS})

    data = request.get_json(silent=True) or {}
    title = re.sub(r"\s+", " ", (data.get("title") or "")).strip()
    if not title:
        return jsonify({"error": "Poll / Form Title is required."}), 400
    mode = "form" if (data.get("mode") or "poll").strip() == "form" else "poll"
    notify_email = (data.get("notify_email") or "").strip().lower()
    if notify_email and not _is_valid_email(notify_email):
        return jsonify({"error": "Notification Email ID is invalid."}), 400
    _, cc_err = _parse_cc_emails(data.get("notify_cc") or "")
    if cc_err:
        return jsonify({"error": cc_err}), 400

    fields_schema = _normalize_poll_fields(data.get("fields"))
    saved = upsert_poll_record(
        token=(data.get("token") or "").strip(),
        mode=mode,
        title=title,
        description=(data.get("description") or "").strip(),
        yes_label=(data.get("yes_label") or "Yes, Count Me In").strip(),
        no_label=(data.get("no_label") or "No, Not Right Now").strip(),
        fields_json=fields_schema,
        notify_email=notify_email,
        notify_cc=(data.get("notify_cc") or "").strip(),
        batch_size=int(data.get("batch_size") or 20),
        created_by=ctx["username"],
    )
    route_prefix = "form" if saved.get("mode") == "form" else "poll"
    saved_out = dict(saved)
    saved_out["public_url"] = f"{base_url}/{route_prefix}/{saved['token']}"
    _audit("poll_saved", "poll", saved["token"], details=f"mode={mode}, fields={len(fields_schema)}")
    return jsonify({"ok": True, "poll": saved_out})


@app.route("/api/polls/<token>", methods=["DELETE"])
@_require_perm("can_send_announcements")
def api_delete_poll(token: str):
    if not delete_poll(token):
        return jsonify({"error": "Poll / Form not found."}), 404
    _audit("poll_deleted", "poll", token)
    return jsonify({"deleted": True})


@app.route("/api/polls/all-responses", methods=["GET"])
@_require_perm("can_send_announcements")
def api_all_poll_responses():
    _invalidate_aux_cache("studio_polls")
    _invalidate_aux_cache("poll_responses")
    base_url = _effective_base_url()
    polls = list_polls(limit=100)
    all_resps = list_poll_responses("", limit=2000)
    resp_by_tok: Dict[str, List[Dict[str, Any]]] = {}
    for r in all_resps:
        tok = (r.get("poll_token") or "").strip()
        if tok:
            resp_by_tok.setdefault(tok, []).append(r)

    groups = []
    for p in polls:
        tok = p["token"]
        rows = resp_by_tok.get(tok, [])
        eligible = [r for r in rows if (r.get("choice") or "") == "Yes"] if p.get("mode") == "poll" else rows
        pending = sum(1 for r in eligible if int(r.get("digest_batch_no") or 0) == 0)
        route_prefix = "form" if p.get("mode") == "form" else "poll"
        p_out = dict(p)
        p_out["public_url"] = f"{base_url}/{route_prefix}/{tok}"
        fields_schema = _normalize_poll_fields(p.get("fields_json"))
        groups.append({
            "poll": p_out,
            "fields": fields_schema,
            "responses": list(reversed(rows)),
            "total": len(rows),
            "eligible_total": len(eligible),
            "pending_for_batch": pending,
        })

    groups.sort(key=lambda g: (1 if g["total"] > 0 else 0, g["total"]), reverse=True)
    return jsonify({
        "groups": groups,
        "total_forms": len(groups),
        "total_responses": sum(g["total"] for g in groups),
    })


@app.route("/api/polls/<token>/responses", methods=["GET"])
@_require_perm("can_send_announcements")
def api_poll_responses_list(token: str):
    _invalidate_aux_cache("studio_polls")
    _invalidate_aux_cache("poll_responses")
    poll = get_poll_by_token(token)
    if not poll:
        return jsonify({"error": "Poll / Form not found."}), 404
    rows = list_poll_responses(token, limit=1000)
    eligible = [r for r in rows if (r.get("choice") or "") == "Yes"] if poll.get("mode") == "poll" else rows
    pending = sum(1 for r in eligible if int(r.get("digest_batch_no") or 0) == 0)
    return jsonify({
        "poll": poll,
        "responses": list(reversed(rows)),
        "total": len(rows),
        "eligible_total": len(eligible),
        "pending_for_batch": pending,
    })


@app.route("/api/polls/<token>/export.csv", methods=["GET"])
@_require_perm("can_send_announcements")
def api_export_poll_csv(token: str):
    poll = get_poll_by_token(token)
    if not poll:
        return "Poll / Form not found.", 404
    rows = list_poll_responses(token, limit=1000)
    fields_schema = _normalize_poll_fields(poll.get("fields_json"))
    csv_bytes = _build_poll_batch_csv(fields_schema, rows)
    return send_file(
        io.BytesIO(csv_bytes),
        mimetype="text/csv; charset=utf-8",
        as_attachment=True,
        download_name=f"{token}_responses.csv",
    )


@app.route("/api/polls/<token>/send-pending", methods=["POST"])
@_require_perm("can_send_announcements")
def api_send_poll_pending(token: str):
    batches, err_msg = _maybe_dispatch_poll_batch_digest(token, force_send_partial=True)
    if err_msg:
        return jsonify({"error": err_msg, "batches_sent": batches}), 400
    if batches == 0:
        return jsonify({"ok": True, "batches_sent": 0, "message": "No pending un-emailed responses right now."})
    return jsonify({"ok": True, "batches_sent": batches, "message": f"Sent {batches} response digest batch(es) to Admin + CC."})


@app.route("/poll/<token>", methods=["GET"])
@app.route("/form/<token>", methods=["GET"])
def public_poll_or_form_page(token: str):
    poll = get_poll_by_token(token)
    if not poll or not poll.get("is_active", True):
        return render_template("poll_form.html", poll=None, asset_v=_asset_version()), 404
    fields_schema = _normalize_poll_fields(poll.get("fields_json"))
    return render_template("poll_form.html", poll=poll, fields_schema=fields_schema, asset_v=_asset_version())


@app.route("/api/public/poll/<token>/submit", methods=["POST"])
def api_public_poll_submit(token: str):
    poll = get_poll_by_token(token)
    if not poll or not poll.get("is_active", True):
        return jsonify({"error": "This poll or form is closed or does not exist."}), 404

    data = request.get_json(silent=True) or {}
    mode = poll.get("mode", "poll")
    choice = (data.get("choice") or ("Submitted" if mode == "form" else "")).strip()
    if mode == "poll" and choice not in ("Yes", "No"):
        return jsonify({"error": "Please select Yes or No."}), 400

    fields_schema = _normalize_poll_fields(poll.get("fields_json"))
    raw_answers = data.get("answers") or {}
    if mode == "poll" and choice == "No":
        no_email = (raw_answers.get("email") or "").strip().lower()
        if no_email and has_poll_response_email(token, no_email):
            return jsonify({"error": "You have already submitted a response for this poll."}), 409
        cleaned_answers = {"note": (raw_answers.get("note") or "").strip()}
        resp_email = no_email
    else:
        cleaned_answers, val_err = _validate_typed_answers(fields_schema, raw_answers)
        if val_err:
            return jsonify({"error": val_err}), 400
        resp_email = ""
        for f in fields_schema:
            if f.get("type") == "email" and cleaned_answers.get(f["key"]):
                resp_email = cleaned_answers[f["key"]]
                break
        if resp_email and has_poll_response_email(token, resp_email):
            return jsonify({"error": "A response with this Email ID has already been recorded."}), 409

    rec = create_poll_response(
        poll_token=token,
        choice=choice,
        respondent_email=resp_email,
        answers_json=cleaned_answers,
        submitted_ip=_client_ip(),
    )
    batches_sent, digest_err = _maybe_dispatch_poll_batch_digest(token, force_send_partial=False)
    return jsonify({
        "ok": True,
        "response_id": rec["id"],
        "choice": choice,
        "digest_batches_triggered": batches_sent,
        "digest_note": "Batch email triggered" if batches_sent else (digest_err and "Saved (digest queued)"),
    })


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5050"))
    is_cloud = bool(os.getenv("RENDER") or os.getenv("RAILWAY_ENVIRONMENT"))
    host = os.getenv("HOST", "0.0.0.0" if is_cloud else "127.0.0.1")
    debug = os.getenv("FLASK_DEBUG", "0" if is_cloud else "1") == "1"
    app.run(host=host, port=port, debug=debug)
