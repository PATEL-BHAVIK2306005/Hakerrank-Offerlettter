"""File-backed DOCX document & version-history store for ONLYOFFICE Docs Studio.

Rules enforced:
- Strict .docx validation (rejects legacy .doc and non-DOCX/corrupt files clearly).
- 20 MB maximum upload size per .docx file.
- Immutable version files on disk (v1.docx, v2.docx, ...) with restore support.
- Brand-new document.key generated on EVERY saved version (required by ONLYOFFICE Docs API).
- Signed, expiring HS256 JWT tokens for file fetch URLs.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import jwt

DOCS_MAX_BYTES = 20 * 1024 * 1024  # 20 MB
DOCS_MAX_UNCOMPRESSED_BYTES = 100 * 1024 * 1024  # 100 MB zip-bomb guard
_LOCK = threading.RLock()


def get_storage_dir() -> Path:
    raw = os.getenv("DOCS_STORAGE_DIR", "").strip()
    if raw:
        base = Path(raw)
    elif os.getenv("VERCEL") or os.getenv("VERCEL_ENV"):
        base = Path("/tmp") / "offer-studio-docs"
    else:
        base = Path(__file__).resolve().parent / "data" / "docs"
    try:
        base.mkdir(parents=True, exist_ok=True)
        (base / "files").mkdir(parents=True, exist_ok=True)
        return base
    except OSError:
        fallback = Path("/tmp") / "offer-studio-docs"
        fallback.mkdir(parents=True, exist_ok=True)
        (fallback / "files").mkdir(parents=True, exist_ok=True)
        return fallback


def _index_path() -> Path:
    return get_storage_dir() / "index.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def _new_doc_key(doc_id: str, version: int) -> str:
    # ONLYOFFICE requires unique keys <= 128 chars; rotate on every saved version.
    clean_id = re.sub(r"[^a-zA-Z0-9_-]", "", doc_id)[:40]
    return f"{clean_id}-v{version}-{secrets.token_hex(6)}"


def _safe_filename(name: str, fallback: str = "document.docx") -> str:
    base = os.path.basename((name or "").strip())
    if not base:
        base = fallback
    stem, ext = os.path.splitext(base)
    stem = re.sub(r"[^a-zA-Z0-9._ -]+", "_", stem).strip(" ._") or "document"
    return f"{stem[:90]}.docx"


def validate_docx_upload(filename: str, raw: bytes) -> None:
    """Strictly validate that upload is a real OOXML .docx within the 20 MB limit."""
    fname = (filename or "").strip()
    ext = os.path.splitext(fname)[1].lower()
    if ext == ".doc":
        raise ValueError(
            "Legacy .doc (Word 97-2003) files are not supported. "
            "Open the file in Microsoft Word -> Save As -> Word Document (.docx), then upload again."
        )
    if ext != ".docx":
        raise ValueError(
            f"Unsupported file type '{ext or 'unknown'}'. Only Microsoft Word .docx files are accepted."
        )
    if not raw:
        raise ValueError("Uploaded .docx file is empty.")
    if len(raw) > DOCS_MAX_BYTES:
        mb = len(raw) / (1024 * 1024)
        raise ValueError(f"File size ({mb:.1f} MB) exceeds the 20 MB upload limit.")
    if not raw.startswith(b"PK"):
        raise ValueError("This file is not a valid .docx archive (invalid header).")
    try:
        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            names = set(zf.namelist())
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise ValueError("Archive is missing required Word OOXML parts ([Content_Types].xml / word/document.xml).")
            total_uncompressed = sum(info.file_size for info in zf.infolist())
            if total_uncompressed > DOCS_MAX_UNCOMPRESSED_BYTES:
                raise ValueError("Compressed .docx expands beyond the 100 MB safety limit.")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"Corrupted or invalid .docx file: {exc}") from exc


_SB_INDEX_KEY = "superdoc_files_index_v1"


def _cloud_sync_enabled() -> bool:
    # Keep pytest isolated whenever DOCS_STORAGE_DIR points to a custom temp folder
    if os.getenv("PYTEST_CURRENT_TEST"):
        return False
    try:
        from vault_store import _sb_table_ready
        return bool(_sb_table_ready("studio_settings"))
    except Exception:
        return False


def _cloud_load_index() -> Optional[Dict[str, Any]]:
    if not _cloud_sync_enabled():
        return None
    try:
        from vault_store import _invalidate_aux_cache, get_setting
        _invalidate_aux_cache("studio_settings")
        raw = get_setting(_SB_INDEX_KEY, "")
        if not raw:
            return None
        data = json.loads(raw)
        if isinstance(data, dict) and isinstance(data.get("docs"), dict):
            return data
    except Exception:
        pass
    return None


def _cloud_save_index(data: Dict[str, Any]) -> None:
    if not _cloud_sync_enabled():
        return
    try:
        from vault_store import set_setting
        set_setting(_SB_INDEX_KEY, json.dumps(data, ensure_ascii=False), actor="superdoc")
    except Exception:
        pass


def _cloud_save_version_bytes(doc_id: str, version: int, raw_bytes: bytes) -> None:
    if not _cloud_sync_enabled():
        return
    # Safe cap (~5 MB binary ≈ 6.7 MB base64) for studio_settings row
    if len(raw_bytes) > 5 * 1024 * 1024:
        return
    try:
        from vault_store import set_setting
        set_setting(
            f"superdoc_bin::{doc_id}::v{int(version)}",
            base64.b64encode(raw_bytes).decode("ascii"),
            actor="superdoc",
        )
    except Exception:
        pass


def _cloud_load_version_bytes(doc_id: str, version: int) -> Optional[bytes]:
    if not _cloud_sync_enabled():
        return None
    try:
        from vault_store import _invalidate_aux_cache, get_setting
        _invalidate_aux_cache("studio_settings")
        b64 = get_setting(f"superdoc_bin::{doc_id}::v{int(version)}", "")
        if not b64:
            return None
        return base64.b64decode(b64)
    except Exception:
        return None


def _load_index() -> Dict[str, Any]:
    cloud = _cloud_load_index()
    if cloud is not None:
        return cloud
    path = _index_path()
    if not path.is_file():
        return {"docs": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("docs"), dict):
            return data
    except Exception:
        pass
    return {"docs": {}}


def _save_index(data: Dict[str, Any]) -> None:
    path = _index_path()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    _cloud_save_index(data)


def _doc_dir(doc_id: str) -> Path:
    clean = re.sub(r"[^a-zA-Z0-9_-]", "", doc_id)
    if not clean:
        raise ValueError("Invalid document ID.")
    p = get_storage_dir() / "files" / clean
    p.mkdir(parents=True, exist_ok=True)
    return p


def _version_file_path(doc_id: str, version: int) -> Path:
    return _doc_dir(doc_id) / f"v{int(version)}.docx"


def create_doc(
    *,
    title: str,
    raw_bytes: bytes,
    filename: str = "",
    kind: str = "document",
    letterhead_id: str = "",
    created_by: str = "",
    note: str = "Initial upload",
) -> Dict[str, Any]:
    raw_name = (filename or f"{title}.docx").strip()
    validate_docx_upload(raw_name, raw_bytes)
    safe_name = _safe_filename(raw_name)
    doc_kind = kind if kind in ("document", "letterhead", "generated") else "document"
    prefix = "lh" if doc_kind == "letterhead" else ("gen" if doc_kind == "generated" else "doc")
    doc_id = f"{prefix}-{secrets.token_hex(4)}"
    now = _now_iso()
    version = 1
    doc_key = _new_doc_key(doc_id, version)
    sha = hashlib.sha256(raw_bytes).hexdigest()

    with _LOCK:
        _version_file_path(doc_id, version).write_bytes(raw_bytes)
        _cloud_save_version_bytes(doc_id, version, raw_bytes)
        rec: Dict[str, Any] = {
            "id": doc_id,
            "title": (title or os.path.splitext(safe_name)[0]).strip()[:120],
            "kind": doc_kind,
            "filename": safe_name,
            "size_bytes": len(raw_bytes),
            "current_version": version,
            "doc_key": doc_key,
            "letterhead_id": letterhead_id or "",
            "created_by": created_by or "",
            "created_at": now,
            "updated_at": now,
            "versions": [
                {
                    "version": version,
                    "size_bytes": len(raw_bytes),
                    "doc_key": doc_key,
                    "sha256": sha,
                    "note": note,
                    "saved_by": created_by or "",
                    "saved_at": now,
                }
            ],
        }
        idx = _load_index()
        idx["docs"][doc_id] = rec
        _save_index(idx)
        return dict(rec)


def list_docs(kind: str = "") -> List[Dict[str, Any]]:
    with _LOCK:
        idx = _load_index()
        rows = list(idx["docs"].values())
    if kind:
        rows = [r for r in rows if r.get("kind") == kind]
    rows.sort(key=lambda r: r.get("updated_at") or "", reverse=True)
    return rows


def get_doc(doc_id: str) -> Optional[Dict[str, Any]]:
    with _LOCK:
        idx = _load_index()
        rec = idx["docs"].get(doc_id)
        return dict(rec) if rec else None


def get_doc_bytes(doc_id: str, version: Optional[int] = None) -> Tuple[bytes, Dict[str, Any], int]:
    rec = get_doc(doc_id)
    if not rec:
        raise FileNotFoundError("Document not found.")
    ver = int(version) if version is not None else int(rec.get("current_version") or 1)
    path = _version_file_path(doc_id, ver)
    if path.is_file():
        return path.read_bytes(), rec, ver
    cloud_bytes = _cloud_load_version_bytes(doc_id, ver)
    if cloud_bytes is not None:
        try:
            path.write_bytes(cloud_bytes)
        except OSError:
            pass
        return cloud_bytes, rec, ver
    raise FileNotFoundError(f"Version v{ver} file not found on disk or cloud storage.")


def save_new_version(
    doc_id: str,
    raw_bytes: bytes,
    *,
    note: str = "Saved from ONLYOFFICE editor",
    saved_by: str = "",
) -> Dict[str, Any]:
    with _LOCK:
        idx = _load_index()
        rec = idx["docs"].get(doc_id)
        if not rec:
            raise FileNotFoundError("Document not found.")
        validate_docx_upload(rec.get("filename") or "document.docx", raw_bytes)
        new_ver = int(rec.get("current_version") or 0) + 1
        new_key = _new_doc_key(doc_id, new_ver)
        now = _now_iso()
        sha = hashlib.sha256(raw_bytes).hexdigest()
        _version_file_path(doc_id, new_ver).write_bytes(raw_bytes)
        _cloud_save_version_bytes(doc_id, new_ver, raw_bytes)

        rec["current_version"] = new_ver
        rec["doc_key"] = new_key
        rec["size_bytes"] = len(raw_bytes)
        rec["updated_at"] = now
        versions = list(rec.get("versions") or [])
        versions.append(
            {
                "version": new_ver,
                "size_bytes": len(raw_bytes),
                "doc_key": new_key,
                "sha256": sha,
                "note": note,
                "saved_by": saved_by or "",
                "saved_at": now,
            }
        )
        rec["versions"] = versions
        idx["docs"][doc_id] = rec
        _save_index(idx)
        return dict(rec)


def restore_version(doc_id: str, version: int, *, actor: str = "") -> Dict[str, Any]:
    raw, _, ver = get_doc_bytes(doc_id, version=version)
    return save_new_version(
        doc_id,
        raw,
        note=f"Restored from v{ver}",
        saved_by=actor,
    )


def rename_doc(doc_id: str, new_title: str) -> Dict[str, Any]:
    clean = (new_title or "").strip()[:120]
    if not clean:
        raise ValueError("Title cannot be empty.")
    with _LOCK:
        idx = _load_index()
        rec = idx["docs"].get(doc_id)
        if not rec:
            raise FileNotFoundError("Document not found.")
        rec["title"] = clean
        rec["filename"] = _safe_filename(clean)
        rec["updated_at"] = _now_iso()
        idx["docs"][doc_id] = rec
        _save_index(idx)
        return dict(rec)


def duplicate_doc(doc_id: str, *, new_title: str = "", actor: str = "") -> Dict[str, Any]:
    raw, rec, _ = get_doc_bytes(doc_id)
    title = (new_title or f"{rec.get('title', 'Document')} (Copy)").strip()
    return create_doc(
        title=title,
        raw_bytes=raw,
        filename=_safe_filename(title),
        kind=rec.get("kind") or "document",
        letterhead_id=rec.get("letterhead_id") or "",
        created_by=actor,
        note=f"Duplicated from {rec.get('id')}",
    )


def delete_doc(doc_id: str) -> bool:
    with _LOCK:
        idx = _load_index()
        if doc_id not in idx["docs"]:
            return False
        idx["docs"].pop(doc_id, None)
        _save_index(idx)
    folder = get_storage_dir() / "files" / re.sub(r"[^a-zA-Z0-9_-]", "", doc_id)
    if folder.is_dir():
        shutil.rmtree(folder, ignore_errors=True)
    return True


def sign_file_token(
    doc_id: str,
    version: int,
    secret: str,
    *,
    purpose: str = "onlyoffice_fetch",
    ttl_seconds: int = 900,
) -> str:
    now = int(time.time())
    payload = {
        "doc_id": doc_id,
        "ver": int(version),
        "purpose": purpose,
        "iat": now,
        "exp": now + max(60, int(ttl_seconds)),
    }
    return jwt.encode(payload, secret, algorithm="HS256")


def verify_file_token(token: str, secret: str, *, expected_purpose: str = "onlyoffice_fetch") -> Dict[str, Any]:
    data = jwt.decode(token, secret, algorithms=["HS256"])
    if expected_purpose and data.get("purpose") != expected_purpose:
        raise jwt.InvalidTokenError("Token purpose mismatch.")
    return data


def list_xml_parts_summary(raw_bytes: bytes) -> Dict[str, int]:
    """Return sizes of key OOXML parts for inspection & acceptance testing."""
    with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
        out: Dict[str, int] = {}
        for name in sorted(zf.namelist()):
            if name.startswith("word/") and name.endswith(".xml"):
                out[name] = len(zf.read(name))
        return out
