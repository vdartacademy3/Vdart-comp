# Centralized Packet Data, Request Logging, Activity Tracking & Session Management

**Version:** 1.0 (Schema Migration `0004_packet_logging_activity_sessions` / `v11`)  
**Scope:** VDart Companion (`VCamp`) FastAPI Backend, SQLite WAL / PostgreSQL Storage, Dashboard Admin Console, Desktop Client.

---

## 1. Architecture Overview

VCamp implements centralized application-layer telemetry without raw network packet capture (no PCAP/DPI) or sensitive payload logging:

```
Client (Dashboard / Desktop / API)
  │  Headers: X-VCamp-Client, X-Request-ID (optional), Authorization: Bearer <JWT>
  ▼
FastAPI HTTP Middleware (backend/app/main.py)
  ├─ Generates/propagates X-Request-ID + ContextVars (request_id, user_id, user_role, session_uuid, client_type)
  ├─ Enforces payload size bounds (413) & distributed sliding-window rate limits (429)
  ├─ Executes endpoint; get_current_employee validates JWT + DB EmployeeSession (revoked/expired)
  ├─ Captures HTTPException / RequestValidationError sanitized summaries & unhandled 500 tracebacks
  └─ Emits telemetry into bounded non-blocking queue (TelemetryPersistenceService)
        ├─ Micro-batch background daemon thread (vcamp-telemetry-writer) -> SQLite WAL / PostgreSQL
        ├─ Critical fallback writer (guaranteed immediate write on errors / auth failures / revocations)
        └─ Rotating Redacting Logger -> logs/vcamp_backend.log + logs/vcamp_structured.jsonl
```

### Key Design Properties
- **Zero Request Blocking:** API request logs and routine activity records enqueue into an in-memory bounded `Queue` (`VCAMP_LOG_QUEUE_MAX_SIZE=10000`) flushed asynchronously in batches (`<= 100` rows every `150ms`) via isolated `SessionLocal` sessions.
- **Correlation Across Layers:** Python `contextvars` in `backend/app/logging_config.py` propagate `request_id`, `user_id`, `user_role`, `session_uuid`, and `client_type` into both JSON file logs and database telemetry rows.
- **Strict Redaction:** Secrets (`Bearer ...`, `hf_...`, `gsk_...`, `sk-...`, `enc:v1:...`, passwords, prompts, cookies) are automatically redacted in both `vcamp_backend.log`, `vcamp_structured.jsonl`, and DB error/metadata fields.

---

## 2. Database Models & Indexes

Defined in `backend/app/models/telemetry.py` and `backend/app/models/user.py`:

1. **`api_request_logs` (`APIRequestLog`)**
   - Captures HTTP packet metadata: `request_id`, `user_id`, `session_uuid`, `http_method`, `endpoint`, `module_name`, `status_code`, `processing_status` (`success | client_error | server_error | rate_limited`), `error_category`, `client_type` (`desktop | dashboard | api`), `ip_address`, `user_agent` (sanitized), `request_timestamp`, `response_timestamp`, `duration_ms`, `created_at`.
   - Composite indexes: `ix_req_log_reqid_created`, `ix_req_log_user_created`, `ix_req_log_module_status_created`, `ix_req_log_proc_status_created`.

2. **`employee_activity_logs` (`EmployeeActivityLog`)**
   - Captures domain actions: `activity_uuid`, `user_id`, `user_role`, `activity_type` (`EMPLOYEE_LOGIN`, `ADMIN_LOGIN`, `HR_LOGIN`, `LOGIN_FAILED`, `EMPLOYEE_LOGOUT`, `REGISTER`, `SESSION_REVOKED`, `SESSION_EXPIRED`, `PERMISSION_DENIED`, `DASHBOARD_ACCESS`, `ATTENDANCE_OPERATION`, `PROFILE_UPDATE`, `AI_CONSOLE_OPERATION`, `MODEL_LOAD`, `MODEL_UNLOAD`, `MODEL_INFERENCE`, `MODEL_DOWNLOAD`, `ADMIN_OPERATION`), `activity_category`, `module_name`, `source_app`, `action_status`, `request_id`, `session_uuid`, `summary`, `metadata_json`, `created_at`.
   - Composite indexes: `ix_act_log_user_created`, `ix_act_log_type_created`, `ix_act_log_mod_status_created`.

3. **`system_error_logs` (`SystemErrorLog`)**
   - Captures sanitized failure events (`4xx`/`5xx`/unhandled): `error_uuid`, `request_id`, `user_id`, `module_name`, `endpoint`, `http_method`, `http_status`, `error_category`, `error_message`, `detail_summary`, `client_type`, `status` (`open | acknowledged | resolved`), `resolved_by`, `resolved_at`, `created_at`.
   - Composite indexes: `ix_err_log_cat_status_created`, `ix_err_log_mod_created`.

4. **`employee_sessions` (`EmployeeSession`) & `login_activity_logs` (`LoginActivityLog`)**
   - Stores hashed JWT digests (`hash_token_digest(token)`, never raw JWT tokens), `session_uuid`, `device_info`, `ip_address`, `is_revoked`, `expires_at`, `created_at`, `last_seen_at`, `logout_at`, `logout_reason`.
   - Composite index: `ix_emp_sess_emp_revoked_exp`.

---

## 3. Session Lifecycle & Validation Flow

1. **Creation (`/api/auth/login` or `/api/auth/register`):**
   - Issues JWT containing `jti = session_uuid` and expires after `VCAMP_SESSION_EXPIRE_MINUTES`.
   - Enforces `VCAMP_SESSION_MAX_CONCURRENT` (>0): if active sessions exceed the configured limit, the oldest active session(s) are automatically marked `is_revoked=True`, `logout_reason="concurrent_session_limit"`, and audited.
2. **Validation (`get_current_employee` in `backend/app/auth/dependencies.py`):**
   - Rejects revoked sessions with HTTP `401` (`"Session has been revoked"`).
   - Rejects DB-expired sessions (`expires_at <= now`) with HTTP `401` (`"Session has expired"`), marks `is_revoked=True` / `logout_reason="expired"`, and logs `SESSION_EXPIRED`.
   - Updates `last_seen_at` at throttled intervals (`VCAMP_SESSION_ACTIVITY_INTERVAL_SEC`) to prevent DB write contention on high-concurrency reads.
3. **Termination / Revocation:**
   - `/api/auth/logout` revokes the caller's active session(s) and logs session duration.
   - `/api/sessions/{session_uuid}/revoke` & `/api/sessions/revoke-all` allow users to terminate their own sessions and Admins to terminate any employee session.

---

## 4. API Endpoints & Examples

All `/api/logs/*` (except `/api/logs/activity`, where employees may access strictly their own records) require `ADMIN` or `SUPER_ADMIN` role.

| Endpoint | Method | Authorization | Purpose |
|---|---|---|---|
| `/api/logs/overview` | `GET` | Admin | Traffic totals, success/fail counts, avg/p95 latency, open errors, active sessions |
| `/api/logs/requests` | `GET` | Admin | Filterable/paginated API request logs (`request_id`, `user_id`, `module`, `status`, `client_type`, dates) |
| `/api/logs/activity` | `GET` | Auth (own) / Admin (all) | Filterable employee activity history |
| `/api/logs/errors` | `GET` | Admin | Filterable system error logs |
| `/api/logs/errors/{error_id}/status` | `PATCH` | Admin | Transition error status (`open`, `acknowledged`, `resolved`) |
| `/api/logs/retention` | `GET` | Admin | View retention policies & table counts |
| `/api/logs/maintenance/purge` | `POST` | Admin | Dry-run or execute retention cleanup |
| `/api/sessions` | `GET` | Auth (own) / Admin (all) | List sessions with computed `active`/`revoked`/`expired` status |
| `/api/sessions/{session_uuid}` | `GET` | Owner / Admin | Inspect session metadata |
| `/api/sessions/{session_uuid}/revoke` | `POST` | Owner / Admin | Revoke specific session |
| `/api/sessions/revoke-all` | `POST` | Owner / Admin | Revoke all active sessions (optionally excluding current) |

### Sample Request & Response (`GET /api/logs/requests?request_id=trace_pkt_login_001`)
```json
{
  "total": 1,
  "limit": 50,
  "offset": 0,
  "items": [
    {
      "id": 1,
      "request_id": "trace_pkt_login_001",
      "user_id": 1,
      "username": "admin",
      "employee_code": "VCAMP-ADMIN",
      "session_uuid": "9c3f...",
      "http_method": "POST",
      "endpoint": "/api/auth/login",
      "module_name": "auth",
      "status_code": 200,
      "processing_status": "success",
      "error_category": null,
      "client_type": "dashboard",
      "ip_address": "127.0.0.1",
      "duration_ms": 48.12,
      "request_timestamp": "2026-12-09T11:25:01.102311",
      "response_timestamp": "2026-12-09T11:25:01.150431"
    }
  ]
}
```

### Sample Request (`POST /api/sessions/{session_uuid}/revoke`)
```json
{
  "reason": "security_check"
}
```
Response:
```json
{
  "revoked": true,
  "already_revoked": false,
  "session": {
    "session_uuid": "...",
    "status": "revoked",
    "logout_reason": "security_check"
  }
}
```

---

## 5. Configuration Environment Variables

| Variable | Default | Description |
|---|---|---|
| `VCAMP_SESSION_EXPIRE_MINUTES` | `1440` | Session & JWT lifetime in minutes (24h default) |
| `VCAMP_SESSION_MAX_CONCURRENT` | `10` | Max concurrent active sessions per user (`0` = unlimited) |
| `VCAMP_SESSION_ACTIVITY_INTERVAL_SEC` | `60` | Minimum interval before updating `last_seen_at` in DB |
| `VCAMP_LOG_QUEUE_ENABLED` | `1` | Enable non-blocking queued DB telemetry writer |
| `VCAMP_LOG_JSON_ENABLED` | `1` | Enable structured JSON lines file `logs/vcamp_structured.jsonl` |
| `VCAMP_LOG_QUEUE_MAX_SIZE` | `10000` | Bounded queue capacity before synchronous backpressure flush |
| `VCAMP_LOG_RETENTION_DAYS` | `90` | Default retention days for API request and activity logs |
| `VCAMP_ERROR_LOG_RETENTION_DAYS` | `180` | Default retention days for resolved/acknowledged system errors |
| `VCAMP_SESSION_RETENTION_DAYS` | `90` | Default retention days for expired/revoked session records |

---

## 6. Database Migrations, Testing & Deployment

### Running Migrations
```bash
cd backend
python -m alembic upgrade head
```
- Creates `api_request_logs`, `employee_activity_logs`, `system_error_logs`, and all composite indexes (`0004_packet_logging_activity_sessions`).
- For pre-existing dev SQLite databases created prior to Alembic stamping, run `python -m alembic stamp 0003_universal_ai_platform && python -m alembic upgrade head`.

### Running Tests
```bash
python tests/test_packet_logging_sessions.py
python tests/test_backend_api.py
python tests/test_employee_dashboard_rbac.py
python tests/test_attendance_system.py
python tests/test_ai_platform_e2e.py
python tests/test_ai_platform_qa_perf.py
```

### Multi-Worker Production Deployment Notes
- Configure PostgreSQL `DATABASE_URL` (`postgresql+psycopg://...`) and `REDIS_URL` for cross-worker rate limiting.
- Behind Nginx/reverse proxies, forward `X-Forwarded-For`, `X-Real-IP`, `X-Request-ID`, and `X-VCamp-Client` headers (`expose_headers` includes `X-Request-ID` and `X-Response-Time-Ms`).
- Schedule periodic calls to `POST /api/logs/maintenance/purge` (`{"dry_run": false}`) or an external cron/PostgreSQL partition purge according to enterprise compliance policy.
