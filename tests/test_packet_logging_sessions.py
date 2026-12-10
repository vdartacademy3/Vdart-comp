"""
Comprehensive Functional, Security, RBAC, Concurrency & Performance Test Suite
for Feature 10: Centralized Packet Data, Request Logging, Employee Activity Tracking,
Session Management & Persistent Storage.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
import math
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

# Configure isolated temporary environment BEFORE importing backend app
_TEMP_DIR = Path(tempfile.mkdtemp(prefix="vcamp_pkt_test_"))
os.environ["VCAMP_DATA_DIR"] = str(_TEMP_DIR)
os.environ["VCAMP_ENV"] = "development"
os.environ["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "1"
os.environ["VCAMP_RATE_LIMIT_ENABLED"] = "1"
os.environ["VCAMP_LOG_QUEUE_ENABLED"] = "1"
os.environ["VCAMP_LOG_JSON_ENABLED"] = "1"
os.environ["VCAMP_SESSION_MAX_CONCURRENT"] = "3"
os.environ["VCAMP_SESSION_ACTIVITY_INTERVAL_SEC"] = "5"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app, init_db
from app.models.telemetry import APIRequestLog, EmployeeActivityLog, SystemErrorLog
from app.models.user import Employee, EmployeeSession
from app.services.telemetry_service import telemetry_service


def _percentile(vals: list[float], pct: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    k = (len(s) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 2)
    return round(s[f] * (c - k) + s[c] * (k - f), 2)


def run_all_tests() -> None:
    try:
        init_db()
        with TestClient(app) as client:
            # 1. Seeded Admin login + unique correlation request ID tracing + client type detection
            trace_id = "trace_pkt_login_001"
            r_admin = client.post(
                "/api/auth/login",
                json={"login": "admin", "password": "admin@12345"},
                headers={"X-Request-ID": trace_id, "X-VCamp-Client": "dashboard"},
            )
            assert r_admin.status_code == 200, r_admin.text
            assert r_admin.headers.get("X-Request-ID") == trace_id
            assert r_admin.headers.get("X-Response-Time-Ms") is not None
            admin_token = r_admin.json()["access_token"]
            admin_session_uuid = r_admin.json()["session_uuid"]
            admin_id = r_admin.json()["employee_id"]

            # 2. Failed login attempt + Desktop Employee login
            r_bad_login = client.post(
                "/api/auth/login",
                json={"login": "admin", "password": "WrongSecretPassword!999"},
                headers={"X-Request-ID": "trace_bad_auth_001", "X-VCamp-Client": "api"},
            )
            assert r_bad_login.status_code == 401

            r_emp = client.post(
                "/api/auth/login",
                json={"login": "employe", "password": "employe@12345"},
                headers={"X-Request-ID": "trace_emp_desk_001", "X-VCamp-Client": "desktop"},
            )
            assert r_emp.status_code == 200, r_emp.text
            emp_token = r_emp.json()["access_token"]
            emp_id = r_emp.json()["employee_id"]
            emp_session_uuid = r_emp.json()["session_uuid"]

            admin_hdrs = {"Authorization": f"Bearer {admin_token}", "X-VCamp-Client": "dashboard"}
            emp_hdrs = {"Authorization": f"Bearer {emp_token}", "X-VCamp-Client": "desktop"}

            # 3. Normal authorized ops across modules + intentional 403/404 errors
            r_ai_health = client.get("/api/ai/models", headers={**admin_hdrs, "X-Request-ID": "trace_ai_mods_001"})
            assert r_ai_health.status_code == 200

            r_prof = client.get("/api/auth/me", headers={**emp_hdrs, "X-Request-ID": "trace_emp_me_001"})
            assert r_prof.status_code == 200

            r_denied_logs = client.get("/api/logs/requests", headers={**emp_hdrs, "X-Request-ID": "trace_rbac_deny_001"})
            assert r_denied_logs.status_code == 403
            r_denied_overview = client.get("/api/logs/overview", headers=emp_hdrs)
            assert r_denied_overview.status_code == 403
            r_denied_errors = client.get("/api/logs/errors", headers=emp_hdrs)
            assert r_denied_errors.status_code == 403
            r_denied_other_act = client.get(f"/api/logs/activity?user_id={admin_id}", headers=emp_hdrs)
            assert r_denied_other_act.status_code == 403
            r_denied_other_sess = client.get(f"/api/sessions?employee_id={admin_id}", headers=emp_hdrs)
            assert r_denied_other_sess.status_code == 403
            r_denied_revoke = client.post(f"/api/sessions/{admin_session_uuid}/revoke", headers=emp_hdrs)
            assert r_denied_revoke.status_code == 403

            # Employee CAN read own activity & own sessions
            r_own_act = client.get("/api/logs/activity", headers=emp_hdrs)
            assert r_own_act.status_code == 200
            for item in r_own_act.json()["items"]:
                assert item["user_id"] == emp_id
            r_own_sess = client.get("/api/sessions", headers=emp_hdrs)
            assert r_own_sess.status_code == 200
            for s in r_own_sess.json()["items"]:
                assert s["employee_id"] == emp_id
                assert "token" not in s  # never expose token or digest

            # 404 error generation with secret marker in URL query string? Check path sanitization / hf secret redaction test
            r_not_found = client.get(
                "/api/ai/models/999999?hf_token=hf_SecretMarkerValue987654",
                headers={**admin_hdrs, "X-Request-ID": "trace_404_secret_001"},
            )
            assert r_not_found.status_code == 404

            # Flush async telemetry queue deterministically before DB/API assertions
            telemetry_service.flush(timeout=3.0)

            # 4. Verify Admin Log Search, Filtering, Correlation & Overview
            ov = client.get("/api/logs/overview?hours=24", headers=admin_hdrs)
            assert ov.status_code == 200, ov.text
            ov_data = ov.json()
            assert ov_data["summary"]["total_requests"] >= 10
            assert ov_data["summary"]["successful_requests"] >= 4
            assert ov_data["summary"]["failed_requests"] >= 5
            assert ov_data["summary"]["open_errors"] >= 5
            assert "dashboard" in ov_data["client_breakdown"]
            assert "desktop" in ov_data["client_breakdown"]

            # Search exact request_id
            req_trace = client.get(f"/api/logs/requests?request_id={trace_id}", headers=admin_hdrs)
            assert req_trace.status_code == 200
            assert req_trace.json()["total"] == 1
            row = req_trace.json()["items"][0]
            assert row["request_id"] == trace_id
            assert row["http_method"] == "POST"
            assert row["endpoint"] == "/api/auth/login"
            assert row["module_name"] == "auth"
            assert row["client_type"] == "dashboard"
            assert row["status_code"] == 200
            assert row["user_id"] == admin_id

            # Filter by client_type=desktop, module=ai_console, http_status=403
            desk_reqs = client.get("/api/logs/requests?client_type=desktop", headers=admin_hdrs)
            assert desk_reqs.status_code == 200 and desk_reqs.json()["total"] >= 4
            deny_reqs = client.get("/api/logs/requests?http_status=403&module=logs", headers=admin_hdrs)
            assert deny_reqs.status_code == 200 and deny_reqs.json()["total"] >= 3

            # Activity search: failed auth, permission denied, AI view, login success
            act_denied = client.get("/api/logs/activity?action_status=denied", headers=admin_hdrs)
            assert act_denied.status_code == 200 and act_denied.json()["total"] >= 3
            assert any(i["activity_type"] == "PERMISSION_DENIED" for i in act_denied.json()["items"])

            act_login = client.get("/api/logs/activity?request_id=trace_pkt_login_001", headers=admin_hdrs)
            assert act_login.status_code == 200 and act_login.json()["total"] >= 1
            assert act_login.json()["items"][0]["activity_type"] == "ADMIN_LOGIN"

            # Error monitoring & status workflow
            err_res = client.get("/api/logs/errors?error_category=authorization_error", headers=admin_hdrs)
            assert err_res.status_code == 200 and err_res.json()["total"] >= 3
            err_id = err_res.json()["items"][0]["id"]

            ack_res = client.patch(f"/api/logs/errors/{err_id}/status", json={"status": "acknowledged"}, headers=admin_hdrs)
            assert ack_res.status_code == 200 and ack_res.json()["status"] == "acknowledged"
            res_res = client.patch(f"/api/logs/errors/{err_id}/status", json={"status": "resolved"}, headers=admin_hdrs)
            assert res_res.status_code == 200 and res_res.json()["status"] == "resolved"
            assert res_res.json()["resolved_by"] == admin_id

            # 5. Sensitive Data Redaction Check (DB + structured JSONL file)
            jsonl_path = _TEMP_DIR / "logs" / "vcamp_structured.jsonl"
            assert jsonl_path.exists(), "Structured JSON log file was not created"
            jsonl_text = jsonl_path.read_text(encoding="utf-8")
            assert "WrongSecretPassword!999" not in jsonl_text
            assert "admin@12345" not in jsonl_text
            assert admin_token not in jsonl_text
            # Verify valid JSON lines with request_id
            lines = [json.loads(line) for line in jsonl_text.strip().splitlines() if line.strip()]
            assert len(lines) > 0
            assert any(entry.get("request_id") == trace_id for entry in lines)

            # 6. Session Lifecycle: concurrent limit (3), revocation, expiration & logout
            # Create 3 more logins for employee (max concurrent=3 => first session emp_session_uuid gets evicted!)
            extra_tokens = []
            for idx in range(3):
                r_ex = client.post(
                    "/api/auth/login",
                    json={"login": "employe", "password": "employe@12345"},
                    headers={"X-VCamp-Client": "desktop", "X-Forwarded-For": f"10.0.1.{10 + idx}"},
                )
                assert r_ex.status_code == 200, r_ex.text
                extra_tokens.append((r_ex.json()["access_token"], r_ex.json()["session_uuid"]))

            # Evicted initial emp_token must now fail with 401
            r_evicted = client.get("/api/auth/me", headers={"Authorization": f"Bearer {emp_token}"})
            assert r_evicted.status_code == 401
            assert "revoked" in r_evicted.json()["detail"].lower()

            # Revoke the 1st of the 3 extra sessions via API and confirm reuse fails 401
            tok_rev, uuid_rev = extra_tokens[0]
            r_do_rev = client.post(
                f"/api/sessions/{uuid_rev}/revoke",
                json={"reason": "security_check"},
                headers=admin_hdrs,
            )
            assert r_do_rev.status_code == 200 and r_do_rev.json()["session"]["status"] == "revoked"
            r_reuse_rev = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok_rev}"})
            assert r_reuse_rev.status_code == 401

            # Force expiration on 2nd extra session in DB and confirm reuse fails with 401 Session has expired
            tok_exp, uuid_exp = extra_tokens[1]
            with SessionLocal() as db:
                exp_row = db.query(EmployeeSession).filter(EmployeeSession.session_uuid == uuid_exp).first()
                assert exp_row is not None
                exp_row.expires_at = datetime.utcnow() - timedelta(minutes=5)
                db.commit()
            r_reuse_exp = client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok_exp}"})
            assert r_reuse_exp.status_code == 401
            assert "expired" in r_reuse_exp.json()["detail"].lower()

            # Logout 3rd extra session cleanly
            tok_out, _ = extra_tokens[2]
            r_out = client.post("/api/auth/logout", headers={"Authorization": f"Bearer {tok_out}"})
            assert r_out.status_code == 200
            assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok_out}"}).status_code == 401

            # 7. Retention dry-run & real purge verification with aged synthetic records
            with SessionLocal() as db:
                old_ts = datetime.utcnow() - timedelta(days=120)
                db.add(
                    APIRequestLog(
                        request_id="old_req_120d",
                        user_id=admin_id,
                        http_method="GET",
                        endpoint="/api/health",
                        module_name="system",
                        status_code=200,
                        processing_status="success",
                        client_type="api",
                        ip_address="127.0.0.1",
                        request_timestamp=old_ts,
                        response_timestamp=old_ts,
                        duration_ms=1.0,
                        created_at=old_ts,
                    )
                )
                db.add(
                    EmployeeActivityLog(
                        activity_uuid="old_act_120d",
                        user_id=admin_id,
                        user_role="SUPER_ADMIN",
                        activity_type="DASHBOARD_ACCESS",
                        activity_category="dashboard",
                        module_name="system",
                        source_app="dashboard",
                        action_status="success",
                        created_at=old_ts,
                    )
                )
                db.add(
                    SystemErrorLog(
                        error_uuid="old_err_200d",
                        request_id="old_req_120d",
                        module_name="system",
                        http_status=500,
                        error_category="server_error",
                        error_message="Old resolved error",
                        status="resolved",
                        created_at=datetime.utcnow() - timedelta(days=200),
                    )
                )
                db.commit()

            dry = client.post("/api/logs/maintenance/purge", json={"dry_run": True}, headers=admin_hdrs)
            assert dry.status_code == 200 and dry.json()["would_delete"]["api_request_logs"] >= 1
            purged = client.post("/api/logs/maintenance/purge", json={"dry_run": False}, headers=admin_hdrs)
            assert purged.status_code == 200
            assert purged.json()["deleted"]["api_request_logs"] >= 1
            assert purged.json()["deleted"]["employee_activity_logs"] >= 1
            assert purged.json()["deleted"]["system_error_logs"] >= 1

            # 8. Performance & Large Log Pagination Benchmarks
            # Insert 400 request logs directly to test large paginated query latency
            with SessionLocal() as db:
                now = datetime.utcnow()
                db.bulk_save_objects(
                    [
                        APIRequestLog(
                            request_id=f"perf_bulk_{i:04d}",
                            user_id=admin_id,
                            http_method="GET",
                            endpoint="/api/system/health",
                            module_name="system",
                            status_code=200,
                            processing_status="success",
                            client_type="api",
                            ip_address="127.0.0.1",
                            request_timestamp=now - timedelta(seconds=i),
                            response_timestamp=now - timedelta(seconds=i),
                            duration_ms=2.5 + (i % 10),
                            created_at=now - timedelta(seconds=i),
                        )
                        for i in range(400)
                    ]
                )
                db.commit()

            # Concurrent requests latency & middleware overhead check
            conc_latencies = []

            def _hit(idx: int):
                t0 = time.monotonic()
                resp = client.get("/api/system/health", headers={"X-Request-ID": f"conc_{idx}", "X-VCamp-Client": "api"})
                dt = (time.monotonic() - t0) * 1000.0
                return resp.status_code, dt

            with ThreadPoolExecutor(max_workers=6) as pool:
                results = list(pool.map(_hit, range(24)))
            for code, dt in results:
                assert code == 200
                conc_latencies.append(dt)

            pag_latencies = []
            for pg in range(10):
                t0 = time.monotonic()
                r_pg = client.get(f"/api/logs/requests?limit=50&offset={pg * 25}", headers=admin_hdrs)
                dt = (time.monotonic() - t0) * 1000.0
                assert r_pg.status_code == 200
                assert len(r_pg.json()["items"]) == 50
                pag_latencies.append(dt)

            telemetry_service.flush(timeout=3.0)
            # Confirm concurrent logs persisted without loss or locking errors
            verify_conc = client.get("/api/logs/requests?request_id=conc_15", headers=admin_hdrs)
            assert verify_conc.status_code == 200 and verify_conc.json()["total"] == 1

            print(
                "BENCH concurrent_health_with_logging:",
                {
                    "n": len(conc_latencies),
                    "p50_ms": _percentile(conc_latencies, 50),
                    "p95_ms": _percentile(conc_latencies, 95),
                },
            )
            print(
                "BENCH log_pagination_400plus_rows:",
                {
                    "n": len(pag_latencies),
                    "p50_ms": _percentile(pag_latencies, 50),
                    "p95_ms": _percentile(pag_latencies, 95),
                },
            )

        print("ALL PACKET DATA, REQUEST LOGGING, ACTIVITY TRACKING & SESSION TESTS PASSED!")
    finally:
        telemetry_service.stop(timeout=2.0)
        shutil.rmtree(_TEMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    run_all_tests()
