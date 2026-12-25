# Native ONLYOFFICE DOCX Studio — Windows Run Guide

This studio embeds self-hosted **ONLYOFFICE Docs Community Edition** (Docker) directly inside the existing Flask app so `.docx` files are edited natively — **never converted to HTML and back**.

## 1. Prerequisites (Windows)
1. **Python 3.11+** with dependencies installed:
   ```powershell
   pip install -r requirements.txt
   ```
2. **Docker Desktop for Windows** (required only for the embedded ONLYOFFICE editor & ONLYOFFICE PDF conversion; the rest of the app works even when Docker is stopped).

## 2. Configure `.env`
Copy `.env.example` values into your existing `.env` (never commit `.env`):

```env
ONLYOFFICE_JWT_SECRET=<paste-strong-random-hex-secret>
ONLYOFFICE_URL=http://127.0.0.1:8082
ONLYOFFICE_INTERNAL_URL=http://127.0.0.1:8082
FLASK_INTERNAL_URL=http://host.docker.internal:5000
DOCS_STORAGE_DIR=data/docs
```

Generate a strong JWT secret:
```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

## 3. Start ONLYOFFICE Docs (Docker)
Bound strictly to `127.0.0.1:8082` (not exposed to the public internet) with JWT enabled and `allowPrivateIPAddress: true` mounted via `onlyoffice/local-production-linux.json`:

```powershell
docker compose up -d
```

Verify ONLYOFFICE is ready:
```powershell
curl http://127.0.0.1:8082/healthcheck
# Expected: true
```

## 4. Start Offer Letter Studio (Waitress on Windows)
```powershell
waitress-serve --host=127.0.0.1 --port=5000 app:app
```
Open: `http://127.0.0.1:5000/docs`

## 5. Run Automated Tests
```powershell
pytest tests/test_docs_onlyoffice.py -v
```

## 6. Key Guarantees & Security
- **Upload Limit**: **20 MB** per `.docx` file. Legacy `.doc` and non-DOCX/corrupt files are rejected with a clear message.
- **No Public Exposure**: Both Waitress (`127.0.0.1:5000`) and ONLYOFFICE (`127.0.0.1:8082`) bind to localhost only.
- **JWT Everywhere**: Every ONLYOFFICE config, save callback (`status: 2` & `status: 6`), conversion request (`POST /converter`), and file fetch URL is HS256 JWT-signed and expiring.
- **Version History**: Every save writes an immutable `vN.docx` with a **new `document.key`**.
- **Engine 1 Preserved**: Existing HTML/PDF offer letters continue working unchanged alongside the new native DOCX studio.

## 7. Live Container Acceptance Checklist (run after Docker Desktop is installed)
1. Upload a `.docx` containing a logo header, page-number footer, table, and custom font.
2. Edit one word in ONLYOFFICE, wait for save/close (or Force Save), and reopen: header, footer, logo, and layout stay intact.
3. Verify `{{tags}}` inside headers, footers, tables, and body are replaced via `Generate Offer Letter`.
4. Export PDF via ONLYOFFICE and confirm page count & layout match the editor.
5. Link the generated doc ID to an Offer and confirm Portal download + email attachment match.
