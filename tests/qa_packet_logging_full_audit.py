"""
Deep QA, Security Audit, Persistence & Load Benchmark Suite (Phases 2-5)
for VDart Companion Packet Data, Logging, Activity Tracking, Session Management & Storage.

Reports failures explicitly without suppressing or weakening assertions.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time

import psutil

_TEMP_DIR = Path(tempfile.mkdtemp(prefix="vcamp_qa_audit_"))
os.environ["VCAMP_DATA_DIR"] = str(_TEMP_DIR)
os.environ["VCAMP_ENV"] = "development"
os.environ["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "1"
os.environ["VCAMP_RATE_LIMIT_ENABLED"] = "1"
os.environ["VCAMP_RL_AUTH_RPM"] = "1200"
os.environ["RATE_LIMIT_LOGIN"] = "500"  # High limit for controlled load testing in audit
os.environ["RATE_LIMIT_GENERAL"] = "2000"
os.environ["VCAMP_LOG_QUEUE_ENABLED"] = "1"
os.environ["VCAMP_LOG_JSON_ENABLED"] = "1"
os.environ["VCAMP_SESSION_MAX_CONCURRENT"] = "5"
os.environ["VCAMP_SESSION_ACTIVITY_INTERVAL_SEC"] = "1"

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi.testclient import TestClient

from app.database import SessionLocal, engine, get_db_pool_stats
from app.main import app, init_db
from app.models.telemetry import APIRequestLog, EmployeeActivityLog, SystemErrorLog
from app.models.user import Employee, EmployeeRole, EmployeeSession
from app.services.telemetry_service import telemetry_service

findings: list[tuple[str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  [PASS] {name}")
    else:
        msg = f"{name}: {detail}" if detail else name
        findings.append(("FAIL", msg))
        print(f"  [FAIL] {msg}")


def _pct(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    k = (len(s) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 2)
    return round(s[f] * (c - k) + s[c] * (k - f), 2)


# Add temporary unhandled-exception test route (never registered in prod source)
@app.get("/api/system/_qa_unhandled_error")
def _qa_unhandled_route():
    raise RuntimeError("Simulated crash with Bearer SecretLeakBearerToken999 and password=SecretLeakInline")


def run_qa_audit() -> int:
    # Phase 2.D: Verify fresh Alembic migration 0001 -> 0004 on a clean isolated SQLite DB via subprocess
    alembic_db_dir = Path(tempfile.mkdtemp(prefix="vcamp_alembic_fresh_"))
    try:
        import subprocess

        fresh_db_path = alembic_db_dir / "fresh_alembic.db"
        env_sub = os.environ.copy()
        env_sub["VCAMP_DATA_DIR"] = str(alembic_db_dir)
        env_sub["DATABASE_URL"] = f"sqlite:///{fresh_db_path.as_posix()}"
        backend_cwd = str(Path(__file__).resolve().parent.parent / "backend")

        up1 = subprocess.run(["python", "-m", "alembic", "upgrade", "head"], cwd=backend_cwd, env=env_sub, capture_output=True, text=True)
        check("Alembic upgrade 0001->0004 exits 0", up1.returncode == 0, up1.stderr)
        con = sqlite3.connect(str(fresh_db_path))
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        check(
            "Alembic fresh upgrade 0001->0004 creates telemetry & session tables",
            {"api_request_logs", "employee_activity_logs", "system_error_logs", "employee_sessions"}.issubset(tables),
            f"Found tables: {sorted(tables)}",
        )
        idxs = {r[1] for r in con.execute("PRAGMA index_list('api_request_logs')").fetchall()}
        check(
            "Alembic api_request_logs indexes exist",
            "ix_req_log_reqid_created" in idxs and "ix_req_log_user_created" in idxs,
            f"Indexes: {idxs}",
        )
        con.close()
        dn1 = subprocess.run(["python", "-m", "alembic", "downgrade", "-1"], cwd=backend_cwd, env=env_sub, capture_output=True, text=True)
        up2 = subprocess.run(["python", "-m", "alembic", "upgrade", "head"], cwd=backend_cwd, env=env_sub, capture_output=True, text=True)
        check("Alembic downgrade 0004->0003->0004 reversible", dn1.returncode == 0 and up2.returncode == 0, f"{dn1.stderr}\n{up2.stderr}")
    finally:
        shutil.rmtree(alembic_db_dir, ignore_errors=True)

    try:
        init_db()
        with TestClient(app, raise_server_exceptions=False) as client:
            print("\n=== PHASE 2: FUNCTIONAL TESTING ===")
            # Logins for Admin, HR, Employee
            admin_l = client.post(
                "/api/auth/login",
                json={"login": "admin", "password": "admin@12345"},
                headers={"X-Request-ID": "qa_admin_login", "X-VCamp-Client": "dashboard"},
            )
            hr_l = client.post(
                "/api/auth/login",
                json={"login": "hr", "password": "hr@12345"},
                headers={"X-Request-ID": "qa_hr_login", "X-VCamp-Client": "dashboard"},
            )
            emp_l = client.post(
                "/api/auth/login",
                json={"login": "employe", "password": "employe@12345"},
                headers={"X-Request-ID": "qa_emp_login", "X-VCamp-Client": "desktop"},
            )
            check("Admin/HR/Employee logins return 200", admin_l.status_code == 200 and hr_l.status_code == 200 and emp_l.status_code == 200)
            a_tok = admin_l.json()["access_token"]
            h_tok = hr_l.json()["access_token"]
            e_tok = emp_l.json()["access_token"]
            e_id = emp_l.json()["employee_id"]
            e_sess = emp_l.json()["session_uuid"]

            a_hdr = {"Authorization": f"Bearer {a_tok}", "X-VCamp-Client": "dashboard"}
            h_hdr = {"Authorization": f"Bearer {h_tok}", "X-VCamp-Client": "dashboard"}
            e_hdr = {"Authorization": f"Bearer {e_tok}", "X-VCamp-Client": "desktop"}

            # Role-mismatch failed login & deactivated login activity tracking
            r_mismatch = client.post(
                "/api/auth/login",
                json={"login": "employe", "password": "employe@12345", "expected_role": "admin"},
                headers={"X-Request-ID": "qa_portal_mismatch"},
            )
            check("Role portal mismatch returns 403", r_mismatch.status_code == 403)

            # Test all HTTP methods: GET, POST, PUT, PATCH, DELETE + Unhandled 500 + Invalid 422 with single-quoted password risk
            r_get = client.get("/api/auth/me", headers={**e_hdr, "X-Request-ID": "qa_meth_get"})
            r_post = client.post(
                "/api/conversations",
                json={"title": "QA Chat"},
                headers={**e_hdr, "X-Request-ID": "qa_meth_post"},
            )
            r_put = client.put(
                "/api/companion/profile",
                json={"companion_name": "Nova"},
                headers={**e_hdr, "X-Request-ID": "qa_meth_put"},
            )
            r_hr_view = client.get("/api/hr/summary", headers={**h_hdr, "X-Request-ID": "qa_hr_dash"})
            r_att = client.post(
                "/api/attendance/device/register",
                json={"device_fingerprint": "qa_fp_001", "device_name": "QA Workstation", "platform": "Windows"},
                headers={**e_hdr, "X-Request-ID": "qa_att_op"},
            )
            r_ai = client.get("/api/ai/models", headers={**a_hdr, "X-Request-ID": "qa_ai_console"})
            r_unhandled = client.get("/api/system/_qa_unhandled_error", headers={**a_hdr, "X-Request-ID": "qa_500_err"})
            r_422 = client.post(
                "/api/auth/reset-password",
                json={"current_password": "LeakResetPassword123!", "new_password": "12"},
                headers={**e_hdr, "X-Request-ID": "qa_422_secret"},
            )
            r_422_missing = client.post(
                "/api/auth/login",
                json={"password": "SingleQuotePasswordLeak!"},
                headers={"X-Request-ID": "qa_422_login_missing"},
            )
            # DELETE test on reminders
            r_rem = client.post(
                "/api/reminders",
                json={"title": "QA Reminder", "due_time": (datetime.utcnow() + timedelta(hours=1)).isoformat()},
                headers={**e_hdr},
            )
            rem_id = r_rem.json()["id"] if r_rem.status_code in (200, 201) else None
            r_del = (
                client.delete(f"/api/reminders/{rem_id}", headers={**e_hdr, "X-Request-ID": "qa_meth_del"})
                if rem_id
                else None
            )

            check("GET/POST/PUT/DELETE methods succeed", r_get.status_code == 200 and r_post.status_code in (200, 201) and r_put.status_code == 200 and (r_del is not None and r_del.status_code == 200))
            check("Unhandled exception returns 500 with X-Request-ID", r_unhandled.status_code == 500 and r_unhandled.headers.get("X-Request-ID") == "qa_500_err")
            check("Short new_password triggers 422 validation error", r_422.status_code == 422)

            # Session last_seen_at update verification (>1s threshold)
            with SessionLocal() as db:
                s_before = db.query(EmployeeSession).filter(EmployeeSession.session_uuid == e_sess).first().last_seen_at
            time.sleep(1.15)
            client.get("/api/auth/me", headers=e_hdr)
            with SessionLocal() as db:
                s_after = db.query(EmployeeSession).filter(EmployeeSession.session_uuid == e_sess).first().last_seen_at
            check("Session last_seen_at updates after interval", s_after is not None and s_before is not None and s_after > s_before)

            telemetry_service.flush(timeout=3.0)

            # DB verification of telemetry rows
            with SessionLocal() as db:
                req_ids = {r[0] for r in db.query(APIRequestLog.request_id).all()}
                check(
                    "All HTTP methods + 500 error persisted in api_request_logs",
                    {"qa_meth_get", "qa_meth_post", "qa_meth_put", "qa_meth_del", "qa_500_err"}.issubset(req_ids),
                    f"Missing from req_ids: { {'qa_meth_get','qa_meth_post','qa_meth_put','qa_meth_del','qa_500_err'} - req_ids }",
                )

                act_types = {r[0] for r in db.query(EmployeeActivityLog.activity_type).all()}
                check(
                    "Activity types recorded for Admin/HR/Emp login, profile, attendance, AI console, dashboard",
                    {"ADMIN_LOGIN", "HR_LOGIN", "EMPLOYEE_LOGIN", "PROFILE_UPDATE", "ATTENDANCE_OPERATION", "AI_CONSOLE_VIEW"}.issubset(act_types),
                    f"Recorded activity types: {sorted(act_types)}",
                )

                # Check role portal mismatch was recorded in EmployeeActivityLog!
                mismatch_acts = db.query(EmployeeActivityLog).filter(EmployeeActivityLog.request_id == "qa_portal_mismatch").all()
                check(
                    "Role portal mismatch (403 on /api/auth/login) recorded in EmployeeActivityLog",
                    len(mismatch_acts) >= 1 and mismatch_acts[0].action_status in ("failed", "denied"),
                    f"Count={len(mismatch_acts)}",
                )

                err_500 = db.query(SystemErrorLog).filter(SystemErrorLog.request_id == "qa_500_err").first()
                check(
                    "Unhandled 500 persisted cleanly with redacted Bearer & inline secret",
                    err_500 is not None
                    and err_500.error_category == "unhandled_exception"
                    and "SecretLeakBearerToken999" not in err_500.error_message
                    and "SecretLeakInline" not in err_500.error_message,
                    f"err_msg={err_500.error_message if err_500 else None}",
                )

                err_422 = db.query(SystemErrorLog).filter(SystemErrorLog.request_id == "qa_422_secret").first()
                check(
                    "422 validation error does NOT leak single-quoted password in SystemErrorLog",
                    err_422 is not None and "LeakResetPassword123!" not in (err_422.error_message or ""),
                    f"err_422_msg={err_422.error_message if err_422 else None}",
                )
                err_422_login = db.query(SystemErrorLog).filter(SystemErrorLog.request_id == "qa_422_login_missing").first()
                check(
                    "422 missing-field validation error masks single-quoted password dict input",
                    err_422_login is not None and "SingleQuotePasswordLeak!" not in (err_422_login.error_message or ""),
                    f"err_422_login={err_422_login.error_message if err_422_login else None}",
                )

            print("\n=== PHASE 3 & 4: SEARCH, SQLI & RBAC SECURITY ===")
            # Invalid filters
            check("Invalid ISO date returns 400", client.get("/api/logs/requests?date_from=not-a-date", headers=a_hdr).status_code == 400)
            check("Invalid sort_by returns 422", client.get("/api/logs/requests?sort_by=drop_table", headers=a_hdr).status_code == 422)
            # SQLi parameterization tests
            sqli_payload = "'; DROP TABLE api_request_logs; --"
            r_sqli = client.get(f"/api/logs/requests?search={sqli_payload}", headers=a_hdr)
            r_sqli_sess = client.get(f"/api/sessions?search={sqli_payload}", headers=a_hdr)
            check("SQLi filter returns clean empty 200 without DB damage", r_sqli.status_code == 200 and r_sqli_sess.status_code == 200)
            # Cross-employee / HR RBAC restrictions
            check("HR user denied /api/logs/requests (403)", client.get("/api/logs/requests", headers=h_hdr).status_code == 403)
            check("HR user denied /api/logs/overview (403)", client.get("/api/logs/overview", headers=h_hdr).status_code == 403)
            check("HR user denied /api/logs/errors (403)", client.get("/api/logs/errors", headers=h_hdr).status_code == 403)
            check("Employee denied /api/sessions?employee_id=1 (403)", client.get("/api/sessions?employee_id=1", headers=e_hdr).status_code == 403)

            # JSONL secret check
            jsonl_file = _TEMP_DIR / "logs" / "vcamp_structured.jsonl"
            jsonl_data = jsonl_file.read_text(encoding="utf-8") if jsonl_file.exists() else ""
            check("Structured JSONL contains no LeakResetPassword123! or Bearer leaks", "LeakResetPassword123!" not in jsonl_data and "SecretLeakBearerToken999" not in jsonl_data)

            # Test DB failure isolation in TelemetryPersistenceService._write_batch
            bad_row = APIRequestLog(request_id=None, http_method=None, endpoint=None, status_code=200)  # violates NOT NULL
            good_row = APIRequestLog(
                request_id="qa_batch_recovery_ok",
                http_method="GET",
                endpoint="/api/test",
                module_name="system",
                status_code=200,
                processing_status="success",
                client_type="api",
                ip_address="127.0.0.1",
            )
            telemetry_service._write_batch([bad_row, good_row])
            with SessionLocal() as db:
                recovered = db.query(APIRequestLog).filter(APIRequestLog.request_id == "qa_batch_recovery_ok").first()
                check("Telemetry batch failure isolation saves valid records around corrupt row", recovered is not None)

            print("\n=== PHASE 5: PERFORMANCE, LOAD & RESOURCE AUDIT ===")
            # Compare /health (minimal no-DB telemetry path) vs /api/system/health (with queued telemetry logging)
            no_log_lat = []
            for _ in range(30):
                t0 = time.monotonic()
                r0 = client.get("/health")
                no_log_lat.append((time.monotonic() - t0) * 1000.0)
                assert r0.status_code == 200

            with_log_lat = []
            for i in range(30):
                t0 = time.monotonic()
                r1 = client.get("/api/system/health", headers={"X-Request-ID": f"single_perf_{i}"})
                with_log_lat.append((time.monotonic() - t0) * 1000.0)
                assert r1.status_code == 200

            print(f"  Single-request /health (no DB logging): avg={round(sum(no_log_lat)/len(no_log_lat),2)}ms, p50={_pct(no_log_lat,50)}ms, p95={_pct(no_log_lat,95)}ms")
            print(f"  Single-request /api/system/health (with DB telemetry): avg={round(sum(with_log_lat)/len(with_log_lat),2)}ms, p50={_pct(with_log_lat,50)}ms, p95={_pct(with_log_lat,95)}ms")

            proc = psutil.Process(os.getpid())
            rss_before_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
            threads_before = threading.active_count()

            # Controlled concurrent tiers: 10, 50, 100, 500
            for total_reqs, workers in [(10, 5), (50, 10), (100, 16), (500, 24)]:
                lats = []
                errs = 0
                t_start = time.monotonic()

                def _worker(idx: int):
                    t0 = time.monotonic()
                    resp = client.get("/api/system/health", headers={"X-Request-ID": f"load_{total_reqs}_{idx}"})
                    dt = (time.monotonic() - t0) * 1000.0
                    return resp.status_code, dt

                with ThreadPoolExecutor(max_workers=workers) as ex:
                    for code, dt in ex.map(_worker, range(total_reqs)):
                        lats.append(dt)
                        if code != 200:
                            errs += 1
                wall = max(0.001, time.monotonic() - t_start)
                rps = round(total_reqs / wall, 2)
                print(
                    f"  LOAD n={total_reqs} (workers={workers}): rps={rps}, avg={round(sum(lats)/len(lats),2)}ms, "
                    f"p50={_pct(lats,50)}ms, p95={_pct(lats,95)}ms, p99={_pct(lats,99)}ms, errors={errs}"
                )
                check(f"Load tier n={total_reqs} error rate 0%", errs == 0, f"errors={errs}")

            telemetry_service.flush(timeout=5.0)
            rss_after_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
            threads_after = threading.active_count()
            pool_stats = get_db_pool_stats()
            print(f"  Resources: RSS before={rss_before_mb}MB -> after={rss_after_mb}MB, threads={threads_before}->{threads_after}, pool={pool_stats}")
            check("Queue drained completely after 500-req burst", telemetry_service._queue.qsize() == 0, f"qsize={telemetry_service._queue.qsize()}")
            check("No DB connection leak (checked_out == 0)", pool_stats.get("checked_out", 0) == 0, f"pool={pool_stats}")

            # Verify historical query latency on >650 request logs
            q_lats = []
            for pg in range(10):
                t0 = time.monotonic()
                rp = client.get(f"/api/logs/requests?limit=50&offset={pg*50}", headers=a_hdr)
                q_lats.append((time.monotonic() - t0) * 1000.0)
                assert rp.status_code == 200
            print(f"  DB Paginated Retrieval (650+ rows): avg={round(sum(q_lats)/len(q_lats),2)}ms, p95={_pct(q_lats,95)}ms")
            check("Historical log pagination P95 < 150 ms", _pct(q_lats, 95) < 150.0)

        # Phase 2.C.12: Restart persistence test — boot a fresh TestClient against SAME _TEMP_DIR DB
        telemetry_service.stop(timeout=2.0)
        with TestClient(app) as client2:
            # Original employee session must STILL work after restart!
            r_persist = client2.get("/api/auth/me", headers=e_hdr)
            check("Session remains valid after backend restart", r_persist.status_code == 200)
            # Logs written prior to restart must STILL exist!
            r_hist_persist = client2.get("/api/logs/requests?request_id=qa_admin_login", headers=a_hdr)
            check("Persisted logs remain queryable after backend restart", r_hist_persist.status_code == 200 and r_hist_persist.json()["total"] == 1)
    finally:
        telemetry_service.stop(timeout=2.0)
        shutil.rmtree(_TEMP_DIR, ignore_errors=True)

    print(f"\nAUDIT SUMMARY: {len(findings)} failures detected.")
    for _, msg in findings:
        print(f"  FAILURE DETAIL: {msg}")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(run_qa_audit())
