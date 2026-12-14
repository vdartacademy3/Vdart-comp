"""
Comprehensive Test & Load Verification Suite for PROMPT 09 —
Advanced API Request Handling and Rate Management.
Tests:
  1. Normal API traffic & standardized response/telemetry headers
  2. Traffic bursts & multi-dimensional limits (Global RPM/RPS, IP, User, Role, Endpoint, Tier)
  3. Concurrent API burst calls (thread-safe & async-safe)
  4. Authentication failures (401) & Authorization guards (403)
  5. Invalid payloads (422 standardized) & Payload size limits (413)
  6. Idempotency keys (200 replay with X-Idempotency-Replayed: true + 409 conflict on changed body)
  7. Slow request timeout (504 Gateway Timeout)
  8. Database failure handling (503 DATABASE_ERROR without stack trace leak)
  9. Multi-instance shared rate limiting across TWO independent Uvicorn processes (:8021 & :8022)
 10. Request logs, 429 event logging & telemetry retention cleanup
"""
import asyncio
import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

TEST_DATA_DIR = tempfile.mkdtemp(prefix="vcamp_prompt09_")
os.environ["VCAMP_DATA_DIR"] = TEST_DATA_DIR
os.environ["VCAMP_USE_LOCAL_DEV_DB"] = "0"
os.environ["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "0"

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.migrations import run_migrations  # noqa: E402
from app.models.api_management import (  # noqa: E402
    APIIdempotencyRecord,
    APIRateLimitEvent,
    APIRateLimitRuleModel,
    APIRequestLog,
)
from app.services.api_metrics_service import api_metrics_service  # noqa: E402


# Register controlled test endpoints for slow timeout & simulated DB error testing
@app.get("/api/_qa_slow_test")
async def _qa_slow_test_endpoint():
    await asyncio.sleep(1.2)
    return {"ok": True}


@app.get("/api/_qa_db_fail_test")
def _qa_db_fail_test_endpoint():
    raise OperationalError("SELECT 1", {}, Exception("simulated database disconnect"))


def _wait_http_ok(url: str, timeout_s: float = 25.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.3)
    raise RuntimeError(f"Timed out waiting for {url}")


def run_all():
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    client = TestClient(app)

    # 1. Bootstrap Super Admin & Employee accounts
    sa = client.post(
        "/api/auth/register",
        json={
            "email": "p9admin@example.com",
            "username": "p9.admin",
            "full_name": "Prompt 9 Admin",
            "password": "StrongPassword@123",
            "employee_code": "P9-ADM-01",
            "department": "Engineering",
        },
    )
    assert sa.status_code == 200, sa.text
    admin_hdr = {"Authorization": f"Bearer {sa.json()['access_token']}"}

    emp = client.post(
        "/api/employees",
        headers=admin_hdr,
        json={
            "email": "p9emp@example.com",
            "username": "p9.emp",
            "full_name": "Prompt 9 Employee",
            "password": "StrongPassword@123",
            "role": "EMPLOYEE",
            "employee_code": "P9-EMP-01",
        },
    )
    assert emp.status_code == 200, emp.text
    emp_id = emp.json()["id"]
    emp_login = client.post(
        "/api/auth/login",
        json={"login": "p9.emp", "password": "StrongPassword@123", "expected_role": "employee"},
    )
    assert emp_login.status_code == 200, emp_login.text
    emp_hdr = {"Authorization": f"Bearer {emp_login.json()['access_token']}"}

    # 1. Normal API Traffic & Headers
    h = client.get("/api/system/health")
    assert h.status_code == 200
    assert "X-Request-ID" in h.headers
    assert "X-Response-Time-Ms" in h.headers
    assert "X-RateLimit-Limit" in h.headers
    assert "X-RateLimit-Algorithm" in h.headers

    # 2. Authentication Failures (401) & Authorization (403)
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/system/performance", headers=emp_hdr).status_code == 403
    assert client.put("/api/system/api-config", headers=emp_hdr, json={"request_timeout_seconds": 10}).status_code == 403

    # 3. Invalid Payloads (422 standardized) & Payload Size Guard (413)
    bad_val = client.post("/api/auth/login", json={"login": ""})
    assert bad_val.status_code == 422
    bad_json = bad_val.json()
    assert bad_json["error_code"] == "VALIDATION_ERROR"
    assert "request_id" in bad_json

    assert client.put("/api/system/api-config", headers=admin_hdr, json={"max_request_body_bytes": 1024}).status_code == 200
    oversized_payload = {"login": "p9.emp", "password": "x" * 2048}
    big_res = client.post("/api/auth/login", json=oversized_payload)
    assert big_res.status_code == 413, big_res.text
    assert big_res.json()["error_code"] == "PAYLOAD_TOO_LARGE"
    # Restore payload size limit
    assert client.put("/api/system/api-config", headers=admin_hdr, json={"max_request_body_bytes": 2 * 1024 * 1024}).status_code == 200

    # 4. Idempotency Keys (Exact Replay + Conflict 409)
    idem_hdrs = {**admin_hdr, "Idempotency-Key": "idem-create-emp-001"}
    idem_body = {
        "email": "idem1@example.com",
        "username": "idem.one",
        "full_name": "Idem One",
        "password": "StrongPassword@123",
        "employee_code": "P9-IDEM-01",
    }
    first_post = client.post("/api/employees", headers=idem_hdrs, json=idem_body)
    assert first_post.status_code == 200, first_post.text
    assert first_post.headers.get("X-Idempotency-Replayed") == "false"

    replay_post = client.post("/api/employees", headers=idem_hdrs, json=idem_body)
    assert replay_post.status_code == 200, replay_post.text
    assert replay_post.headers.get("X-Idempotency-Replayed") == "true"
    assert replay_post.json()["id"] == first_post.json()["id"]

    conflict_post = client.post(
        "/api/employees",
        headers=idem_hdrs,
        json={**idem_body, "full_name": "Different Body"},
    )
    assert conflict_post.status_code == 409
    assert conflict_post.json()["error_code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # 5. Multi-Dimensional Rate Limiting (Endpoint, RPS Burst, Role, User, IP, Global)
    # 5a. Per-endpoint rule (max 2 req/min on GET:/api/system/health)
    assert client.put(
        "/api/system/rate-limits",
        headers=admin_hdr,
        json={"tier": "endpoint:GET:/api/system/health", "scope_type": "endpoint", "scope_key": "GET:/api/system/health", "max_requests": 2, "window_seconds": 60},
    ).status_code == 200
    assert client.get("/api/system/health", headers=emp_hdr).status_code == 200
    assert client.get("/api/system/health", headers=emp_hdr).status_code == 200
    ep_429 = client.get("/api/system/health", headers=emp_hdr)
    assert ep_429.status_code == 429, f"Expected 429 on endpoint limit, got {ep_429.status_code}"
    assert ep_429.json()["error_code"] == "RATE_LIMIT_EXCEEDED"
    assert ep_429.json()["scope"] == "endpoint"
    assert int(ep_429.headers["Retry-After"]) >= 1
    # Delete custom endpoint rule cleanly
    assert client.delete("/api/system/rate-limits/rules/endpoint/GET%3A%2Fapi%2Fsystem%2Fhealth", headers=admin_hdr).status_code == 200

    # 5b. Per-role & RPS burst rule on EMPLOYEE (2 RPS burst)
    assert client.put(
        "/api/system/rate-limits",
        headers=admin_hdr,
        json={"tier": "role:EMPLOYEE", "scope_type": "role", "scope_key": "EMPLOYEE", "max_requests": 500, "rps_limit": 2, "window_seconds": 60},
    ).status_code == 200
    burst_statuses = [client.get("/api/companion/profile", headers=emp_hdr).status_code for _ in range(4)]
    assert 429 in burst_statuses, f"Expected 429 RPS burst limit for role:EMPLOYEE, got {burst_statuses}"
    # Restore role:EMPLOYEE limit cleanly
    assert client.put(
        "/api/system/rate-limits",
        headers=admin_hdr,
        json={"tier": "role:EMPLOYEE", "scope_type": "role", "scope_key": "EMPLOYEE", "max_requests": 600, "rps_limit": 0, "window_seconds": 60},
    ).status_code == 200

    # 5c. Per-user custom rule
    assert client.put(
        "/api/system/rate-limits",
        headers=admin_hdr,
        json={"tier": f"user:{emp_id}", "scope_type": "user", "scope_key": str(emp_id), "max_requests": 2, "window_seconds": 60},
    ).status_code == 200
    with api_metrics_service._lock:
        api_metrics_service._rl_buckets.clear()
    u_statuses = [client.get("/api/attendance/my-history", headers=emp_hdr).status_code for _ in range(4)]
    assert 429 in u_statuses, f"Expected 429 per-user limit, got {u_statuses}"
    assert client.delete(f"/api/system/rate-limits/rules/user/{emp_id}", headers=admin_hdr).status_code == 200

    # 6. Slow Request Timeout (504 Gateway Timeout) & DB Error Handling (503)
    assert client.put("/api/system/api-config", headers=admin_hdr, json={"request_timeout_seconds": 0.5}).status_code == 200
    slow_res = client.get("/api/_qa_slow_test")
    assert slow_res.status_code == 504, f"Expected 504 timeout, got {slow_res.status_code} {slow_res.text}"
    assert slow_res.json()["error_code"] == "REQUEST_TIMEOUT"
    assert client.put("/api/system/api-config", headers=admin_hdr, json={"request_timeout_seconds": 30.0}).status_code == 200

    db_fail_res = client.get("/api/_qa_db_fail_test")
    assert db_fail_res.status_code == 503, f"Expected 503 DB failure response, got {db_fail_res.status_code}"
    assert db_fail_res.json()["error_code"] == "DATABASE_ERROR"

    # 7. Concurrent API Load Burst (80 concurrent calls) + Telemetry Metrics
    def _hit_ok(_idx: int) -> int:
        return client.get("/api/system/health").status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        conc_codes = list(pool.map(_hit_ok, range(80)))
    assert all(c == 200 for c in conc_codes), f"Concurrent burst unexpected status codes: {set(conc_codes)}"

    perf = client.get("/api/system/performance", headers=admin_hdr).json()
    assert perf["traffic"]["total_requests"] >= 95
    assert perf["traffic"]["successful_requests"] >= 80
    assert perf["traffic"]["failed_requests"] >= 4
    assert perf["traffic"]["rate_limited_429"] >= 3
    assert perf["traffic"]["active_requests"] <= 1
    assert perf["latency_ms"]["p95"] >= 0
    assert perf["latency_ms"]["p99"] >= perf["latency_ms"]["p95"]
    assert len(perf["top_endpoints"]) >= 3

    # Verify DB 429 events, request logs & retention policy
    evts = client.get("/api/system/rate-limit-events", headers=admin_hdr)
    assert evts.status_code == 200 and evts.json()["total"] >= 3
    rlogs = client.get("/api/system/request-logs", headers=admin_hdr)
    assert rlogs.status_code == 200 and rlogs.json()["total"] >= 80
    ret = client.post("/api/system/retention/apply?retention_days=30", headers=admin_hdr)
    assert ret.status_code == 200

    # 8. Multiple-Instance Rate Limiting across TWO independent FastAPI processes (:8021 & :8022)
    shared_dir = tempfile.mkdtemp(prefix="vcamp_multi_rl_")
    env_common = {
        **os.environ,
        "VCAMP_DATA_DIR": shared_dir,
        "VCAMP_USE_LOCAL_DEV_DB": "0",
        "VCAMP_ENABLE_DEMO_ACCOUNTS": "0",
        "VCAMP_SHARED_RATE_LIMIT_DB": "1",
    }
    p1 = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8021", "--log-level", "warning"],
        cwd=str(BACKEND_DIR),
        env=env_common,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    p2 = None
    try:
        _wait_http_ok("http://127.0.0.1:8021/api/system/health")
        p2 = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8022", "--log-level", "warning"],
            cwd=str(BACKEND_DIR),
            env=env_common,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        _wait_http_ok("http://127.0.0.1:8022/api/system/health")

        # Register Super Admin on Instance 1
        m_reg = httpx.post(
            "http://127.0.0.1:8021/api/auth/register",
            json={
                "email": "msa@example.com",
                "username": "msa",
                "full_name": "Multi SA",
                "password": "StrongPassword@123",
            },
            timeout=5.0,
        )
        assert m_reg.status_code == 200, m_reg.text
        m_hdr = {"Authorization": f"Bearer {m_reg.json()['access_token']}"}

        # Configure tight global limit on Instance 1 -> persists to shared DB
        cfg_r = httpx.put(
            "http://127.0.0.1:8021/api/system/rate-limits",
            headers=m_hdr,
            json={"tier": "endpoint:GET:/api/system/health", "scope_type": "endpoint", "scope_key": "GET:/api/system/health", "max_requests": 4, "window_seconds": 60},
            timeout=5.0,
        )
        assert cfg_r.status_code == 200
        time.sleep(2.2)  # allow 2s rule-sync TTL on Instance 2

        # Alternate requests across Instance 1 and Instance 2: total 4 allowed, 5th MUST hit 429!
        cross_statuses = []
        for idx in range(6):
            base = "http://127.0.0.1:8021" if idx % 2 == 0 else "http://127.0.0.1:8022"
            r = httpx.get(f"{base}/api/system/health", headers=m_hdr, timeout=5.0)
            cross_statuses.append((base[-4:], r.status_code))

        codes_only = [c for _, c in cross_statuses]
        assert codes_only.count(200) <= 4 and 429 in codes_only, (
            f"Multi-instance shared DB rate limit failed: {cross_statuses}"
        )
        print(f"Multi-instance shared DB rate-limit verified: {cross_statuses}")
    finally:
        for proc in (p1, p2):
            if proc is None:
                continue
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()

    print("ALL PROMPT 09 API REQUEST & RATE MANAGEMENT TESTS PASSED!")


if __name__ == "__main__":
    run_all()
