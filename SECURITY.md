# Security Policy

## Environment-Only Secrets
- Never store plaintext passwords, API keys, SMTP passwords, or Vault Master Keys in source code, templates, or client-side JavaScript.
- Configure `APP_ADMIN_USER`, `APP_ADMIN_PASSWORD` (or `APP_ADMIN_PASSWORD_HASH`), `DATABASE_MASTER_KEY` (or `DATABASE_MASTER_KEY_HASH`), `FLASK_SECRET_KEY`, and `VAULT_IP_ALLOWLIST` via environment variables or Super Admin runtime settings.

## Access Controls Enforced
1. **Dynamic RBAC (`@app.before_request` + `@_require_perm`)**: All `/api/*` endpoints verify active session state, role permission keys, and institution scoping server-side.
2. **Mandatory Admin 2FA**: `Admin` and `Super Admin` accounts require TOTP Authenticator or Email OTP verification (optionally remembered per-device for 180 days via HMAC-signed HTTP-only cookies bound to `session_version`).
3. **Database Vault Isolation**: Restricted to `can_access_vault` roles, protected by `DATABASE_MASTER_KEY` verification and optional CIDR IP allowlist.
4. **Locked Legal Clauses**: Server-side DOM comparison prevents unauthorized edits to `data-locked="true"` sections.
5. **Audit Trail & Soft Delete**: Sensitive state transitions log into `audit_events`; offer deletions move to a 30-day Recycle Bin unless hard-purged from unlocked Database Vault.

## Reporting a Vulnerability
If you discover a security vulnerability, please report it privately to the repository maintainers or HackerRank Security Team before opening a public issue.
