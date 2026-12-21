"""Security, RBAC permission presets, RFC-6238 TOTP 2FA, 180-day device trust, and document guards."""

from __future__ import annotations

import base64
import difflib
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import struct
import time
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote

from lxml import html as lxml_html

REMEMBER_DEVICE_DAYS = 180
REMEMBER_DEVICE_SECONDS = REMEMBER_DEVICE_DAYS * 86400
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_MINUTES = 15

ALL_PERMISSIONS: List[Tuple[str, str]] = [
    ("can_draft_offers", "Create, edit & import offer drafts"),
    ("can_edit_locked_clauses", "Edit locked legal & compensation clauses"),
    ("can_submit_approval", "Submit offers for approval"),
    ("can_approve_offers", "Approve or request changes on offers"),
    ("can_send_single", "Send individual offer emails"),
    ("can_send_bulk", "Bulk dispatch offers from Excel/CSV"),
    ("can_send_announcements", "Send 5-category announcements & 20+ MB newsletters"),
    ("can_manage_templates", "Create, edit & lock reusable templates"),
    ("can_manage_smtp", "Configure SMTP email settings"),
    ("can_view_all_campuses", "View offers across all campuses"),
    ("can_view_offers", "View offer letters & candidate list"),
    ("can_view_payroll", "View compensation & export payroll CSV"),
    ("can_manage_links", "Extend expiry, revoke/reactivate & resend links"),
    ("can_view_audit", "View system audit logs & version diff"),
    ("can_view_analytics", "View funnel analytics & portal telemetry"),
    ("can_soft_delete", "Move offers to Recycle Bin & restore"),
    ("can_manage_users", "Manage users, activate accounts & reset passwords"),
    ("can_manage_admins", "Create, edit or demote Admin accounts"),
    ("can_manage_roles", "Create & customize permission roles"),
    ("can_access_vault", "Unlock Database Vault, import/export & purge"),
    ("can_rotate_master_key", "Rotate Vault Master Key & IP allowlist"),
]

DEFAULT_ROLE_PRESETS: List[Dict[str, Any]] = [
    {
        "role_key": "super_admin",
        "display_name": "Super Admin (Owner)",
        "description": "Full platform ownership including Admin governance, custom roles, Master Key rotation, and Vault purge.",
        "rank_level": 100,
        "is_system": True,
        "permissions": [p[0] for p in ALL_PERMISSIONS],
    },
    {
        "role_key": "admin",
        "display_name": "Admin",
        "description": "Operational administrator for team accounts, password requests, approvals, bulk dispatch, and Database Vault.",
        "rank_level": 90,
        "is_system": True,
        "permissions": [
            p[0]
            for p in ALL_PERMISSIONS
            if p[0] not in ("can_manage_admins", "can_manage_roles", "can_rotate_master_key")
        ],
    },
    {
        "role_key": "campus_crew_admin",
        "display_name": "Campus-Crew-Admin",
        "description": "Campus Crew operations lead managing approvals, bulk Excel dispatch, templates, SMTP, and analytics.",
        "rank_level": 75,
        "is_system": True,
        "permissions": [
            "can_draft_offers",
            "can_edit_locked_clauses",
            "can_submit_approval",
            "can_approve_offers",
            "can_send_single",
            "can_send_bulk",
            "can_send_announcements",
            "can_manage_templates",
            "can_manage_smtp",
            "can_view_all_campuses",
            "can_view_offers",
            "can_view_payroll",
            "can_manage_links",
            "can_view_audit",
            "can_view_analytics",
            "can_soft_delete",
        ],
    },
    {
        "role_key": "legal_reviewer",
        "display_name": "Legal / Compliance Reviewer",
        "description": "Final clause reviewer allowed to edit locked legal blocks, lock templates, and approve wording.",
        "rank_level": 65,
        "is_system": True,
        "permissions": [
            "can_edit_locked_clauses",
            "can_approve_offers",
            "can_manage_templates",
            "can_view_all_campuses",
            "can_view_offers",
            "can_view_audit",
            "can_view_analytics",
        ],
    },
    {
        "role_key": "hr_recruiter",
        "display_name": "HR Recruiter",
        "description": "Day-to-day sender for approved letters (single/bulk), follow-ups, and resends.",
        "rank_level": 60,
        "is_system": True,
        "permissions": [
            "can_view_all_campuses",
            "can_view_offers",
            "can_send_single",
            "can_send_bulk",
            "can_send_announcements",
            "can_manage_links",
            "can_view_analytics",
        ],
    },
    {
        "role_key": "campus_coordinator",
        "display_name": "Campus Coordinator",
        "description": "On-ground lead scoped to their assigned college/institution candidates and drafts.",
        "rank_level": 50,
        "is_system": True,
        "permissions": [
            "can_draft_offers",
            "can_submit_approval",
            "can_view_offers",
            "can_send_announcements",
            "can_view_analytics",
        ],
    },
    {
        "role_key": "template_designer",
        "display_name": "Template Designer",
        "description": "Owns branding, reusable templates, logos, and styling without access to candidate PII or sending.",
        "rank_level": 45,
        "is_system": True,
        "permissions": [
            "can_manage_templates",
        ],
    },
    {
        "role_key": "advocate",
        "display_name": "Advocate (Document Adder)",
        "description": "Drafts offer letters, imports .docx/.csv files, edits unlocked text, and submits for approval.",
        "rank_level": 40,
        "is_system": True,
        "permissions": [
            "can_draft_offers",
            "can_submit_approval",
            "can_view_all_campuses",
            "can_view_offers",
        ],
    },
    {
        "role_key": "support_agent",
        "display_name": "Support Agent",
        "description": "Assists candidates by extending expiry, reactivating/resending links, and viewing timelines.",
        "rank_level": 35,
        "is_system": True,
        "permissions": [
            "can_view_all_campuses",
            "can_view_offers",
            "can_manage_links",
            "can_view_analytics",
        ],
    },
    {
        "role_key": "finance_viewer",
        "display_name": "Finance / Payroll Viewer",
        "description": "Read-only access to accepted offers, compensation fields, and payroll CSV export.",
        "rank_level": 30,
        "is_system": True,
        "permissions": [
            "can_view_all_campuses",
            "can_view_payroll",
            "can_view_analytics",
        ],
    },
    {
        "role_key": "viewer",
        "display_name": "Auditor / Viewer",
        "description": "Read-only stakeholder access to offers, audit logs, and campaign analytics.",
        "rank_level": 20,
        "is_system": True,
        "permissions": [
            "can_view_all_campuses",
            "can_view_offers",
            "can_view_audit",
            "can_view_analytics",
        ],
    },
]


# ---------------------------------------------------------------------------
# Pure-Python RFC-6238 TOTP (Google Authenticator / MS Authenticator compatible)
# ---------------------------------------------------------------------------

def generate_totp_secret(length_bytes: int = 20) -> str:
    return base64.b32encode(secrets.token_bytes(length_bytes)).decode("ascii").rstrip("=")


def _normalize_b32(secret: str) -> bytes:
    cleaned = re.sub(r"[^A-Z2-7]", "", (secret or "").upper())
    pad = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * pad))


def totp_code(secret: str, timestamp: Optional[float] = None, step: int = 30, digits: int = 6) -> str:
    key = _normalize_b32(secret)
    counter = int((timestamp if timestamp is not None else time.time()) // step)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10**digits)
    return str(code_int).zfill(digits)


def verify_totp(secret: str, code: str, window: int = 1) -> bool:
    clean_code = re.sub(r"\s+", "", str(code or ""))
    if not clean_code.isdigit() or len(clean_code) != 6 or not secret:
        return False
    now = time.time()
    for delta in range(-window, window + 1):
        try:
            expected = totp_code(secret, now + delta * 30)
            if hmac.compare_digest(expected, clean_code):
                return True
        except Exception:
            return False
    return False


def build_otpauth_uri(username: str, secret: str, issuer: str = "HackerRank OfferLetter Studio") -> str:
    label = quote(f"{issuer}:{username}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&digits=6&period=30"


def generate_email_otp() -> str:
    return str(secrets.randbelow(900000) + 100000)


# ---------------------------------------------------------------------------
# 180-Day Remembered Device Token (HMAC-signed, bound to user + session_version)
# ---------------------------------------------------------------------------

def sign_remember_token(username: str, session_version: int, secret_key: str) -> str:
    exp = int(time.time()) + REMEMBER_DEVICE_SECONDS
    payload = f"{username}|{int(session_version)}|{exp}"
    sig = hmac.new(secret_key.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    raw = f"{payload}|{sig}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii")


def verify_remember_token(token: str, username: str, session_version: int, secret_key: str) -> bool:
    if not token or not username:
        return False
    try:
        decoded = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
        t_user, t_ver_s, t_exp_s, t_sig = decoded.split("|", 3)
        if not hmac.compare_digest(t_user, username):
            return False
        if int(t_ver_s) != int(session_version):
            return False
        if int(t_exp_s) < int(time.time()):
            return False
        payload = f"{t_user}|{t_ver_s}|{t_exp_s}"
        expected = hmac.new(secret_key.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, t_sig)
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Database Vault IP Allowlist Checker
# ---------------------------------------------------------------------------

def is_ip_allowed(remote_ip: str, allowlist_str: str) -> bool:
    rules = [part.strip() for part in (allowlist_str or "").split(",") if part.strip()]
    if not rules:
        return True
    try:
        ip_obj = ipaddress.ip_address((remote_ip or "").split(",")[0].strip())
    except ValueError:
        return False
    for rule in rules:
        try:
            if "/" in rule:
                if ip_obj in ipaddress.ip_network(rule, strict=False):
                    return True
            elif ip_obj == ipaddress.ip_address(rule):
                return True
        except ValueError:
            continue
    return False


# ---------------------------------------------------------------------------
# Locked Legal/Salary Clause Enforcement & Version Diff
# ---------------------------------------------------------------------------

def _extract_locked_blocks(raw_html: str) -> List[str]:
    if not raw_html or "data-locked" not in raw_html:
        return []
    try:
        doc = lxml_html.fragment_fromstring(raw_html, create_parent="div")
        nodes = doc.xpath('.//*[@data-locked="true"]')
        return [re.sub(r"\s+", " ", (n.text_content() or "").strip()) for n in nodes]
    except Exception:
        return []


def has_locked_clause_modification(previous_html: str, updated_html: str) -> bool:
    prev_locked = _extract_locked_blocks(previous_html)
    if not prev_locked:
        return False
    next_locked = _extract_locked_blocks(updated_html)
    return prev_locked != next_locked


def _html_to_lines(raw_html: str) -> List[str]:
    if not raw_html:
        return []
    try:
        doc = lxml_html.fragment_fromstring(raw_html, create_parent="div")
        txt = doc.text_content()
    except Exception:
        txt = re.sub(r"<[^>]+>", " ", raw_html)
    return [line.strip() for line in txt.splitlines() if line.strip()]


def compute_html_diff(old_html: str, new_html: str) -> List[Dict[str, str]]:
    old_lines = _html_to_lines(old_html)
    new_lines = _html_to_lines(new_html)
    diff_rows: List[Dict[str, str]] = []
    for line in difflib.unified_diff(old_lines, new_lines, fromfile="Previous", tofile="Current", lineterm=""):
        if line.startswith(("---", "+++", "@@")):
            diff_rows.append({"kind": "meta", "text": line})
        elif line.startswith("+"):
            diff_rows.append({"kind": "add", "text": line[1:].strip()})
        elif line.startswith("-"):
            diff_rows.append({"kind": "del", "text": line[1:].strip()})
        else:
            diff_rows.append({"kind": "ctx", "text": line.strip()})
    return diff_rows


def run_preflight_checks(
    rendered_html: str,
    subject: str,
    recipient_email: str,
    existing_offers: List[Dict[str, Any]],
) -> List[str]:
    warnings: List[str] = []
    unresolved_html = sorted(set(re.findall(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", rendered_html or "")))
    if unresolved_html:
        warnings.append(f"Unfilled template placeholder(s): {', '.join(unresolved_html)}")
    unresolved_subj = sorted(set(re.findall(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", subject or "")))
    if unresolved_subj:
        warnings.append(f"Unfilled subject placeholder(s): {', '.join(unresolved_subj)}")
    email = (recipient_email or "").strip().lower()
    if not email or not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        warnings.append("Candidate email is missing or invalid.")
    elif any(
        (o.get("candidate_email") or "").strip().lower() == email
        and not o.get("is_deleted")
        and o.get("status") in ("Sent", "Accepted")
        for o in existing_offers
    ):
        warnings.append(f"Duplicate notice: {email} already has a Sent or Accepted offer.")
    return warnings


# ---------------------------------------------------------------------------
# Authenticated Encryption Helper for Runtime Secrets (e.g., DB SMTP Config)
# ---------------------------------------------------------------------------

def _derive_enc_keys(secret_key: str) -> Tuple[bytes, bytes]:
    master = hashlib.sha256((secret_key or "").encode("utf-8")).digest()
    enc_k = hashlib.sha256(master + b"|enc").digest()
    mac_k = hashlib.sha256(master + b"|mac").digest()
    return enc_k, mac_k


def _keystream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    blocks = bytearray()
    counter = 0
    while len(blocks) < length:
        blocks.extend(hashlib.sha256(enc_key + nonce + struct.pack(">I", counter)).digest())
        counter += 1
    return bytes(blocks[:length])


def encrypt_secret_json(payload: Dict[str, Any], secret_key: str) -> str:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    enc_k, mac_k = _derive_enc_keys(secret_key)
    nonce = secrets.token_bytes(16)
    stream = _keystream(enc_k, nonce, len(raw))
    ct = bytes(a ^ b for a, b in zip(raw, stream))
    tag = hmac.new(mac_k, nonce + ct, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(nonce + tag + ct).decode("ascii")


def decrypt_secret_json(token: str, secret_key: str) -> Optional[Dict[str, Any]]:
    if not token or not secret_key:
        return None
    try:
        blob = base64.urlsafe_b64decode(token.encode("ascii"))
        if len(blob) < 48:
            return None
        nonce, tag, ct = blob[:16], blob[16:48], blob[48:]
        enc_k, mac_k = _derive_enc_keys(secret_key)
        expected = hmac.new(mac_k, nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, tag):
            return None
        pt = bytes(a ^ b for a, b in zip(ct, _keystream(enc_k, nonce, len(ct))))
        parsed = json.loads(pt.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None
