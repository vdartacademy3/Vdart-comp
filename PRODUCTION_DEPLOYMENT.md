# VCamp Attendance & Overtime (OT) — Production Deployment Guide

## 1. Environment Configuration
1. Copy `.env.example` to `.env` on the backend host.
2. Set:
   - `VCAMP_ENV=production`
   - `VCAMP_DEBUG=0`
   - `VCAMP_ENABLE_DEMO_ACCOUNTS=0` (disables seeded demo logins)
   - `VCAMP_JWT_SECRET` to a cryptographically random secret (>= 48 chars)
   - `VCAMP_CORS_ORIGINS` strictly to your HTTPS dashboard origin(s) and `tauri://localhost,https://tauri.localhost`
   - `VCAMP_DATA_DIR` to a persistent server volume (stores `vcamp_enterprise.db`, rotating `logs/vcamp_backend.log`, `backups/`, and `uploads/`).
3. For frontend builds (`dashboard/` and `desktop/`), configure `VITE_BACKEND_URL=https://<your-api-domain>/api` prior to running `npm run build`.

## 2. Database, Migrations & Backups
- Schema migrations (`v1` through `v7`, including `overtime_policies`, `overtime_records`, `overtime_approvals`, and `daily_attendance` OT columns) apply idempotently during backend startup (`lifespan` -> `init_db()`).
- SQLite runs with `PRAGMA journal_mode=WAL`, `PRAGMA busy_timeout=5000`, and `PRAGMA foreign_keys=ON`. For larger multi-instance deployments, point `DATABASE_URL` to managed PostgreSQL.
- Trigger atomic hot backups on demand (Admin-only) via `POST /api/system/backup` (uses `sqlite3.Connection.backup()`), and schedule periodic copies of `VCAMP_DATA_DIR/backups/` to off-host storage.

## 3. Running Backend Behind HTTPS Reverse Proxy
Run Uvicorn/Gunicorn bound to localhost or private network behind Nginx/Caddy with TLS termination:
```bash
uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 2
```
Ensure your TLS proxy forwards `X-Forwarded-For`, `X-Forwarded-Proto`, and enforces HSTS (`Strict-Transport-Security: max-age=31536000; includeSubDomains`).

In production mode (`VCAMP_ENV=production` and `VCAMP_DEBUG=0`):
- Interactive OpenAPI `/api/docs` and `/api/redoc` endpoints are automatically disabled.
- All responses attach `X-Request-ID`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, and `Referrer-Policy`.
- Rotating redacted logs write to `<VCAMP_DATA_DIR>/logs/vcamp_backend.log`.

## 4. Health Monitoring & Security Controls
- Healthcheck endpoint: `GET /api/system/health` executes a live `SELECT 1` database check and returns HTTP `200` (or `503` on DB failure).
- Rate limiting is enforced on `/api/auth/login`, `/api/auth/register`, `/api/attendance/sync`, `/api/attendance/ot/requests`, and `/api/attendance/hr/ot/records/{id}/decision`.
- Hardware device verification rejects browser-preview sessions (`403`) and binds attendance to an HR-approved single workstation per employee.
- HR OT review explicitly blocks self-approval (`403`) and logs every approval/rejection in `overtime_approvals` and `attendance_audit_logs`.

## 5. Windows Desktop Agent Deployment & Recovery
1. Build the desktop app via `cd desktop && npm run tauri build` with production `VITE_BACKEND_URL`.
2. Deploy via your Windows installer / GPO / MDM with startup auto-launch enabled for user logon.
3. On initial launch, the employee signs in and registers their physical workstation; HR approves the device under `HR Attendance & Overtime -> Registered Devices`.
4. Offline queue (`vcamp_attendance_event_queue`) buffers events across network disconnects and flushes chronologically on reconnect.
5. Unexpected power-loss / reboot events recover the prior unclosed session with `is_estimated=True`; if post-shift work is affected, `OvertimeRecord` enters `Needs Review` until confirmed by HR.

> **Verification Note**: Real-hardware Win32 power-broadcast testing across physical sleep, hibernate, logoff, and cold shutdown must be signed off on a representative corporate Windows endpoint before organization-wide rollout.
