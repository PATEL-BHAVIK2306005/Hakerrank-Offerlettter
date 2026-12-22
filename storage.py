"""Database persistence for Offer Letter Studio (Supabase primary, MongoDB fallback)."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Union

import requests
from bson import ObjectId
from pymongo import DESCENDING, MongoClient, ReturnDocument

SQLITE_BACKUP_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "offers.db")

_CLIENT_CACHE: Dict[str, MongoClient] = {}
_SUPABASE_TABLE_READY = False
_LAST_SB_CHECK_TS = 0.0


# ---------------------------------------------------------------------------
# Configuration helpers
# ---------------------------------------------------------------------------

def _supabase_config() -> Tuple[str, str, str]:
    url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    secret = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    table = os.getenv("SUPABASE_TABLE", "offers").strip() or "offers"
    return url, secret, table


def _supabase_configured() -> bool:
    url, secret, _ = _supabase_config()
    return bool(url and secret and "•" not in secret)


def _supabase_headers(prefer: str = "") -> Dict[str, str]:
    _, secret, _ = _supabase_config()
    headers = {
        "apikey": secret,
        "Content-Type": "application/json",
    }
    if secret.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {secret}"
    if prefer:
        headers["Prefer"] = prefer
    return headers


def _supabase_rest_url(table_override: Optional[str] = None) -> str:
    url, _, table = _supabase_config()
    return f"{url}/rest/v1/{table_override or table}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# ---------------------------------------------------------------------------
# MongoDB helpers (used when Supabase is not configured or table not created yet)
# ---------------------------------------------------------------------------

def _mongo_config() -> Tuple[str, str, str]:
    uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017/").strip() or "mongodb://localhost:27017/"
    db_name = os.getenv("MONGODB_DB", "offer_letter_studio").strip() or "offer_letter_studio"
    coll_name = os.getenv("MONGODB_COLLECTION", "offers").strip() or "offers"
    return uri, db_name, coll_name


def _get_client() -> MongoClient:
    uri, _, _ = _mongo_config()
    client = _CLIENT_CACHE.get(uri)
    if client is None:
        client = MongoClient(uri, serverSelectionTimeoutMS=5000)
        _CLIENT_CACHE[uri] = client
    return client


def _get_db():
    _, db_name, _ = _mongo_config()
    return _get_client()[db_name]


def _get_collection():
    _, _, coll_name = _mongo_config()
    return _get_db()[coll_name]


def _doc_to_dict(doc: Dict[str, Any]) -> Dict[str, Any]:
    data = dict(doc)
    mongo_oid = data.pop("_id", None)
    if data.get("id") is None and mongo_oid is not None:
        data["id"] = str(mongo_oid)
    if mongo_oid is not None:
        data["mongo_id"] = str(mongo_oid)
    return _normalize_offer(data)


def _id_filter(offer_id: Union[int, str]) -> Dict[str, Any]:
    if isinstance(offer_id, int):
        return {"id": offer_id}
    raw = str(offer_id).strip()
    if raw.isdigit():
        return {"id": int(raw)}
    if ObjectId.is_valid(raw):
        return {"_id": ObjectId(raw)}
    return {"id": raw}


def _next_mongo_offer_id() -> int:
    coll = _get_collection()
    counters = _get_db()["counters"]
    if counters.find_one({"_id": "offers"}) is None:
        top = coll.find_one({"id": {"$type": "number"}}, sort=[("id", DESCENDING)])
        start_seq = int(top["id"]) if top and top.get("id") is not None else 0
        counters.update_one(
            {"_id": "offers"},
            {"$setOnInsert": {"seq": start_seq}},
            upsert=True,
        )
    updated = counters.find_one_and_update(
        {"_id": "offers"},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=ReturnDocument.AFTER,
    )
    return int(updated["seq"])


def _read_sqlite_backup_rows() -> List[Dict[str, Any]]:
    if not os.path.exists(SQLITE_BACKUP_PATH):
        return []
    try:
        conn = sqlite3.connect(SQLITE_BACKUP_PATH)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM offers ORDER BY id ASC").fetchall()
        conn.close()
    except sqlite3.Error:
        return []

    items: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        try:
            merge_data = json.loads(item.pop("merge_data_json", "{}") or "{}")
        except json.JSONDecodeError:
            merge_data = {}
        item["merge_data"] = merge_data if isinstance(merge_data, dict) else {}
        items.append(item)
    return items


def _migrate_sqlite_to_mongo_if_empty() -> None:
    coll = _get_collection()
    if coll.count_documents({}, limit=1) > 0:
        return
    rows = _read_sqlite_backup_rows()
    if not rows:
        return

    max_id = 0
    docs: List[Dict[str, Any]] = []
    for item in rows:
        item_id = int(item["id"])
        max_id = max(max_id, item_id)
        docs.append(
            {
                "id": item_id,
                "token": item["token"],
                "candidate_name": item.get("candidate_name", ""),
                "candidate_email": item.get("candidate_email", ""),
                "role_title": item.get("role_title", ""),
                "company_name": item.get("company_name", ""),
                "subject": item.get("subject", ""),
                "template_html": item.get("template_html", ""),
                "rendered_html": item.get("rendered_html", ""),
                "merge_data": item.get("merge_data", {}),
                "status": item.get("status", "Draft"),
                "signer_name": item.get("signer_name") or "",
                "candidate_note": item.get("candidate_note") or "",
                "created_at": item.get("created_at", ""),
                "updated_at": item.get("updated_at", ""),
                "sent_at": item.get("sent_at") or "",
                "responded_at": item.get("responded_at") or "",
            }
        )
    if docs:
        coll.insert_many(docs)
        _get_db()["counters"].update_one(
            {"_id": "offers"},
            {"$max": {"seq": max_id}},
            upsert=True,
        )


# ---------------------------------------------------------------------------
# Supabase readiness & migration
# ---------------------------------------------------------------------------

def _check_supabase_table() -> Tuple[bool, str]:
    try:
        resp = requests.get(
            _supabase_rest_url(),
            headers=_supabase_headers(),
            params={"select": "id", "limit": "1"},
            timeout=8,
        )
        if resp.status_code == 200:
            return True, ""
        return False, f"{resp.status_code}: {resp.text[:240]}"
    except Exception as exc:
        return False, str(exc)


def _migrate_existing_to_supabase_if_empty() -> None:
    """One-time copy of MongoDB / SQLite offers into Supabase when table is empty."""
    check = requests.get(
        _supabase_rest_url(),
        headers=_supabase_headers(),
        params={"select": "id", "limit": "1"},
        timeout=8,
    )
    if not check.ok or check.json():
        return

    source_offers: List[Dict[str, Any]] = []
    try:
        cursor = _get_collection().find().sort([("id", 1), ("_id", 1)])
        source_offers = [_doc_to_dict(d) for d in cursor]
    except Exception:
        source_offers = _read_sqlite_backup_rows()

    if not source_offers:
        return

    payload = [
        {
            "token": o["token"],
            "candidate_name": o.get("candidate_name", ""),
            "candidate_email": o.get("candidate_email", ""),
            "role_title": o.get("role_title", ""),
            "company_name": o.get("company_name", ""),
            "subject": o.get("subject", ""),
            "template_html": o.get("template_html", ""),
            "rendered_html": o.get("rendered_html", ""),
            "merge_data": o.get("merge_data") or {},
            "status": o.get("status", "Draft"),
            "signer_name": o.get("signer_name") or "",
            "candidate_note": o.get("candidate_note") or "",
            "created_at": o.get("created_at") or _now_iso(),
            "updated_at": o.get("updated_at") or _now_iso(),
            "sent_at": o.get("sent_at") or "",
            "responded_at": o.get("responded_at") or "",
        }
        for o in source_offers
        if o.get("token")
    ]
    if payload:
        requests.post(
            _supabase_rest_url(),
            headers=_supabase_headers("resolution=ignore-duplicates,return=minimal"),
            json=payload,
            timeout=12,
        )


def _use_supabase() -> bool:
    global _SUPABASE_TABLE_READY, _LAST_SB_CHECK_TS
    if not _supabase_configured():
        return False
    if _SUPABASE_TABLE_READY:
        return True
    now = time.monotonic()
    if now - _LAST_SB_CHECK_TS < 3.0:
        return False
    _LAST_SB_CHECK_TS = now
    ok, _ = _check_supabase_table()
    if ok:
        _SUPABASE_TABLE_READY = True
        try:
            _migrate_existing_to_supabase_if_empty()
        except Exception:
            pass
    return _SUPABASE_TABLE_READY


_OFFER_META_DEFAULTS: Dict[str, Any] = {
    "institution": "",
    "created_by": "",
    "created_by_role": "",
    "approved_by": "",
    "review_note": "",
    "expires_at": "",
    "is_revoked": False,
    "is_deleted": False,
    "deleted_at": "",
    "deleted_by": "",
    "version_no": 1,
}


def _normalize_offer(raw: Dict[str, Any]) -> Dict[str, Any]:
    data = dict(raw)
    if not isinstance(data.get("merge_data"), dict):
        data["merge_data"] = {}
    meta = data["merge_data"].get("__meta")
    meta_dict = meta if isinstance(meta, dict) else {}
    for key, default_val in _OFFER_META_DEFAULTS.items():
        if key not in data or data[key] in (None, ""):
            data[key] = meta_dict.get(key, default_val)
    if not data.get("institution"):
        data["institution"] = str(data["merge_data"].get("institution") or "").strip()
    data["is_revoked"] = bool(data.get("is_revoked"))
    data["is_deleted"] = bool(data.get("is_deleted"))
    data["version_no"] = int(data.get("version_no") or 1)
    return data


def _sb_normalize(row: Dict[str, Any]) -> Dict[str, Any]:
    return _normalize_offer(row)


def _sb_request(method: str, params: Optional[Dict[str, str]] = None, json_body: Any = None, prefer: str = "") -> Any:
    resp = requests.request(
        method,
        _supabase_rest_url(),
        headers=_supabase_headers(prefer),
        params=params,
        json=json_body,
        timeout=12,
    )
    if not resp.ok:
        raise RuntimeError(f"Supabase error ({resp.status_code}): {resp.text[:300]}")
    if not resp.text.strip():
        return None
    return resp.json()


# ---------------------------------------------------------------------------
# Public storage API
# ---------------------------------------------------------------------------

def init_db() -> None:
    global _SUPABASE_TABLE_READY, _LAST_SB_CHECK_TS
    if _supabase_configured():
        _LAST_SB_CHECK_TS = time.monotonic()
        ok, err = _check_supabase_table()
        if ok:
            _SUPABASE_TABLE_READY = True
            _migrate_existing_to_supabase_if_empty()
            return
        print(f"[storage] Supabase connected, waiting for table 'public.offers' ({err}). Using MongoDB fallback until created.")

    client = _get_client()
    client.admin.command("ping")
    coll = _get_collection()
    coll.create_index("token", unique=True)
    coll.create_index("id")
    _migrate_sqlite_to_mongo_if_empty()


def get_db_status() -> Dict[str, Any]:
    if _supabase_configured():
        url, _, table = _supabase_config()
        ok, err = _check_supabase_table()
        if ok:
            global _SUPABASE_TABLE_READY
            _SUPABASE_TABLE_READY = True
            rows = _sb_request("GET", params={"select": "id"}) or []
            return {
                "backend": "supabase",
                "connected": True,
                "table_ready": True,
                "url": url,
                "table": table,
                "offer_count": len(rows),
            }
        return {
            "backend": "supabase",
            "connected": True,
            "table_ready": False,
            "url": url,
            "table": table,
            "fallback": "mongodb",
            "error": err,
            "hint": "Run supabase_schema.sql in Supabase SQL Editor to activate public.offers.",
        }

    uri, db_name, coll_name = _mongo_config()
    try:
        _get_client().admin.command("ping")
        count = _get_collection().count_documents({})
        return {
            "backend": "mongodb",
            "connected": True,
            "uri": uri,
            "database": db_name,
            "collection": coll_name,
            "offer_count": count,
        }
    except Exception as exc:
        return {
            "backend": "mongodb",
            "connected": False,
            "uri": uri,
            "database": db_name,
            "collection": coll_name,
            "error": str(exc),
        }


_OFFER_SUMMARY_COLS = (
    "id,token,candidate_name,candidate_email,role_title,company_name,"
    "status,signer_name,candidate_note,created_at,updated_at,sent_at,responded_at,merge_data"
)


def list_offers(
    *,
    include_deleted: bool = False,
    only_deleted: bool = False,
    campus_scope: str = "",
    summary_only: bool = False,
) -> List[Dict[str, Any]]:
    if _use_supabase():
        cols = _OFFER_SUMMARY_COLS if summary_only else "*"
        rows = _sb_request("GET", params={"select": cols, "order": "id.desc"}) or []
        items = [_sb_normalize(r) for r in rows]
    else:
        proj = {"template_html": 0, "rendered_html": 0} if summary_only else None
        cursor = _get_collection().find({}, proj).sort([("id", DESCENDING), ("_id", DESCENDING)])
        items = [_doc_to_dict(doc) for doc in cursor]

    if only_deleted:
        items = [o for o in items if o.get("is_deleted")]
    elif not include_deleted:
        items = [o for o in items if not o.get("is_deleted")]

    scope = (campus_scope or "").strip().lower()
    if scope:
        items = [o for o in items if scope in (o.get("institution") or "").lower()]
    return items


def get_offer_by_token(token: str) -> Optional[Dict[str, Any]]:
    if _use_supabase():
        rows = _sb_request("GET", params={"select": "*", "token": f"eq.{token}", "limit": "1"}) or []
        return _sb_normalize(rows[0]) if rows else None

    doc = _get_collection().find_one({"token": token})
    return _doc_to_dict(doc) if doc else None


def get_offer_by_id(offer_id: Union[int, str]) -> Optional[Dict[str, Any]]:
    if _use_supabase():
        raw = str(offer_id).strip()
        if not raw.isdigit():
            return None
        rows = _sb_request("GET", params={"select": "*", "id": f"eq.{int(raw)}", "limit": "1"}) or []
        return _sb_normalize(rows[0]) if rows else None

    doc = _get_collection().find_one(_id_filter(offer_id))
    return _doc_to_dict(doc) if doc else None


def upsert_offer(
    *,
    offer_id: Optional[Union[int, str]],
    candidate_name: str,
    candidate_email: str,
    role_title: str,
    company_name: str,
    subject: str,
    template_html: str,
    rendered_html: str,
    merge_data: Dict[str, Any],
    status: str = "Draft",
    mark_sent: bool = False,
    actor: str = "",
    actor_role: str = "",
    meta_updates: Optional[Dict[str, Any]] = None,
    version_note: str = "",
) -> Dict[str, Any]:
    from vault_store import record_offer_version

    now = _now_iso()
    clean_merge = dict(merge_data or {})
    existing = get_offer_by_id(offer_id) if offer_id is not None and str(offer_id).strip() != "" else None

    # Enforce single active Draft edition (prevent duplicate "Jordan Taylor DRAFT" copies on save/reload)
    if not existing:
        target_email = (candidate_email or "").strip().lower()
        target_name = (candidate_name or "").strip().lower()
        is_draft_save = (status or "Draft").strip().lower() == "draft" and not mark_sent
        for cand_offer in list_offers():
            if cand_offer.get("is_deleted"):
                continue
            c_status = (cand_offer.get("status") or "").strip().lower()
            c_email = (cand_offer.get("candidate_email") or "").strip().lower()
            c_name = (cand_offer.get("candidate_name") or "").strip().lower()
            if c_status != "draft":
                continue
            if target_email and c_email == target_email:
                existing = cand_offer
                offer_id = cand_offer.get("id")
                break
            if is_draft_save and not target_email and (not c_email or c_name == target_name):
                existing = cand_offer
                offer_id = cand_offer.get("id")
                break

    prev_meta = (existing or {}).get("merge_data", {}).get("__meta")
    next_meta: Dict[str, Any] = dict(prev_meta if isinstance(prev_meta, dict) else {})
    if not existing:
        next_meta.setdefault("created_by", actor)
        next_meta.setdefault("created_by_role", actor_role)
        next_meta["version_no"] = 1
    else:
        next_meta["version_no"] = int(next_meta.get("version_no") or 1) + 1
    next_meta["institution"] = str(clean_merge.get("institution") or next_meta.get("institution") or "").strip()
    if meta_updates:
        next_meta.update(meta_updates)
    clean_merge["__meta"] = next_meta

    saved: Dict[str, Any]
    if _use_supabase():
        if offer_id is not None and str(offer_id).strip().isdigit() and existing:
            oid = int(str(offer_id).strip())
            final_sent_at = now if mark_sent else (existing.get("sent_at") or "")
            updated_rows = _sb_request(
                "PATCH",
                params={"id": f"eq.{oid}"},
                json_body={
                    "candidate_name": candidate_name,
                    "candidate_email": candidate_email,
                    "role_title": role_title,
                    "company_name": company_name,
                    "subject": subject,
                    "template_html": template_html,
                    "rendered_html": rendered_html,
                    "merge_data": clean_merge,
                    "status": status,
                    "updated_at": now,
                    "sent_at": final_sent_at,
                },
                prefer="return=representation",
            )
            saved = _sb_normalize(updated_rows[0])
        else:
            token = secrets.token_urlsafe(12)
            sent_at = now if mark_sent else ""
            inserted_rows = _sb_request(
                "POST",
                json_body={
                    "token": token,
                    "candidate_name": candidate_name,
                    "candidate_email": candidate_email,
                    "role_title": role_title,
                    "company_name": company_name,
                    "subject": subject,
                    "template_html": template_html,
                    "rendered_html": rendered_html,
                    "merge_data": clean_merge,
                    "status": status,
                    "signer_name": "",
                    "candidate_note": "",
                    "created_at": now,
                    "updated_at": now,
                    "sent_at": sent_at,
                    "responded_at": "",
                },
                prefer="return=representation",
            )
            saved = _sb_normalize(inserted_rows[0])
    else:
        coll = _get_collection()
        if offer_id is not None and str(offer_id).strip() != "" and existing:
            filt = _id_filter(offer_id)
            final_sent_at = now if mark_sent else (existing.get("sent_at") or "")
            coll.update_one(
                filt,
                {
                    "$set": {
                        "candidate_name": candidate_name,
                        "candidate_email": candidate_email,
                        "role_title": role_title,
                        "company_name": company_name,
                        "subject": subject,
                        "template_html": template_html,
                        "rendered_html": rendered_html,
                        "merge_data": clean_merge,
                        "status": status,
                        "updated_at": now,
                        "sent_at": final_sent_at,
                    }
                },
            )
            saved = get_offer_by_id(offer_id)  # type: ignore[assignment]
        else:
            new_id = _next_mongo_offer_id()
            token = secrets.token_urlsafe(12)
            sent_at = now if mark_sent else ""
            doc = {
                "id": new_id,
                "token": token,
                "candidate_name": candidate_name,
                "candidate_email": candidate_email,
                "role_title": role_title,
                "company_name": company_name,
                "subject": subject,
                "template_html": template_html,
                "rendered_html": rendered_html,
                "merge_data": clean_merge,
                "status": status,
                "signer_name": "",
                "candidate_note": "",
                "created_at": now,
                "updated_at": now,
                "sent_at": sent_at,
                "responded_at": "",
            }
            coll.insert_one(doc)
            saved = _doc_to_dict(doc)

    try:
        record_offer_version(
            offer_id=saved.get("id"),
            offer_token=saved.get("token", ""),
            version_no=int(next_meta.get("version_no") or 1),
            status_snapshot=status,
            template_html=template_html,
            rendered_html=rendered_html,
            merge_data=clean_merge,
            edited_by=actor or "system",
            note=version_note or f"Saved ({status})",
        )
    except Exception:
        pass
    return saved


def record_candidate_response(
    token: str,
    decision: str,
    signer_name: str,
    note: str = "",
) -> Optional[Dict[str, Any]]:
    now = _now_iso()
    status = "Accepted" if decision == "accept" else "Declined"

    if _use_supabase():
        rows = _sb_request(
            "PATCH",
            params={"token": f"eq.{token}"},
            json_body={
                "status": status,
                "signer_name": signer_name,
                "candidate_note": note,
                "responded_at": now,
                "updated_at": now,
            },
            prefer="return=representation",
        )
        return _sb_normalize(rows[0]) if rows else None

    _get_collection().update_one(
        {"token": token},
        {
            "$set": {
                "status": status,
                "signer_name": signer_name,
                "candidate_note": note,
                "responded_at": now,
                "updated_at": now,
            }
        },
    )
    return get_offer_by_token(token)


def delete_offer(offer_id: Union[int, str]) -> bool:
    if _use_supabase():
        raw = str(offer_id).strip()
        if not raw.isdigit():
            return False
        deleted = _sb_request(
            "DELETE",
            params={"id": f"eq.{int(raw)}"},
            prefer="return=representation",
        )
        return bool(deleted)

    result = _get_collection().delete_one(_id_filter(offer_id))
    return result.deleted_count > 0


def log_dispatch(
    *,
    offer_id: Optional[Union[int, str]],
    batch_id: str,
    recipient_email: str,
    cc_emails: str,
    subject: str,
    attachment_name: str,
    delivery_status: str,
    error_message: str = "",
) -> None:
    """Persist SMTP delivery audit records to Supabase dispatch_logs when available."""
    if not _use_supabase():
        return
    oid = int(str(offer_id)) if offer_id is not None and str(offer_id).isdigit() else None
    try:
        requests.post(
            _supabase_rest_url("dispatch_logs"),
            headers=_supabase_headers("return=minimal"),
            json={
                "offer_id": oid,
                "batch_id": batch_id,
                "recipient_email": recipient_email,
                "cc_emails": cc_emails,
                "subject": subject,
                "attachment_name": attachment_name,
                "delivery_status": delivery_status,
                "error_message": (error_message or "")[:500],
            },
            timeout=8,
        )
    except Exception:
        pass


def list_dispatch_logs(limit: int = 30) -> List[Dict[str, Any]]:
    if not _use_supabase():
        return []
    try:
        resp = requests.get(
            _supabase_rest_url("dispatch_logs"),
            headers=_supabase_headers(),
            params={"select": "*", "order": "id.desc", "limit": str(limit)},
            timeout=8,
        )
        return resp.json() if resp.ok else []
    except Exception:
        return []


def _format_bytes_label(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.2f} MB"


def _mask_secret_endpoint(value: str) -> str:
    if not value:
        return "••••••••"
    if "://" in value:
        scheme, rest = value.split("://", 1)
        host_preview = rest.split("/", 1)[0][:6]
        return f"{scheme}://{host_preview}••••••••"
    return value[:4] + "••••••••"


def get_db_vault_summary() -> Dict[str, Any]:
    """Compute storage metrics, memory footprint, and masked endpoint metadata."""
    status_info = get_db_status()
    offers = list_offers()
    logs = list_dispatch_logs(limit=250)

    offers_bytes = len(json.dumps(offers, ensure_ascii=False, default=str).encode("utf-8"))
    logs_bytes = len(json.dumps(logs, ensure_ascii=False, default=str).encode("utf-8"))
    total_bytes = offers_bytes + logs_bytes
    sqlite_bytes = os.path.getsize(SQLITE_BACKUP_PATH) if os.path.exists(SQLITE_BACKUP_PATH) else 0

    status_counts = {"Draft": 0, "Sent": 0, "Accepted": 0, "Declined": 0}
    for offer in offers:
        st = offer.get("status") or "Draft"
        status_counts[st] = status_counts.get(st, 0) + 1

    raw_target = status_info.get("url") or status_info.get("uri") or ""
    backend_name = "Supabase PostgreSQL" if status_info.get("backend") == "supabase" else "MongoDB"

    return {
        "backend": status_info.get("backend", "unknown"),
        "backend_label": backend_name,
        "connected": bool(status_info.get("connected")),
        "table_ready": status_info.get("table_ready"),
        "table_or_collection": status_info.get("table") or status_info.get("collection") or "offers",
        "masked_endpoint": _mask_secret_endpoint(raw_target),
        "secret_endpoint": raw_target,
        "offer_count": len(offers),
        "dispatch_log_count": len(logs),
        "status_counts": status_counts,
        "offers_bytes": offers_bytes,
        "logs_bytes": logs_bytes,
        "sqlite_bytes": sqlite_bytes,
        "total_bytes": total_bytes,
        "memory_label": _format_bytes_label(total_bytes),
        "offers_memory_label": _format_bytes_label(offers_bytes),
        "logs_memory_label": _format_bytes_label(logs_bytes),
        "sqlite_memory_label": _format_bytes_label(sqlite_bytes),
        "avg_offer_kb": round((offers_bytes / 1024) / max(1, len(offers)), 1),
    }


VALID_OFFER_STATUSES = (
    "Draft",
    "Pending Approval",
    "Needs Revision",
    "Approved",
    "Sent",
    "Accepted",
    "Declined",
    "Revoked",
)


def update_offer_status(offer_id: Union[int, str], new_status: str) -> Optional[Dict[str, Any]]:
    """Update the status of an offer record cleanly across Supabase or MongoDB."""
    clean_status = new_status if new_status in VALID_OFFER_STATUSES else "Draft"
    now = _now_iso()

    if _use_supabase():
        raw = str(offer_id).strip()
        if not raw.isdigit():
            return None
        payload: Dict[str, Any] = {"status": clean_status, "updated_at": now}
        if clean_status == "Sent":
            payload["sent_at"] = now
        rows = _sb_request(
            "PATCH",
            params={"id": f"eq.{int(raw)}"},
            json_body=payload,
            prefer="return=representation",
        )
        return _sb_normalize(rows[0]) if rows else None

    updates: Dict[str, Any] = {"status": clean_status, "updated_at": now}
    if clean_status == "Sent":
        updates["sent_at"] = now
    doc = _get_collection().find_one_and_update(
        _id_filter(offer_id),
        {"$set": updates},
        return_document=ReturnDocument.AFTER,
    )
    return _doc_to_dict(doc) if doc else None


def update_offer_meta(
    offer_id: Union[int, str],
    meta_updates: Dict[str, Any],
    new_status: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Update workflow metadata stored in merge_data.__meta plus optional status."""
    existing = get_offer_by_id(offer_id)
    if not existing:
        return None
    clean_merge = dict(existing.get("merge_data") or {})
    meta = dict(clean_merge.get("__meta") or {})
    meta.update(meta_updates)
    clean_merge["__meta"] = meta
    now = _now_iso()
    target_status = new_status if new_status in VALID_OFFER_STATUSES else existing.get("status", "Draft")

    if _use_supabase():
        raw = str(offer_id).strip()
        if not raw.isdigit():
            return None
        rows = _sb_request(
            "PATCH",
            params={"id": f"eq.{int(raw)}"},
            json_body={"merge_data": clean_merge, "status": target_status, "updated_at": now},
            prefer="return=representation",
        )
        return _sb_normalize(rows[0]) if rows else None

    _get_collection().update_one(
        _id_filter(offer_id),
        {"$set": {"merge_data": clean_merge, "status": target_status, "updated_at": now}},
    )
    return get_offer_by_id(offer_id)


def soft_delete_offer(offer_id: Union[int, str], actor: str = "") -> Optional[Dict[str, Any]]:
    """Move offer to Recycle Bin (soft delete) for 30-day recovery."""
    return update_offer_meta(
        offer_id,
        {"is_deleted": True, "deleted_at": _now_iso(), "deleted_by": actor},
    )


def restore_offer(offer_id: Union[int, str]) -> Optional[Dict[str, Any]]:
    """Restore an offer from Recycle Bin."""
    return update_offer_meta(
        offer_id,
        {"is_deleted": False, "deleted_at": "", "deleted_by": ""},
    )


def submit_offer_for_approval(offer_id: Union[int, str], actor: str = "") -> Optional[Dict[str, Any]]:
    return update_offer_meta(
        offer_id,
        {"submitted_by": actor, "submitted_at": _now_iso(), "review_note": ""},
        new_status="Pending Approval",
    )


def review_offer(offer_id: Union[int, str], decision: str, reviewer: str, note: str = "") -> Optional[Dict[str, Any]]:
    clean = "Approved" if decision == "approve" else "Needs Revision"
    meta = {"reviewed_by": reviewer, "reviewed_at": _now_iso(), "review_note": note.strip()}
    if clean == "Approved":
        meta["approved_by"] = reviewer
    return update_offer_meta(offer_id, meta, new_status=clean)


def update_offer_link_settings(
    offer_id: Union[int, str],
    *,
    expires_at: Optional[str] = None,
    is_revoked: Optional[bool] = None,
) -> Optional[Dict[str, Any]]:
    updates: Dict[str, Any] = {}
    new_status = None
    if expires_at is not None:
        updates["expires_at"] = expires_at.strip()
    if is_revoked is not None:
        updates["is_revoked"] = bool(is_revoked)
        if is_revoked:
            new_status = "Revoked"
    return update_offer_meta(offer_id, updates, new_status=new_status)


def clone_offer(offer_id: Union[int, str], actor: str = "", actor_role: str = "") -> Optional[Dict[str, Any]]:
    src = get_offer_by_id(offer_id)
    if not src:
        return None
    merge = dict(src.get("merge_data") or {})
    merge.pop("__meta", None)
    return upsert_offer(
        offer_id=None,
        candidate_name=f"{src.get('candidate_name', 'Candidate')} (Copy)",
        candidate_email=src.get("candidate_email", ""),
        role_title=src.get("role_title", ""),
        company_name=src.get("company_name", ""),
        subject=src.get("subject", ""),
        template_html=src.get("template_html", ""),
        rendered_html=src.get("rendered_html", ""),
        merge_data=merge,
        status="Draft",
        mark_sent=False,
        actor=actor,
        actor_role=actor_role,
        version_note=f"Cloned from offer #{src.get('id')}",
    )


def import_offers_bulk(records: List[Dict[str, Any]]) -> Dict[str, int]:
    """Import backup JSON offers or flat CSV/Excel candidate rows into storage."""
    imported = 0
    skipped = 0
    for rec in records:
        if not isinstance(rec, dict):
            skipped += 1
            continue
        merge_data = rec.get("merge_data") if isinstance(rec.get("merge_data"), dict) else {}
        cand_name = str(
            rec.get("candidate_name")
            or merge_data.get("candidate_name")
            or rec.get("Candidate Name")
            or rec.get("name")
            or ""
        ).strip()
        cand_email = str(
            rec.get("candidate_email")
            or merge_data.get("candidate_email")
            or rec.get("Candidate Email")
            or rec.get("email")
            or ""
        ).strip()
        if not cand_name and not cand_email:
            skipped += 1
            continue

        role_title = str(rec.get("role_title") or merge_data.get("role_title") or rec.get("Role") or "Campus Ambassador").strip()
        company_name = str(rec.get("company_name") or merge_data.get("company_name") or rec.get("Company") or "HackerRank").strip()
        if not merge_data:
            merge_data = {
                "candidate_name": cand_name or "Candidate",
                "greeting_name": cand_name.split()[0] if cand_name else "Candidate",
                "candidate_email": cand_email,
                "role_title": role_title,
                "company_name": company_name,
                "institution": str(rec.get("institution") or rec.get("Institution") or "").strip(),
            }
        template_html = str(rec.get("template_html") or "")
        rendered_html = str(rec.get("rendered_html") or template_html)
        status = str(rec.get("status") or "Draft").strip()
        if status not in ("Draft", "Sent", "Accepted", "Declined"):
            status = "Draft"

        upsert_offer(
            offer_id=None,
            candidate_name=cand_name or "Candidate",
            candidate_email=cand_email,
            role_title=role_title,
            company_name=company_name,
            subject=str(rec.get("subject") or f"Offer Letter - {company_name} {role_title}").strip(),
            template_html=template_html,
            rendered_html=rendered_html,
            merge_data=merge_data,
            status=status,
            mark_sent=(status == "Sent"),
        )
        imported += 1
    return {"imported": imported, "skipped": skipped}


def purge_drafts() -> int:
    """Delete all offers currently marked as Draft."""
    if _use_supabase():
        deleted = _sb_request(
            "DELETE",
            params={"status": "eq.Draft"},
            prefer="return=representation",
        )
        return len(deleted or [])
    result = _get_collection().delete_many({"status": "Draft"})
    return int(result.deleted_count)


def clear_dispatch_logs() -> int:
    """Delete stored dispatch delivery logs (Supabase dispatch_logs)."""
    if not _use_supabase():
        return 0
    try:
        resp = requests.delete(
            _supabase_rest_url("dispatch_logs"),
            headers=_supabase_headers("return=representation"),
            params={"id": "gt.0"},
            timeout=10,
        )
        if resp.ok and resp.text.strip():
            return len(resp.json() or [])
    except Exception:
        pass
    return 0
