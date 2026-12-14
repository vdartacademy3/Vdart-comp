# API Request Handling, Rate Limiting & Monitoring Architecture (PROMPT 09)

## 1. Overview
VDart Companion (VCamp) implements centralized FastAPI request governance across routing, authentication, authorization, validation, timeouts, payload limits, idempotency keys, multi-dimensional sliding-window rate limiting, and live telemetry.

## 2. Configurable Rate Limits (RPM & RPS)

All limits are dynamically configurable at runtime via `PUT /api/system/rate-limits` or environment variables (zero hardcoded fixed caps).

| Scope Type | Key / Target | Default Limit (RPM) | Env Variable | Default RPS Burst |
| :--- | :--- | :---: | :--- | :---: |
| `global` | `application` | `10000` | `VCAMP_RL_GLOBAL_RPM` | `1000` (`VCAMP_RL_GLOBAL_RPS`) |
| `ip` | `default` (or IP override) | `3000` | `VCAMP_RL_IP_RPM` | `500` (`VCAMP_RL_IP_RPS`) |
| `user` | `authenticated` (or User ID) | `600` | `VCAMP_RL_USER_RPM` | `120` (`VCAMP_RL_USER_RPS`) |
| `role` | `EMPLOYEE` / `HR` / `ADMIN` / `SUPER_ADMIN` | `600` / `1200` / `2400` / `5000` | `VCAMP_RL_ROLE_*_RPM` | Optional |
| `tier` | `auth` | `1200` | `VCAMP_RL_AUTH_RPM` | Optional (`VCAMP_RL_AUTH_RPS`) |
| `tier` | `auth_account` | `15` | `VCAMP_RL_AUTH_ACCOUNT_RPM` | — |
| `tier` | `attendance_sync` | `240` | `VCAMP_RL_ATTENDANCE_RPM` | — |
| `tier` | `companion` | `120` | `VCAMP_RL_COMPANION_RPM` | — |
| `tier` | `hr_admin` | `300` | `VCAMP_RL_HR_ADMIN_RPM` | — |
| `tier` | `default` | `300` | `VCAMP_RL_DEFAULT_RPM` | — |
| `endpoint` | e.g. `GET:/api/employees/export` | Custom | Runtime API | Optional |

## 3. Rate-Limiting Algorithm & Shared Storage
- **Algorithm**: Sliding-Window Log (in-memory & Redis `ZSET`) and Weighted Sliding-Window Counter (`api_rate_limit_buckets`) for shared database deployments.
- **Storage Selection (`get_storage_mode()`)**:
  1. **Redis (`redis`)**: Activated when `REDIS_URL` is configured. Uses atomic Redis sorted-set sliding windows.
  2. **Shared Database (`shared_db`)**: Activated when `VCAMP_SHARED_RATE_LIMIT_DB=1`, `WEB_CONCURRENCY > 1`, or toggled via `PUT /api/system/api-config`. Synchronizes counters and `api_rate_limit_rules` across multiple worker processes sharing SQLite WAL or PostgreSQL.
  3. **Local Memory (`memory`)**: Fast in-memory sliding-window deque with periodic stale bucket pruning for single-node local setups.
- **Cross-Instance Rule Propagation**: Updates via `PUT /api/system/rate-limits` persist to `api_rate_limit_rules` and reload every 2 seconds across all running worker instances.

## 4. Gateway Request Processing Configuration

| Setting | Default | Env Variable | Description |
| :--- | :---: | :--- | :--- |
| Request Timeout | `30.0` sec | `VCAMP_REQUEST_TIMEOUT_SECONDS` | Max execution budget (`504` on timeout) |
| Max JSON Body Size | `2097152` bytes (2 MB) | `VCAMP_MAX_REQUEST_BODY_BYTES` | Payload limit (`413` when exceeded) |
| Upload Payload Size | `50` MB | — | Companion `.glb`/`.gltf` model uploads |
| Idempotency TTL | `24` hrs | `VCAMP_IDEMPOTENCY_TTL_HOURS` | Retention for `Idempotency-Key` replays |
| Telemetry Retention | `30` days | `VCAMP_API_LOG_RETENTION_DAYS` | Retention for `api_request_logs` & 429 events |

### Idempotency Keys
Mutating endpoints (`POST`, `PUT`, `PATCH`) accept an optional `Idempotency-Key` header:
- Duplicate retries with matching actor, method, path, and SHA-256 request body replay the original response with `X-Idempotency-Replayed: true`.
- Reusing the same `Idempotency-Key` with a different request payload returns `409 Conflict` (`IDEMPOTENCY_KEY_CONFLICT`).

## 5. Standardized Error Envelope & Codes
All errors preserve `"detail"` and return consistent metadata:
```json
{
  "detail": "...",
  "error_code": "RATE_LIMIT_EXCEEDED",
  "status_code": 429,
  "request_id": "a1b2c3d4e5f6",
  "timestamp": "2026-12-09T10:00:00Z"
}
```
- `400 Bad Request` (`HTTP_400`): Domain validation or business rule rejection.
- `401 Unauthorized` (`HTTP_401`): Missing, expired, or revoked JWT session.
- `403 Forbidden` (`HTTP_403`): Insufficient RBAC role or tenant/team scope.
- `404 Not Found` (`HTTP_404`): Resource not found.
- `409 Conflict` (`IDEMPOTENCY_KEY_CONFLICT` / `HTTP_409`): Idempotency payload mismatch or duplicate state conflict.
- `413 Payload Too Large` (`PAYLOAD_TOO_LARGE`): Request body exceeds configured limit.
- `422 Unprocessable Entity` (`VALIDATION_ERROR`): Schema validation failure.
- `429 Too Many Requests` (`RATE_LIMIT_EXCEEDED`): Includes `Retry-After`, `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, `X-RateLimit-Scope`, and `X-RateLimit-Algorithm` headers.
- `500 Internal Server Error` (`INTERNAL_ERROR`): Unexpected server fault (logged with `request_id`).
- `503 Service Unavailable` (`DATABASE_ERROR`): Database connectivity/transaction failure without leaking SQL internals.
- `504 Gateway Timeout` (`REQUEST_TIMEOUT`): Handler exceeded `request_timeout_seconds`.

## 6. Monitoring & Management APIs (Admin RBAC)
- `GET /api/system/performance`: Total/successful/failed/429 counts, live 1m/5m/15m RPM, 10s RPS, avg/P50/P95/P99/max latency, endpoint breakdown, DB pool stats, cache hit rate, recent 429 events, and active rate-limit rules.
- `GET / PUT /api/system/rate-limits` & `DELETE /api/system/rate-limits/rules/{scope_type}/{scope_key}`: Manage global, role, user, IP, endpoint, and tier limits.
- `GET / PUT /api/system/api-config`: Configure request timeout, max JSON payload size, and shared DB rate-limit mode.
- `GET /api/system/rate-limit-events` & `GET /api/system/request-logs`: Paginated inspection of enforced 429 events and API request logs.
- `POST /api/system/retention/apply`: Prunes expired idempotency records, aged telemetry logs, 429 events, and stale shared-DB rate-limit buckets.

## 7. Operational Recommendations
1. **Multi-Instance Production**: Set `DATABASE_URL` to PostgreSQL and either configure `REDIS_URL` (lowest latency) or `VCAMP_SHARED_RATE_LIMIT_DB=1` when scaling behind Nginx `least_conn`.
2. **Burst vs Sustained Quotas**: Set both `max_requests` (60s window) and `rps_limit` (1s burst cap) on public/high-volume endpoints (`auth`, `companion`, custom `endpoint` rules) to prevent sudden spikes from saturating workers.
3. **Scheduled Retention**: Run `POST /api/system/retention/apply` daily (or via cron/scheduler) to keep `api_request_logs`, `api_rate_limit_events`, and `api_idempotency_records` bounded cleanly.

## 8. Verified Automated & Load Test Results
- **`tests/test_api_rate_management.py`**: Passed (`exit code 0`), verifying normal headers, `401`/`403` RBAC, `422` schema error envelope, `413` oversized payload rejection, `Idempotency-Key` replay (`X-Idempotency-Replayed: true`) & `409` body-mismatch conflict, `429` enforcement across per-endpoint, RPS burst per-role (`role:EMPLOYEE`), and per-user scopes, `504` slow-request timeout, `503` SQLAlchemy error containment, 80-thread concurrent load burst, DB telemetry logs/events & retention pruning, and two-instance (`:8021` & `:8022`) shared-DB sliding-window enforcement (`[('8021', 200), ('8022', 200), ('8021', 200), ('8022', 200), ('8021', 429), ('8022', 429)]`).
- **`tests/test_six_phases_full.py`**: Passed (`exit code 0`), completing 600 concurrent employee flows (`600 x 3 = 1800` API calls) in `107.53s` (`RPM(1m)=1135`, `P50=771.38ms`, `P95=8705.15ms`, `P99=9860.28ms`, `5xx=0`).
- **Regression Suites**: Passed (`exit code 0`) for `test_hr_master_qa.py`, `test_hr_management_system.py`, `test_attendance_system.py`, `test_employee_dashboard_rbac.py`, and `test_backend_api.py`.
- **Dashboard Type-Check & Build**: `npx.cmd tsc --noEmit` & `npm.cmd run build` passed (`exit code 0`).

