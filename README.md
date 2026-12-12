# HackerRank OfferLetter Studio

Enterprise-grade **Python + Flask** platform for drafting offer letters in a live Word-style studio, enforcing role-based approvals and locked legal clauses, exporting crisp 2048px 4K-grade `.pdf` (with automatic draft watermarks) and `.docx` files, dispatching bulk Excel/CSV email campaigns over SMTP, and managing candidate acceptance via a verified offer portal.

---

## Key Capabilities

### 1. Live Word Studio & 4K PDF Export
- **Compact Section-Wise Ribbon:** `Format`, `Layout`, and `Insert` sections with minimize toggle, 10 font color swatches + custom color picker, blue clickable hyperlinks, tables, dividers, signature blocks, and click-to-resize/align logos.
- **Locked Legal & Compensation Clauses:** `data-locked="true"` blocks remain read-only for authors/Advocates (enforced both in editor UI and server-side HTML verification) and editable only by `Legal Reviewer`, `Campus-Crew-Admin`, `Admin`, or `Super Admin`.
- **2048px 4K PDF & Watermarking:** Lossless image upsampling (`>=2048px`), vector bullet rendering on Linux/Vercel, clickable blue URLs, and automatic `NOT APPROVED` watermarks on unapproved drafts (`Draft`, `Pending Approval`, `Needs Revision`).

### 2. Dynamic Permission RBAC & Governance Portal (`Enter Portal`)
No hardcoded role walls — permissions are stored dynamically per role in `studio_roles` and editable by `Super Admin`:
- **Super Admin (Owner):** Full system governance, custom role builder, Master Key rotation, IP allowlist, Vault purge.
- **Admin:** Team user provisioning, password/activation approvals, offer approvals, Database Vault, dispatch & audit logs.
- **Campus-Crew-Admin:** Campaign operations, approvals, bulk Excel dispatch, cloud templates, analytics.
- **Advocate (Document Adder):** Draft creation, `.docx` import, **Add Document** drawer, and submission for approval (locked clauses protected; cannot send or open Vault).
- **Campus Coordinator:** Institution-scoped candidate & offer visibility.
- **HR Recruiter:** Single & bulk dispatch of **Approved** offers.
- **Legal / Compliance Reviewer:** Locked clause edits, approvals/revisions, template version locking.
- **Template Designer:** Cloud template creation, styling, import/export without candidate PII access.
- **Finance / Payroll Viewer:** Accepted offer compensation overview & Payroll CSV export.
- **Support Agent & Auditor / Viewer:** Portal link expiry/revocation/resend, funnel analytics, and security audit trail.

### 3. Security, 2FA, Activation & Forgot-Password Workflows
- **Mandatory 2FA for Admin & Super Admin:** Pure-Python RFC-6238 Authenticator (`TOTP`) + Official HackerRank-letterhead Email OTP fallback, with optional **180-day Remember Device** cookie (`hr_trusted_2fa`).
- **Rate Limiting & Session Hygiene:** Failed-attempt lockout (`5` failures → `15` min), configurable idle timeout, active sessions monitor, and **Sign Out All Devices**.
- **Admin-Gated Access & Password Reset:** Public `/request-access` (Account Activation) and `/forgot-password` (strictly checks database user existence before alerting Admin) with one-time 48h permanent password setup links (`/set-password/<token>`) or Admin-dispatched temporary passwords (`/change-password`).
- **Full Governance Audit (`audit_events`) & 30-Day Recycle Bin:** Soft delete + restore before permanent Vault purge.

### 4. Multi-Provider SMTP & Public Verification Portal
- **3 Independent SMTP Profiles:** Google / Gmail (default), Microsoft 365 / Outlook, and Custom SMTP with pre-send connection test and RFC-5322 delivery audit (`dispatch_logs`).
- **Candidate Portal & Verification:** `/offer/<token>` for digital accept/decline + downloads, and `/verify/<token>` for public authenticity verification.

---

## Environment Configuration

Copy `.env.example` to `.env` (or configure in Vercel / Render / Docker Environment Variables):

| Variable | Required | Description |
| :--- | :---: | :--- |
| `APP_ADMIN_USER` | Yes | Initial Super Admin User ID (defaults to `admin`) |
| `APP_ADMIN_PASSWORD` *(or `APP_ADMIN_PASSWORD_HASH`)* | Yes | Initial Super Admin password or scrypt hash |
| `DATABASE_MASTER_KEY` *(or `DATABASE_MASTER_KEY_HASH`)* | Yes | Private Master Key required to unlock Database Vault |
| `FLASK_SECRET_KEY` | Yes (prod) | Strong random hex secret for signed Flask sessions & 180d cookies |
| `VAULT_IP_ALLOWLIST` | Optional | Comma-separated IP/CIDR allowlist for Database Vault access |
| `SUPABASE_URL` / `SUPABASE_SECRET_KEY` | Optional | Primary PostgreSQL storage via Supabase REST API |
| `MONGODB_URI` / `MONGODB_DB` | Optional | Fallback/local MongoDB storage |
| `SMTP_HOST` / `SMTP_PORT` / `SMTP_USER` / `SMTP_PASSWORD` | Optional | Server-level default SMTP credentials for OTPs & offer emails |

> **Never commit `.env`, `.db` backups, or SQL data exports.** They are excluded by `.gitignore`.

---

## Local Setup & Database Schema

```bash
pip install -r requirements.txt
cp .env.example .env
# Edit .env with APP_ADMIN_USER, APP_ADMIN_PASSWORD, DATABASE_MASTER_KEY, and FLASK_SECRET_KEY
python app.py
```

Open `http://127.0.0.1:5050`.

For full PostgreSQL persistence in Supabase, run [supabase_schema.sql](supabase_schema.sql) in **Supabase Dashboard → SQL Editor** (`offers`, `offer_templates`, `dispatch_logs`, `candidate_events`, `studio_roles`, `studio_users`, `password_requests`, `offer_versions`, `audit_events`, `studio_sessions`, `studio_settings`).

---

## Deployment

- **Vercel:** Connect repository cleanly (`vercel.json` + `api/index.py` with `_VercelPathFix` included) and add environment variables in Project Settings.
- **Docker / Hugging Face Spaces:** `Dockerfile` included.
- **Render:** `render.yaml` + `Procfile` included.
