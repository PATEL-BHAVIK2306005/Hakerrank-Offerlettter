"""Auxiliary multi-backend persistence (Supabase primary -> MongoDB -> SQLite fallback).

Handles:
- Dynamic permission roles (`studio_roles`)
- User accounts, TOTP/2FA & lockouts (`studio_users`)
- Password set & Admin-approved forgot-password requests (`password_requests`)
- Offer version history (`offer_versions`)
- System audit log (`audit_events`)
- Reusable templates (`offer_templates`)
- Candidate portal telemetry (`candidate_events`)
- Active sessions & security settings (`studio_sessions`, `studio_settings`)
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import requests
from werkzeug.security import generate_password_hash

from auth_security import DEFAULT_ROLE_PRESETS

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_SB_TABLE_CACHE: Dict[str, Tuple[bool, float]] = {}
_MONGO_AVAIL_CACHE: Tuple[Optional[bool], float] = (None, 0.0)
_AUX_LIST_CACHE: Dict[str, Tuple[List[Dict[str, Any]], float]] = {}
_ROLES_SEEDED_AT: float = 0.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _future_iso(hours: int = 0, days: int = 0, minutes: int = 0) -> str:
    dt = datetime.now(timezone.utc) + timedelta(hours=hours, days=days, minutes=minutes)
    return dt.strftime("%Y-%m-%d %H:%M:%S UTC")


def _supabase_cfg():
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    secret = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    return url, secret


def _sb_enabled() -> bool:
    url, secret = _supabase_cfg()
    return bool(url and secret and "•" not in secret)


def _sb_headers(prefer: str = "") -> Dict[str, str]:
    _, secret = _supabase_cfg()
    hdrs = {"apikey": secret, "Content-Type": "application/json"}
    if secret.startswith("eyJ"):
        hdrs["Authorization"] = f"Bearer {secret}"
    if prefer:
        hdrs["Prefer"] = prefer
    return hdrs


def _sb_url(table: str) -> str:
    url, _ = _supabase_cfg()
    return f"{url}/rest/v1/{table}"


def _sb_table_ready(table: str) -> bool:
    if not _sb_enabled():
        return False
    now = time.monotonic()
    cached = _SB_TABLE_CACHE.get(table)
    if cached and (cached[0] or (now - cached[1]) < 300.0):
        return cached[0]
    try:
        resp = requests.get(
            _sb_url(table),
            headers=_sb_headers(),
            params={"limit": "1"},
            timeout=2.5,
        )
        ok = resp.status_code == 200
        _SB_TABLE_CACHE[table] = (ok, now)
        return ok
    except Exception:
        _SB_TABLE_CACHE[table] = (False, now)
        return False


def _mongo_db():
    from storage import _get_db  # local import avoids circular startup dependency

    return _get_db()


def _mongo_available() -> bool:
    global _MONGO_AVAIL_CACHE
    if os.getenv("VERCEL") and not os.getenv("MONGODB_URI"):
        return False
    now = time.monotonic()
    cached_ok, cached_ts = _MONGO_AVAIL_CACHE
    if cached_ok is not None and (now - cached_ts) < 60.0:
        return cached_ok
    try:
        from storage import _get_client

        _get_client().admin.command("ping")
        _MONGO_AVAIL_CACHE = (True, now)
        return True
    except Exception:
        _MONGO_AVAIL_CACHE = (False, now)
        return False


def _sqlite_path() -> str:
    primary = os.path.join(BASE_DIR, "offers_rbac.db")
    if os.getenv("VERCEL"):
        return "/tmp/offers_rbac.db"
    try:
        probe = os.path.join(BASE_DIR, ".write_test")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("1")
        os.remove(probe)
        return primary
    except OSError:
        return "/tmp/offers_rbac.db"


def _sqlite_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_sqlite_path())
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS kv_records (
            collection TEXT NOT NULL,
            rec_key TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            UNIQUE(collection, rec_key)
        )
        """
    )
    conn.commit()
    return conn


def _invalidate_aux_cache(collection: str) -> None:
    _AUX_LIST_CACHE.pop(collection, None)


def _aux_list(collection: str, order_desc: bool = True, limit: int = 200) -> List[Dict[str, Any]]:
    now = time.monotonic()
    cached = _AUX_LIST_CACHE.get(collection)
    if cached and (now - cached[1]) < 15.0 and len(cached[0]) <= limit:
        rows = cached[0]
        return list(reversed(rows)) if order_desc else list(rows)

    rows_asc: Optional[List[Dict[str, Any]]] = None
    if _sb_table_ready(collection):
        try:
            resp = requests.get(
                _sb_url(collection),
                headers=_sb_headers(),
                params={"select": "*", "limit": str(max(limit, 200))},
                timeout=4,
            )
            if resp.ok:
                rows_asc = resp.json() or []
        except Exception:
            rows_asc = None

    if rows_asc is None and _mongo_available():
        try:
            rows_asc = list(_mongo_db()[collection].find({}, {"_id": 0}).limit(max(limit, 200)))
        except Exception:
            rows_asc = None

    if rows_asc is None:
        conn = _sqlite_conn()
        try:
            db_rows = conn.execute(
                "SELECT payload_json FROM kv_records WHERE collection=? ORDER BY seq ASC LIMIT ?",
                (collection, max(limit, 200)),
            ).fetchall()
            rows_asc = [json.loads(r[0]) for r in db_rows]
        finally:
            conn.close()

    _AUX_LIST_CACHE[collection] = (rows_asc, now)
    out = list(reversed(rows_asc)) if order_desc else list(rows_asc)
    return out[:limit]


def _aux_upsert(collection: str, key_field: str, key_val: str, record: Dict[str, Any]) -> Dict[str, Any]:
    _invalidate_aux_cache(collection)
    data = dict(record)
    data[key_field] = key_val

    if _sb_table_ready(collection):
        try:
            resp = requests.post(
                _sb_url(collection),
                headers=_sb_headers("resolution=merge-duplicates,return=representation"),
                json=data,
                timeout=8,
            )
            if resp.ok and resp.text.strip():
                out = resp.json()
                return out[0] if isinstance(out, list) and out else data
        except Exception:
            pass

    if _mongo_available():
        try:
            _mongo_db()[collection].update_one({key_field: key_val}, {"$set": data}, upsert=True)
            return data
        except Exception:
            pass

    conn = _sqlite_conn()
    try:
        conn.execute(
            """
            INSERT INTO kv_records(collection, rec_key, payload_json)
            VALUES (?, ?, ?)
            ON CONFLICT(collection, rec_key) DO UPDATE SET payload_json=excluded.payload_json
            """,
            (collection, str(key_val), json.dumps(data, ensure_ascii=False, default=str)),
        )
        conn.commit()
        return data
    finally:
        conn.close()


def _aux_insert(collection: str, record: Dict[str, Any]) -> Dict[str, Any]:
    _invalidate_aux_cache(collection)
    data = dict(record)
    if "id" not in data or not data["id"]:
        data["id"] = int(time.time() * 1000) + secrets.randbelow(999)

    if _sb_table_ready(collection):
        try:
            sb_body = {k: v for k, v in data.items() if k != "id"}
            resp = requests.post(
                _sb_url(collection),
                headers=_sb_headers("return=representation"),
                json=sb_body,
                timeout=8,
            )
            if resp.ok and resp.text.strip():
                out = resp.json()
                return out[0] if isinstance(out, list) and out else data
        except Exception:
            pass

    if _mongo_available():
        try:
            _mongo_db()[collection].insert_one(dict(data))
            return data
        except Exception:
            pass

    rec_key = str(data.get("id") or secrets.token_hex(8))
    return _aux_upsert(collection, "id", rec_key, data)


def _aux_delete(collection: str, key_field: str, key_val: str) -> bool:
    _invalidate_aux_cache(collection)
    if _sb_table_ready(collection):
        try:
            resp = requests.delete(
                _sb_url(collection),
                headers=_sb_headers("return=representation"),
                params={key_field: f"eq.{key_val}"},
                timeout=8,
            )
            if resp.ok:
                return True
        except Exception:
            pass

    if _mongo_available():
        try:
            res = _mongo_db()[collection].delete_many({key_field: key_val})
            return res.deleted_count > 0
        except Exception:
            pass

    conn = _sqlite_conn()
    try:
        cur = conn.execute("DELETE FROM kv_records WHERE collection=? AND rec_key=?", (collection, str(key_val)))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Dynamic Permission Roles (`studio_roles`)
# ---------------------------------------------------------------------------

def ensure_default_roles() -> List[Dict[str, Any]]:
    global _ROLES_SEEDED_AT
    now = time.monotonic()
    raw_roles = _aux_list("studio_roles", order_desc=False, limit=100)
    existing = {r.get("role_key"): r for r in raw_roles if r.get("role_key")}
    if (now - _ROLES_SEEDED_AT) > 60.0:
        for preset in DEFAULT_ROLE_PRESETS:
            if preset["role_key"] not in existing:
                rec = dict(preset)
                rec["updated_at"] = _now_iso()
                _aux_upsert("studio_roles", "role_key", preset["role_key"], rec)
                existing[preset["role_key"]] = rec
        _ROLES_SEEDED_AT = now
    else:
        for preset in DEFAULT_ROLE_PRESETS:
            existing.setdefault(preset["role_key"], preset)
    roles = list(existing.values())
    roles.sort(key=lambda r: int(r.get("rank_level", 10)), reverse=True)
    return roles


def list_roles() -> List[Dict[str, Any]]:
    return ensure_default_roles()


def get_role(role_key: str) -> Optional[Dict[str, Any]]:
    for r in ensure_default_roles():
        if r.get("role_key") == role_key:
            return r
    return None


def upsert_role(
    *,
    role_key: str,
    display_name: str,
    description: str,
    permissions: List[str],
    rank_level: int = 40,
) -> Dict[str, Any]:
    existing = get_role(role_key)
    rec = {
        "role_key": role_key,
        "display_name": display_name.strip(),
        "description": description.strip(),
        "permissions": sorted(set(permissions)),
        "is_system": bool(existing.get("is_system")) if existing else False,
        "rank_level": int(rank_level),
        "updated_at": _now_iso(),
    }
    return _aux_upsert("studio_roles", "role_key", role_key, rec)


def delete_role(role_key: str) -> bool:
    role = get_role(role_key)
    if not role or role.get("is_system"):
        return False
    return _aux_delete("studio_roles", "role_key", role_key)


# ---------------------------------------------------------------------------
# Users (`studio_users`)
# ---------------------------------------------------------------------------

def ensure_root_super_admin(username: str, pwd_hash: str) -> Dict[str, Any]:
    users = _aux_list("studio_users", order_desc=False, limit=500)
    for u in users:
        if (u.get("username") or "").lower() == username.lower():
            return u
    rec = {
        "username": username,
        "email": os.getenv("SMTP_FROM_EMAIL", "").strip(),
        "full_name": "Studio Owner",
        "role_key": "super_admin",
        "campus_scope": "",
        "password_hash": pwd_hash,
        "status": "active",
        "must_change_password": False,
        "two_factor_enabled": False,
        "totp_secret": "",
        "two_factor_method": "email",
        "session_version": 1,
        "failed_attempts": 0,
        "locked_until": "",
        "last_login_at": "",
        "created_by": "system",
        "created_at": _now_iso(),
    }
    return _aux_upsert("studio_users", "username", username, rec)


def list_users() -> List[Dict[str, Any]]:
    users = _aux_list("studio_users", order_desc=False, limit=500)
    sanitized = []
    for u in users:
        copy_u = dict(u)
        copy_u.pop("password_hash", None)
        copy_u.pop("totp_secret", None)
        sanitized.append(copy_u)
    return sanitized


def get_user(identifier: str) -> Optional[Dict[str, Any]]:
    ident = (identifier or "").strip().lower()
    if not ident:
        return None
    for u in _aux_list("studio_users", order_desc=False, limit=500):
        if (u.get("username") or "").strip().lower() == ident or (u.get("email") or "").strip().lower() == ident:
            return u
    return None


def upsert_user_record(user_dict: Dict[str, Any]) -> Dict[str, Any]:
    return _aux_upsert("studio_users", "username", user_dict["username"], user_dict)


def create_user(
    *,
    username: str,
    email: str,
    full_name: str,
    role_key: str,
    password: str = "",
    campus_scope: str = "",
    status: str = "active",
    must_change_password: bool = True,
    two_factor_enabled: bool = False,
    two_factor_method: str = "email",
    created_by: str = "admin",
) -> Dict[str, Any]:
    pwd_hash = generate_password_hash(password) if password else ""
    rec = {
        "username": username.strip(),
        "email": email.strip().lower(),
        "full_name": full_name.strip(),
        "role_key": role_key.strip(),
        "campus_scope": campus_scope.strip(),
        "password_hash": pwd_hash,
        "status": status,
        "must_change_password": must_change_password,
        "two_factor_enabled": two_factor_enabled or role_key in ("super_admin", "admin"),
        "totp_secret": "",
        "two_factor_method": two_factor_method,
        "session_version": 1,
        "failed_attempts": 0,
        "locked_until": "",
        "last_login_at": "",
        "created_by": created_by,
        "created_at": _now_iso(),
    }
    return upsert_user_record(rec)


# ---------------------------------------------------------------------------
# Active Sessions & Sign Out All Devices (`studio_sessions`)
# ---------------------------------------------------------------------------

def register_session(session_id: str, username: str, role_key: str, ip_address: str, user_agent: str) -> None:
    rec = {
        "session_id": session_id,
        "username": username,
        "role_key": role_key,
        "ip_address": ip_address[:64],
        "user_agent": (user_agent or "")[:180],
        "is_active": True,
        "created_at": _now_iso(),
        "last_seen_at": _now_iso(),
    }
    _aux_upsert("studio_sessions", "session_id", session_id, rec)


def list_active_sessions(username: Optional[str] = None) -> List[Dict[str, Any]]:
    rows = _aux_list("studio_sessions", order_desc=True, limit=200)
    out = [r for r in rows if r.get("is_active", True)]
    if username:
        out = [r for r in out if (r.get("username") or "").lower() == username.lower()]
    return out


def revoke_session(session_id: str) -> None:
    for r in _aux_list("studio_sessions", order_desc=True, limit=200):
        if r.get("session_id") == session_id:
            r["is_active"] = False
            _aux_upsert("studio_sessions", "session_id", session_id, r)
            break


def is_session_active(session_id: str) -> bool:
    if not session_id:
        return True
    rows = _aux_list("studio_sessions", order_desc=True, limit=200)
    for r in rows:
        if r.get("session_id") == session_id:
            return bool(r.get("is_active", True))
    return True


# ---------------------------------------------------------------------------
# Account Activation & Admin-Approved Password Reset (`password_requests`)
# ---------------------------------------------------------------------------

def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def create_password_request(
    *,
    request_type: str,
    username: str,
    email: str,
    full_name: str = "",
    requested_role: str = "advocate",
    campus_scope: str = "",
    reason: str = "",
) -> Dict[str, Any]:
    rec = {
        "request_type": request_type,  # 'activation' or 'forgot_password'
        "username": username.strip(),
        "email": email.strip().lower(),
        "full_name": full_name.strip(),
        "requested_role": requested_role.strip() or "advocate",
        "campus_scope": campus_scope.strip(),
        "reason": reason.strip()[:300],
        "status": "Pending",
        "token_hash": "",
        "expires_at": "",
        "handled_by": "",
        "handled_at": "",
        "created_at": _now_iso(),
    }
    return _aux_insert("password_requests", rec)


def list_password_requests() -> List[Dict[str, Any]]:
    rows = _aux_list("password_requests", order_desc=True, limit=200)
    for r in rows:
        r.pop("token_hash", None)
    return rows


def get_password_request_by_id(req_id: str) -> Optional[Dict[str, Any]]:
    for r in _aux_list("password_requests", order_desc=True, limit=200):
        if str(r.get("id")) == str(req_id):
            return r
    return None


def issue_request_reset_token(req_id: str, handled_by: str) -> Optional[str]:
    req = get_password_request_by_id(req_id)
    if not req:
        return None
    raw_token = secrets.token_urlsafe(24)
    req["token_hash"] = _hash_token(raw_token)
    req["expires_at"] = _future_iso(hours=48)
    req["status"] = "Dispatched"
    req["handled_by"] = handled_by
    req["handled_at"] = _now_iso()
    _aux_upsert("password_requests", "id", str(req["id"]), req)
    return raw_token


def mark_request_completed(req_id: str, status: str = "Completed", handled_by: str = "") -> None:
    req = get_password_request_by_id(req_id)
    if not req:
        return
    req["status"] = status
    req["token_hash"] = ""
    if handled_by:
        req["handled_by"] = handled_by
    req["handled_at"] = _now_iso()
    _aux_upsert("password_requests", "id", str(req["id"]), req)


def verify_password_set_token(raw_token: str) -> Optional[Dict[str, Any]]:
    th = _hash_token((raw_token or "").strip())
    now = _now_iso()
    for r in _aux_list("password_requests", order_desc=True, limit=200):
        if r.get("token_hash") == th and r.get("status") in ("Dispatched", "Approved"):
            exp = r.get("expires_at") or ""
            if exp and exp < now:
                return None
            return r
    return None


# ---------------------------------------------------------------------------
# Offer Version History (`offer_versions`)
# ---------------------------------------------------------------------------

def record_offer_version(
    *,
    offer_id: Any,
    offer_token: str,
    version_no: int,
    status_snapshot: str,
    template_html: str,
    rendered_html: str,
    merge_data: Dict[str, Any],
    edited_by: str,
    note: str = "",
) -> Dict[str, Any]:
    rec = {
        "offer_id": str(offer_id),
        "offer_token": offer_token,
        "version_no": int(version_no),
        "status_snapshot": status_snapshot,
        "template_html": template_html,
        "rendered_html": rendered_html,
        "merge_data": merge_data,
        "edited_by": edited_by,
        "note": note,
        "created_at": _now_iso(),
    }
    return _aux_insert("offer_versions", rec)


def list_offer_versions(offer_id: Any) -> List[Dict[str, Any]]:
    oid = str(offer_id)
    rows = [r for r in _aux_list("offer_versions", order_desc=True, limit=300) if str(r.get("offer_id")) == oid]
    rows.sort(key=lambda r: int(r.get("version_no", 0)), reverse=True)
    return rows


# ---------------------------------------------------------------------------
# Security & Governance Audit Log (`audit_events`)
# ---------------------------------------------------------------------------

def log_audit_event(
    *,
    actor_user: str,
    actor_role: str,
    action: str,
    target_type: str = "",
    target_id: str = "",
    before_state: str = "",
    after_state: str = "",
    details: str = "",
    ip_address: str = "",
) -> None:
    rec = {
        "actor_user": actor_user,
        "actor_role": actor_role,
        "action": action,
        "target_type": target_type,
        "target_id": str(target_id),
        "before_state": str(before_state)[:200],
        "after_state": str(after_state)[:200],
        "details": (details or "")[:400],
        "ip_address": (ip_address or "")[:64],
        "created_at": _now_iso(),
    }
    _aux_insert("audit_events", rec)


def list_audit_events(limit: int = 120) -> List[Dict[str, Any]]:
    return _aux_list("audit_events", order_desc=True, limit=limit)


# ---------------------------------------------------------------------------
# Reusable Team Templates (`offer_templates`)
# ---------------------------------------------------------------------------

def list_templates() -> List[Dict[str, Any]]:
    rows = _aux_list("offer_templates", order_desc=True, limit=100)
    return [r for r in rows if r.get("is_active", True)]


def upsert_template(
    *,
    slug: str,
    name: str,
    category: str,
    template_html: str,
    default_subject: str,
    default_email_body: str,
    default_merge_data: Dict[str, Any],
    is_locked: bool = False,
    created_by: str = "",
) -> Dict[str, Any]:
    rec = {
        "slug": slug,
        "name": name.strip(),
        "category": category.strip() or "general",
        "template_html": template_html,
        "default_subject": default_subject,
        "default_email_body": default_email_body,
        "default_merge_data": default_merge_data or {},
        "is_locked": bool(is_locked),
        "is_active": True,
        "created_by": created_by,
        "updated_at": _now_iso(),
    }
    return _aux_upsert("offer_templates", "slug", slug, rec)


def delete_template(slug: str) -> bool:
    return _aux_delete("offer_templates", "slug", slug)


# ---------------------------------------------------------------------------
# Candidate Portal Telemetry (`candidate_events`)
# ---------------------------------------------------------------------------

def log_candidate_event(
    *,
    offer_id: Any,
    offer_token: str,
    event_type: str,
    actor_name: str = "",
    note: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    oid = int(str(offer_id)) if offer_id is not None and str(offer_id).isdigit() else None
    rec = {
        "offer_id": oid,
        "offer_token": offer_token,
        "event_type": event_type,
        "actor_name": actor_name[:120],
        "note": (note or "")[:300],
        "metadata": metadata or {},
        "created_at": _now_iso(),
    }
    _aux_insert("candidate_events", rec)


def list_candidate_events(offer_token: str = "", limit: int = 120) -> List[Dict[str, Any]]:
    rows = _aux_list("candidate_events", order_desc=True, limit=limit)
    if offer_token:
        return [r for r in rows if r.get("offer_token") == offer_token]
    return rows


# ---------------------------------------------------------------------------
# App Security Settings (`studio_settings`)
# ---------------------------------------------------------------------------

def get_setting(key: str, default: str = "") -> str:
    for r in _aux_list("studio_settings", order_desc=False, limit=100):
        if r.get("setting_key") == key:
            return str(r.get("setting_value") or default)
    return default


def set_setting(key: str, value: str, actor: str = "") -> Dict[str, Any]:
    rec = {
        "setting_key": key,
        "setting_value": value,
        "updated_by": actor,
        "updated_at": _now_iso(),
    }
    return _aux_upsert("studio_settings", "setting_key", key, rec)


# ---------------------------------------------------------------------------
# Newsletter Assets & Announcement Campaigns
# ---------------------------------------------------------------------------

def list_newsletter_assets(limit: int = 50) -> List[Dict[str, Any]]:
    return _aux_list("newsletter_assets", order_desc=True, limit=limit)


def get_newsletter_asset(slug: str) -> Optional[Dict[str, Any]]:
    clean = (slug or "").strip()
    if not clean:
        return None
    for item in list_newsletter_assets(limit=100):
        if (item.get("slug") or "") == clean:
            return item
    return None


def upsert_newsletter_asset(
    *,
    slug: str,
    original_name: str,
    content_type: str,
    size_bytes: int,
    storage_kind: str,
    storage_path: str,
    public_url: str = "",
    uploaded_by: str = "",
) -> Dict[str, Any]:
    existing = get_newsletter_asset(slug)
    rec = {
        "slug": slug,
        "original_name": original_name,
        "content_type": content_type or "application/octet-stream",
        "size_bytes": int(size_bytes or 0),
        "storage_kind": storage_kind or "local",
        "storage_path": storage_path,
        "public_url": public_url,
        "download_count": int(existing.get("download_count") or 0) if existing else 0,
        "uploaded_by": uploaded_by,
        "created_at": (existing.get("created_at") if existing else "") or _now_iso(),
    }
    return _aux_upsert("newsletter_assets", "slug", slug, rec)


def increment_newsletter_download(slug: str) -> None:
    item = get_newsletter_asset(slug)
    if not item:
        return
    item["download_count"] = int(item.get("download_count") or 0) + 1
    _aux_upsert("newsletter_assets", "slug", slug, item)


def delete_newsletter_asset(slug: str) -> bool:
    return _aux_delete("newsletter_assets", "slug", slug)


def log_announcement_campaign(
    *,
    batch_id: str,
    mode: str,
    category: str,
    subject: str,
    newsletter_slug: str = "",
    total_count: int = 0,
    sent_count: int = 0,
    failed_count: int = 0,
    sent_by: str = "",
) -> Dict[str, Any]:
    existing = None
    for item in _aux_list("announcement_campaigns", order_desc=True, limit=100):
        if item.get("batch_id") == batch_id:
            existing = item
            break
    rec = {
        "batch_id": batch_id,
        "mode": mode,
        "category": category,
        "subject": subject,
        "newsletter_slug": newsletter_slug,
        "total_count": int((existing.get("total_count") or 0) if existing else 0) + int(total_count),
        "sent_count": int((existing.get("sent_count") or 0) if existing else 0) + int(sent_count),
        "failed_count": int((existing.get("failed_count") or 0) if existing else 0) + int(failed_count),
        "sent_by": sent_by or (existing.get("sent_by") if existing else ""),
        "created_at": (existing.get("created_at") if existing else "") or _now_iso(),
    }
    return _aux_upsert("announcement_campaigns", "batch_id", batch_id, rec)


def list_announcement_campaigns(limit: int = 40) -> List[Dict[str, Any]]:
    return _aux_list("announcement_campaigns", order_desc=True, limit=limit)


# ---------------------------------------------------------------------------
# Saved Email Templates (`email_templates`: offer / announcement / newsletter)
# ---------------------------------------------------------------------------

def list_email_templates(scope: str = "") -> List[Dict[str, Any]]:
    items = _aux_list("email_templates", order_desc=True, limit=100)
    if scope:
        return [i for i in items if (i.get("scope") or "offer") == scope]
    return items


def upsert_email_template(
    *,
    slug: str,
    name: str,
    scope: str = "offer",
    subject: str = "",
    body: str = "",
    cc: str = "",
    cc_campus_crew: bool = False,
    category: str = "",
    created_by: str = "",
) -> Dict[str, Any]:
    rec = {
        "slug": slug,
        "name": name,
        "scope": scope or "offer",
        "subject": subject,
        "body": body,
        "cc": cc,
        "cc_campus_crew": bool(cc_campus_crew),
        "category": category,
        "created_by": created_by,
        "updated_at": _now_iso(),
    }
    return _aux_upsert("email_templates", "slug", slug, rec)


def delete_email_template(slug: str) -> bool:
    return _aux_delete("email_templates", "slug", slug)


# ---------------------------------------------------------------------------
# Poll-Based & Typed Response Form Announcements + 20-20 Batch Tracking
# ---------------------------------------------------------------------------

DEFAULT_POLL_FIELDS: List[Dict[str, Any]] = [
    {"key": "name", "label": "Full Name", "type": "string", "required": True, "options": ""},
    {"key": "email", "label": "Email ID", "type": "email", "required": True, "options": ""},
    {"key": "university", "label": "University Name", "type": "string", "required": True, "options": ""},
    {"key": "hod_email", "label": "Placement HOD or Department HOD Email ID", "type": "email", "required": True, "options": ""},
]


def list_polls(limit: int = 50) -> List[Dict[str, Any]]:
    return _aux_list("studio_polls", order_desc=True, limit=limit)


def get_poll_by_token(token: str) -> Optional[Dict[str, Any]]:
    clean = (token or "").strip()
    if not clean:
        return None
    for item in list_polls(limit=150):
        if (item.get("token") or "") == clean:
            return item
    return None


def upsert_poll_record(
    *,
    token: str = "",
    mode: str = "poll",
    title: str,
    description: str = "",
    yes_label: str = "Yes, Count Me In",
    no_label: str = "No, Not Right Now",
    fields_json: Optional[List[Dict[str, Any]]] = None,
    notify_email: str = "",
    notify_cc: str = "",
    batch_size: int = 20,
    created_by: str = "",
) -> Dict[str, Any]:
    clean_tok = (token or "").strip() or f"{'form' if mode == 'form' else 'poll'}-{secrets.token_hex(4)}"
    existing = get_poll_by_token(clean_tok)
    now_iso = _now_iso()
    rec = {
        "token": clean_tok,
        "mode": "form" if mode == "form" else "poll",
        "title": title.strip(),
        "description": description.strip(),
        "yes_label": (yes_label or "Yes, Count Me In").strip(),
        "no_label": (no_label or "No, Not Right Now").strip(),
        "fields_json": fields_json if fields_json is not None else [dict(f) for f in DEFAULT_POLL_FIELDS],
        "notify_email": notify_email.strip().lower(),
        "notify_cc": notify_cc.strip(),
        "batch_size": max(1, min(200, int(batch_size or 20))),
        "last_batch_no": int(existing.get("last_batch_no") or 0) if existing else 0,
        "last_digest_error": existing.get("last_digest_error", "") if existing else "",
        "is_active": True if not existing else bool(existing.get("is_active", True)),
        "created_by": (existing.get("created_by") if existing else "") or created_by,
        "created_at": (existing.get("created_at") if existing else "") or now_iso,
        "updated_at": now_iso,
    }
    return _aux_upsert("studio_polls", "token", clean_tok, rec)


def update_poll_meta(token: str, **updates: Any) -> Optional[Dict[str, Any]]:
    rec = get_poll_by_token(token)
    if not rec:
        return None
    rec.update(updates)
    rec["updated_at"] = _now_iso()
    return _aux_upsert("studio_polls", "token", token, rec)


def delete_poll(token: str) -> bool:
    for resp in list_poll_responses(token, limit=500):
        _aux_delete("poll_responses", "id", str(resp.get("id") or ""))
    return _aux_delete("studio_polls", "token", token)


def list_poll_responses(poll_token: str = "", limit: int = 500) -> List[Dict[str, Any]]:
    rows = _aux_list("poll_responses", order_desc=False, limit=limit)
    if poll_token:
        return [r for r in rows if (r.get("poll_token") or "") == poll_token]
    return rows


def has_poll_response_email(poll_token: str, email_addr: str) -> bool:
    target = (email_addr or "").strip().lower()
    if not target:
        return False
    for r in list_poll_responses(poll_token, limit=500):
        if (r.get("respondent_email") or "").strip().lower() == target:
            return True
    return False


def create_poll_response(
    *,
    poll_token: str,
    choice: str,
    respondent_email: str,
    answers_json: Dict[str, Any],
    submitted_ip: str = "",
) -> Dict[str, Any]:
    rid = f"pr-{int(time.time() * 1000)}-{secrets.token_hex(3)}"
    rec = {
        "id": rid,
        "poll_token": poll_token,
        "choice": choice,
        "respondent_email": (respondent_email or "").strip().lower(),
        "answers_json": answers_json,
        "digest_batch_no": 0,
        "submitted_ip": submitted_ip,
        "created_at": _now_iso(),
    }
    return _aux_upsert("poll_responses", "id", rid, rec)


def mark_poll_responses_batch(response_ids: List[str], batch_no: int) -> None:
    id_set = set(response_ids)
    for r in list_poll_responses(limit=500):
        if str(r.get("id") or "") in id_set:
            r["digest_batch_no"] = int(batch_no)
            _aux_upsert("poll_responses", "id", str(r["id"]), r)
