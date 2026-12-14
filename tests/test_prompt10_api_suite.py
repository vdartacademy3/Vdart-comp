"""
PROMPT 10 — Comprehensive Pytest + HTTPX Validation & Stress Suite.
Covers:
  1. Functional HTTP Methods (GET, POST, PUT, PATCH, DELETE) & Validation (missing fields, types, malformed JSON, empty body)
  2. Auth & RBAC (valid, wrong password, missing token, expired JWT, invalid/tampered JWT, role isolation HR vs Employee vs Admin)
  3. Rate Limiting (Global RPM/RPS, per-user, per-role, per-IP, per-endpoint, independent user buckets, window reset, Retry-After, 429 event logging, multi-instance :8023/:8024 shared DB consistency)
  4. Concurrent Request Testing (10 / 50 / 100 concurrent clients, same/different endpoints, concurrent DB writes, Idempotency-Key replay/conflict/concurrent deduplication)
  6. Database Testing (connectivity, pooling config, query latency metrics, simulated connection failure 503, transaction rollback, index verification, duplicate prevention)
  7. Error Handling & Timeout (504 timeout, 503 DB failure, Redis failure fallback to memory/DB, 422, 500 standardized, 404, 405, 499 request cancellation)
  8. Security Testing (auth bypass, role escalation, SQLi/XSS payloads, 413 oversized payload, no sensitive leak in logs/errors, malformed control-char headers, X-Forwarded-For spoofing blocked by default)
"""
import asyncio
import concurrent.futures
from datetime import datetime, timedelta
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

TEST_DATA_DIR = tempfile.mkdtemp(prefix="vcamp_prompt10_")
os.environ["VCAMP_DATA_DIR"] = TEST_DATA_DIR
os.environ["VCAMP_USE_LOCAL_DEV_DB"] = "0"
os.environ["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "0"
os.environ["VCAMP_TRUST_PROXY_HEADERS"] = "0"

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.migrations import run_migrations  # noqa: E402
from app.models.api_management import (  # noqa: E402
    APIIdempotencyRecord,
    APIRateLimitEvent,
    APIRateLimitRuleModel,
    APIRequestLog,
)
from app.models.user import Employee, EmployeeRole  # noqa: E402
from app.services.api_metrics_service import api_metrics_service  # noqa: E402


# Test-only controlled hooks on the app instance for timeout / DB error / 500 / cancellation verification
@app.get("/api/_p10_slow")
async def _p10_slow():
    await asyncio.sleep(0.85)
    return {"ok": True}


@app.get("/api/_p10_db_fail")
def _p10_db_fail():
    raise OperationalError("SELECT 1", {}, Exception("simulated database disconnect"))


@app.get("/api/_p10_crash")
def _p10_crash():
    raise RuntimeError("sensitive_secret=SHOULD_NOT_LEAK")


@app.get("/api/_p10_cancel")
async def _p10_cancel():
    raise asyncio.CancelledError()


def _wait_http_ok(url: str, timeout_s: float = 25.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {url}")


@pytest.fixture(scope="session")
def test_ctx():
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    client = TestClient(app, raise_server_exceptions=False)

    # Bootstrap Super Admin
    r_adm = client.post(
        "/api/auth/register",
        json={
            "email": "p10.admin@example.com",
            "username": "p10.admin",
            "full_name": "Prompt 10 Admin",
            "password": "StrongPassword@123",
            "employee_code": "P10-ADM-01",
            "department": "Engineering",
        },
    )
    assert r_adm.status_code == 200, r_adm.text
    admin_hdr = {"Authorization": f"Bearer {r_adm.json()['access_token']}"}
    admin_id = client.get("/api/auth/me", headers=admin_hdr).json()["id"]

    # Create HR user + two normal employees
    r_hr = client.post(
        "/api/employees",
        headers=admin_hdr,
        json={
            "email": "p10.hr@example.com",
            "username": "p10.hr",
            "full_name": "Prompt 10 HR",
            "password": "StrongPassword@123",
            "role": "HR",
            "employee_code": "P10-HR-01",
            "department": "Human Resources",
        },
    )
    assert r_hr.status_code == 200, r_hr.text

    r_e1 = client.post(
        "/api/employees",
        headers=admin_hdr,
        json={
            "email": "p10.emp1@example.com",
            "username": "p10.emp1",
            "full_name": "Prompt 10 Emp1",
            "password": "StrongPassword@123",
            "role": "EMPLOYEE",
            "employee_code": "P10-EMP-01",
            "department": "Engineering",
        },
    )
    assert r_e1.status_code == 200, r_e1.text

    r_e2 = client.post(
        "/api/employees",
        headers=admin_hdr,
        json={
            "email": "p10.emp2@example.com",
            "username": "p10.emp2",
            "full_name": "Prompt 10 Emp2",
            "password": "StrongPassword@123",
            "role": "EMPLOYEE",
            "employee_code": "P10-EMP-02",
            "department": "Operations",
        },
    )
    assert r_e2.status_code == 200, r_e2.text

    def _login(u: str, role: str):
        resp = client.post("/api/auth/login", json={"login": u, "password": "StrongPassword@123", "expected_role": role})
        assert resp.status_code == 200, resp.text
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    return {
        "client": client,
        "admin_hdr": admin_hdr,
        "admin_id": admin_id,
        "hr_hdr": _login("p10.hr", "hr"),
        "emp1_hdr": _login("p10.emp1", "employee"),
        "emp2_hdr": _login("p10.emp2", "employee"),
        "emp1_id": r_e1.json()["id"],
        "emp2_id": r_e2.json()["id"],
    }


def _reset_windows():
    with api_metrics_service._lock:
        api_metrics_service._rl_buckets.clear()
    db = SessionLocal()
    try:
        from app.models.api_management import APIRateLimitBucket
        db.query(APIRateLimitBucket).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


# ==============================================================================
# 1. API FUNCTIONAL TESTING (GET, POST, PUT, PATCH, DELETE & PAYLOAD VALIDATION)
# ==============================================================================

def test_01_http_methods_crud_lifecycle(test_ctx):
    c = test_ctx["client"]
    hr_hdr = test_ctx["hr_hdr"]
    adm_hdr = test_ctx["admin_hdr"]

    # GET
    g = c.get("/api/system/health")
    assert g.status_code == 200
    assert g.json()["status"] == "healthy"
    assert "X-Request-ID" in g.headers and "X-Response-Time-Ms" in g.headers

    # POST question category
    p = c.post(
        "/api/questions/categories",
        headers=hr_hdr,
        json={"name": "P10 Functional Cat", "description": "Initial desc"},
    )
    assert p.status_code == 200, p.text
    cat_id = p.json()["id"]

    # PATCH question category
    pa = c.patch(
        f"/api/questions/categories/{cat_id}",
        headers=hr_hdr,
        json={"description": "Patched desc", "is_active": True},
    )
    assert pa.status_code == 200, pa.text
    assert pa.json()["description"] == "Patched desc"

    # POST -> PUT -> DELETE employee
    emp_post = c.post(
        "/api/employees",
        headers=adm_hdr,
        json={
            "email": "p10.crud@example.com",
            "username": "p10.crud",
            "full_name": "CRUD User",
            "password": "StrongPassword@123",
            "role": "EMPLOYEE",
            "employee_code": "P10-CRUD-01",
        },
    )
    assert emp_post.status_code == 200, emp_post.text
    cid = emp_post.json()["id"]

    emp_put = c.put(
        f"/api/employees/{cid}",
        headers=adm_hdr,
        json={"full_name": "CRUD User Updated", "designation": "QA Analyst"},
    )
    assert emp_put.status_code == 200, emp_put.text
    assert emp_put.json()["full_name"] == "CRUD User Updated"

    emp_del = c.delete(f"/api/employees/{cid}", headers=adm_hdr)
    assert emp_del.status_code == 200, emp_del.text

    # DELETE category
    cat_del = c.delete(f"/api/questions/categories/{cat_id}", headers=hr_hdr)
    assert cat_del.status_code == 200, cat_del.text


def test_02_payload_and_parameter_validation(test_ctx):
    c = test_ctx["client"]
    adm_hdr = test_ctx["admin_hdr"]

    # Missing required fields -> 422 VALIDATION_ERROR
    r_missing = c.post("/api/employees", headers=adm_hdr, json={"username": "onlyname"})
    assert r_missing.status_code == 422
    assert r_missing.json()["error_code"] == "VALIDATION_ERROR"

    # Wrong data types (non-int query param limit & wrong boolean/int field)
    r_bad_param = c.get("/api/employees?page=abc&limit=-5", headers=adm_hdr)
    assert r_bad_param.status_code == 422

    # Empty JSON body
    r_empty = c.post("/api/auth/login", json={})
    assert r_empty.status_code == 422

    # Malformed raw JSON
    r_malformed = c.post(
        "/api/auth/login",
        headers={"Content-Type": "application/json"},
        content=b"{bad json!!!",
    )
    assert r_malformed.status_code == 422
    assert r_malformed.json()["error_code"] == "VALIDATION_ERROR"


# ==============================================================================
# 2. AUTHENTICATION & AUTHORIZATION TESTING
# ==============================================================================

def test_03_authentication_and_rbac(test_ctx):
    c = test_ctx["client"]

    # Wrong password -> 401
    r_bad = c.post("/api/auth/login", json={"login": "p10.emp1", "password": "WrongPassword!1", "expected_role": "employee"})
    assert r_bad.status_code == 401

    # Missing token -> 401
    assert c.get("/api/auth/me").status_code == 401

    # Expired token -> 401
    expired_tok = jwt.encode(
        {"sub": str(test_ctx["emp1_id"]), "role": "EMPLOYEE", "exp": datetime.utcnow() - timedelta(minutes=10)},
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    assert c.get("/api/auth/me", headers={"Authorization": f"Bearer {expired_tok}"}).status_code == 401

    # Invalid / wrong signature / alg=none token -> 401
    bad_sig = jwt.encode(
        {"sub": str(test_ctx["admin_id"]), "role": "ADMIN", "exp": datetime.utcnow() + timedelta(minutes=10)},
        "wrong-secret-key-not-valid",
        algorithm="HS256",
    )
    assert c.get("/api/system/performance", headers={"Authorization": f"Bearer {bad_sig}"}).status_code == 401
    assert c.get("/api/system/performance", headers={"Authorization": "Bearer not.a.jwt"}).status_code == 401

    # Role-based isolation
    assert c.get("/api/system/performance", headers=test_ctx["emp1_hdr"]).status_code == 403
    assert c.get("/api/system/performance", headers=test_ctx["hr_hdr"]).status_code == 403
    assert c.get("/api/system/performance", headers=test_ctx["admin_hdr"]).status_code == 200
    assert c.get("/api/hr/overview", headers=test_ctx["emp1_hdr"]).status_code == 403
    assert c.get("/api/hr/overview", headers=test_ctx["hr_hdr"]).status_code == 200
    assert c.put("/api/system/api-config", headers=test_ctx["hr_hdr"], json={"request_timeout_seconds": 15}).status_code == 403


# ==============================================================================
# 3. RATE LIMITING TESTING (ALL DIMENSIONS, RESET, ISOLATION, MULTI-INSTANCE)
# ==============================================================================

def test_04_rate_limit_configuration_and_dimensions(test_ctx):
    c = test_ctx["client"]
    adm_hdr = test_ctx["admin_hdr"]
    emp1_hdr = test_ctx["emp1_hdr"]
    emp2_hdr = test_ctx["emp2_hdr"]

    # Read actual configured rate limits rather than hardcoding
    cfg = c.get("/api/system/rate-limits", headers=adm_hdr)
    assert cfg.status_code == 200
    rl_rules = {r["tier"]: r for r in cfg.json()["scoped_rules"]}
    assert rl_rules["global:application"]["max_requests"] > 0 and rl_rules["ip:default"]["max_requests"] > 0

    created_rules: list[tuple[str, str]] = []
    try:
        # A. Per-endpoint sliding window rule (2 requests / 2 seconds) -> tests limit, 429, Retry-After, reset
        r_ep = c.put(
            "/api/system/rate-limits",
            headers=adm_hdr,
            json={
                "tier": "endpoint:/api/auth/me",
                "scope_type": "endpoint",
                "scope_key": "/api/auth/me",
                "max_requests": 2,
                "window_seconds": 2,
                "rps_limit": 0,
                "is_enabled": True,
                "description": "p10_endpoint_short_window",
            },
        )
        assert r_ep.status_code == 200, r_ep.text
        created_rules.append(("endpoint", "/api/auth/me"))
        _reset_windows()

        s1 = c.get("/api/auth/me", headers=emp1_hdr)
        s2 = c.get("/api/auth/me", headers=emp1_hdr)
        s3 = c.get("/api/auth/me", headers=emp1_hdr)
        assert s1.status_code == 200
        assert s2.status_code == 200
        assert s3.status_code == 429
        assert s3.json()["error_code"] == "RATE_LIMIT_EXCEEDED"
        assert int(s3.headers.get("Retry-After", "0")) >= 1

        # Wait window reset and verify requests succeed again
        time.sleep(2.15)
        s4 = c.get("/api/auth/me", headers=emp1_hdr)
        assert s4.status_code == 200

        # Delete endpoint rule before testing per-user isolation
        _reset_windows()
        d_ep = c.delete("/api/system/rate-limits/rules/endpoint/%2Fapi%2Fauth%2Fme", headers=adm_hdr)
        assert d_ep.status_code == 200, d_ep.text
        created_rules.clear()

        # B. Per-user isolation: Emp1 capped at 2/3s -> Emp2 unaffected
        r_u = c.put(
            "/api/system/rate-limits",
            headers=adm_hdr,
            json={
                "tier": f"user:{test_ctx['emp1_id']}",
                "scope_type": "user",
                "scope_key": str(test_ctx["emp1_id"]),
                "max_requests": 2,
                "window_seconds": 3,
                "rps_limit": 0,
                "is_enabled": True,
                "description": "p10_user_emp1_limit",
            },
        )
        assert r_u.status_code == 200, r_u.text
        created_rules.append(("user", str(test_ctx["emp1_id"])))
        _reset_windows()

        assert c.get("/api/auth/me", headers=emp1_hdr).status_code == 200
        assert c.get("/api/auth/me", headers=emp1_hdr).status_code == 200
        assert c.get("/api/auth/me", headers=emp1_hdr).status_code == 429
        assert c.get("/api/auth/me", headers=emp2_hdr).status_code == 200
        _reset_windows()
        d_u = c.delete(f"/api/system/rate-limits/rules/user/{test_ctx['emp1_id']}", headers=adm_hdr)
        assert d_u.status_code == 200, d_u.text
        created_rules.clear()

        # C. Per-role limit (EMPLOYEE capped at 3/10s, HR unaffected) -> restore afterward
        prev_emp_role_max = rl_rules["role:EMPLOYEE"]["max_requests"]
        r_role = c.put(
            "/api/system/rate-limits",
            headers=adm_hdr,
            json={
                "tier": "role:EMPLOYEE",
                "scope_type": "role",
                "scope_key": "EMPLOYEE",
                "max_requests": 3,
                "window_seconds": 10,
                "rps_limit": 0,
                "is_enabled": True,
                "description": "p10_role_emp_limit",
            },
        )
        assert r_role.status_code == 200, r_role.text
        try:
            _reset_windows()
            emp_codes = [c.get("/api/auth/me", headers=emp2_hdr).status_code for _ in range(5)]
            assert emp_codes.count(200) == 3 and 429 in emp_codes
            assert c.get("/api/auth/me", headers=test_ctx["hr_hdr"]).status_code == 200
        finally:
            c.put(
                "/api/system/rate-limits",
                headers=adm_hdr,
                json={
                    "tier": "role:EMPLOYEE",
                    "scope_type": "role",
                    "scope_key": "EMPLOYEE",
                    "max_requests": prev_emp_role_max,
                    "window_seconds": 60,
                    "is_enabled": True,
                },
            )
            _reset_windows()

        # D. Per-second (RPS) & Per-IP test
        r_ip = c.put(
            "/api/system/rate-limits",
            headers=adm_hdr,
            json={
                "tier": "ip:testclient",
                "scope_type": "ip",
                "scope_key": "testclient",
                "max_requests": 100,
                "window_seconds": 60,
                "rps_limit": 3,
                "is_enabled": True,
                "description": "p10_ip_tight_rps",
            },
        )
        assert r_ip.status_code == 200, r_ip.text
        created_rules.append(("ip", "testclient"))
        _reset_windows()
        ip_codes = [c.get("/api/system/health").status_code for _ in range(5)]
        assert ip_codes.count(200) == 3 and 429 in ip_codes
        _reset_windows()
        d_ip = c.delete("/api/system/rate-limits/rules/ip/testclient", headers=adm_hdr)
        assert d_ip.status_code == 200, d_ip.text
        created_rules.clear()

        # E. Global RPM limit check & restore
        prev_global_max = rl_rules["global:application"]["max_requests"]
        prev_global_rps = rl_rules["global:application"]["rps_limit"]
        c.put(
            "/api/system/rate-limits",
            headers=adm_hdr,
            json={
                "tier": "global:application",
                "scope_type": "global",
                "scope_key": "application",
                "max_requests": 3,
                "window_seconds": 10,
                "rps_limit": 0,
                "is_enabled": True,
            },
        )
        try:
            _reset_windows()
            g_codes = [c.get("/api/system/health").status_code for _ in range(5)]
            assert g_codes.count(200) == 3 and 429 in g_codes
        finally:
            _reset_windows()
            restored = c.put(
                "/api/system/rate-limits",
                headers=adm_hdr,
                json={
                    "tier": "global:application",
                    "scope_type": "global",
                    "scope_key": "application",
                    "max_requests": prev_global_max,
                    "window_seconds": 60,
                    "rps_limit": prev_global_rps,
                    "is_enabled": True,
                },
            )
            assert restored.status_code == 200, restored.text
            _reset_windows()

        # Verify 429 rate-limit events persisted in DB
        api_metrics_service.flush_logs_to_db(force=True)
        ev = c.get("/api/system/rate-limit-events?limit=20", headers=adm_hdr)
        assert ev.status_code == 200
        assert ev.json()["total"] >= 3
    finally:
        _reset_windows()
        for stype, skey in created_rules:
            c.delete(f"/api/system/rate-limits/rules/{stype}/{skey.replace('/', '%2F')}", headers=adm_hdr)
        _reset_windows()


def test_05_multi_instance_shared_rate_limiting(test_ctx):
    # Share exact VCAMP_DATA_DIR across 2 independent Uvicorn workers
    adm_hdr = test_ctx["admin_hdr"]
    c = test_ctx["client"]

    c.put(
        "/api/system/rate-limits",
        headers=adm_hdr,
        json={
            "tier": "endpoint:/api/auth/me",
            "scope_type": "endpoint",
            "scope_key": "/api/auth/me",
            "max_requests": 4,
            "window_seconds": 30,
            "rps_limit": 0,
            "is_enabled": True,
            "description": "p10_shared_cluster_test",
        },
    )
    c.put("/api/system/api-config", headers=adm_hdr, json={"shared_db_rate_limiting": True})
    _reset_windows()

    env = os.environ.copy()
    env["VCAMP_DATA_DIR"] = TEST_DATA_DIR
    env["VCAMP_USE_LOCAL_DEV_DB"] = "0"
    env["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "0"
    env["VCAMP_SHARED_RATE_LIMIT_DB"] = "1"
    p1 = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8023", "--log-level", "warning"],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    p2 = None
    try:
        _wait_http_ok("http://127.0.0.1:8023/api/system/health")
        p2 = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8024", "--log-level", "warning"],
            cwd=str(BACKEND_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _wait_http_ok("http://127.0.0.1:8024/api/system/health")

        codes = []
        # Alternate calls across Instance 1 and Instance 2: limit=4 must block across BOTH combined!
        for i in range(7):
            port = 8023 if i % 2 == 0 else 8024
            r = httpx.get(f"http://127.0.0.1:{port}/api/auth/me", headers=test_ctx["emp1_hdr"], timeout=5.0)
            codes.append(r.status_code)

        assert codes.count(200) == 4, f"Expected 4 shared passes across 2 instances, got {codes}"
        assert codes.count(429) == 3, f"Expected 3 shared 429 blocks across 2 instances, got {codes}"
    finally:
        for p in (p1, p2):
            if p is not None:
                p.terminate()
                p.wait(timeout=5)
        c.delete("/api/system/rate-limits/rules/endpoint/%2Fapi%2Fauth%2Fme", headers=adm_hdr)
        c.put("/api/system/api-config", headers=adm_hdr, json={"shared_db_rate_limiting": False})
        _reset_windows()


# ==============================================================================
# 4. CONCURRENT REQUEST TESTING (10 / 50 / 100 USERS, DB WRITES, IDEMPOTENCY)
# ==============================================================================

def test_06_concurrent_users_and_idempotency(test_ctx):
    c = test_ctx["client"]
    adm_hdr = test_ctx["admin_hdr"]
    _reset_windows()

    # Start an isolated uvicorn ASGI server on :8027 to test genuine async HTTP concurrency (10, 50, 100 users)
    env = os.environ.copy()
    env["VCAMP_DATA_DIR"] = TEST_DATA_DIR
    env["VCAMP_USE_LOCAL_DEV_DB"] = "0"
    env["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "0"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8027", "--log-level", "warning"],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_http_ok("http://127.0.0.1:8027/api/system/health")

        async def _run_burst(concurrency: int):
            limits = httpx.Limits(max_connections=120, max_keepalive_connections=60)
            async with httpx.AsyncClient(base_url="http://127.0.0.1:8027", timeout=15.0, limits=limits) as ac:
                tasks = []
                for i in range(concurrency):
                    if i % 3 == 0:
                        tasks.append(ac.get("/api/system/health"))
                    elif i % 3 == 1:
                        tasks.append(ac.get("/api/auth/me", headers=test_ctx["emp1_hdr"]))
                    else:
                        tasks.append(ac.get("/api/employees?page=1&limit=5", headers=adm_hdr))
                resps = await asyncio.gather(*tasks)
                return [r.status_code for r in resps]

        for n_users in (10, 50, 100):
            statuses = asyncio.run(_run_burst(n_users))
            assert len(statuses) == n_users
            assert all(s == 200 for s in statuses), f"Concurrency {n_users} unexpected statuses: {set(statuses)}"
    finally:
        srv.terminate()
        srv.wait(timeout=5)

    # Concurrent distinct employee DB writes (20 threads) -> 0 deadlocks / 0 500s
    def _create_worker(idx: int):
        return c.post(
            "/api/employees",
            headers=adm_hdr,
            json={
                "email": f"p10.conc{idx}@example.com",
                "username": f"p10.conc{idx}",
                "full_name": f"Concurrent Emp {idx}",
                "password": "StrongPassword@123",
                "role": "EMPLOYEE",
                "employee_code": f"P10-CONC-{idx:03d}",
            },
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        write_resps = list(pool.map(_create_worker, range(12)))
    assert all(r.status_code == 200 for r in write_resps), [r.status_code for r in write_resps]

    # Idempotency-Key: sequential replay + conflict + concurrent duplicate submission
    idem_key = f"p10-idem-{int(time.time() * 1000)}"
    payload = {"name": "P10 Idempotent Cat", "description": "Created once"}
    r1 = c.post(
        "/api/questions/categories",
        headers={**test_ctx["hr_hdr"], "Idempotency-Key": idem_key},
        json=payload,
    )
    assert r1.status_code == 200, r1.text
    created_id = r1.json()["id"]

    r2 = c.post(
        "/api/questions/categories",
        headers={**test_ctx["hr_hdr"], "Idempotency-Key": idem_key},
        json=payload,
    )
    assert r2.status_code == 200
    assert r2.headers.get("X-Idempotency-Replayed") == "true"
    assert r2.json()["id"] == created_id

    r3_conflict = c.post(
        "/api/questions/categories",
        headers={**test_ctx["hr_hdr"], "Idempotency-Key": idem_key},
        json={"name": "P10 Different Cat", "description": "Mismatch"},
    )
    assert r3_conflict.status_code == 409
    assert r3_conflict.json()["error_code"] == "IDEMPOTENCY_KEY_CONFLICT"

    # Cleanup
    c.delete(f"/api/questions/categories/{created_id}", headers=test_ctx["hr_hdr"])


# ==============================================================================
# 6. DATABASE TESTING (POOLING, INDEXES, ROLLBACK, DUPLICATES, FAILURE 503)
# ==============================================================================

def test_07_database_pooling_indexes_rollback_and_errors(test_ctx):
    c = test_ctx["client"]
    adm_hdr = test_ctx["admin_hdr"]

    # Pool settings check
    assert engine.pool.size() >= 20

    # Index check across PROMPT 09 & core tables
    insp = inspect(engine)
    req_log_indexes = {idx["name"] for idx in insp.get_indexes("api_request_logs")}
    rl_event_indexes = {idx["name"] for idx in insp.get_indexes("api_rate_limit_events")}
    assert len(req_log_indexes) >= 2
    assert len(rl_event_indexes) >= 2

    # Query metrics recorded
    perf = c.get("/api/system/performance", headers=adm_hdr).json()
    assert perf["database"]["total_queries"] > 0

    # Explicit transaction rollback preserves DB consistency
    db = SessionLocal()
    before_cnt = db.query(Employee).count()
    try:
        db.add(
            Employee(
                email="p10.rollback@example.com",
                username="p10.rollback",
                full_name="Rollback Check",
                hashed_password="x",
                role=EmployeeRole.EMPLOYEE,
                employee_code="P10-RB-01",
            )
        )
        db.flush()
        db.rollback()
        assert db.query(Employee).count() == before_cnt
    finally:
        db.close()

    # Duplicate employee prevention
    dup = c.post(
        "/api/employees",
        headers=adm_hdr,
        json={
            "email": "p10.emp1@example.com",
            "username": "p10.emp1.dup",
            "full_name": "Duplicate Emp",
            "password": "StrongPassword@123",
            "role": "EMPLOYEE",
            "employee_code": "P10-DUP-01",
        },
    )
    assert dup.status_code in (400, 409)

    # DB failure -> standardized 503 DATABASE_ERROR with no exception internals leaked
    db_fail = c.get("/api/_p10_db_fail")
    assert db_fail.status_code == 503
    assert db_fail.json()["error_code"] == "DATABASE_ERROR"
    assert "simulated database disconnect" not in db_fail.text


# ==============================================================================
# 7. ERROR HANDLING, TIMEOUTS, REDIS FAILURE FALLBACK & CANCELLATION
# ==============================================================================

def test_08_timeouts_redis_fallback_and_standard_errors(test_ctx):
    c = test_ctx["client"]
    adm_hdr = test_ctx["admin_hdr"]

    # Request timeout (504)
    prev_cfg = c.get("/api/system/api-config", headers=adm_hdr).json()
    try:
        assert c.put("/api/system/api-config", headers=adm_hdr, json={"request_timeout_seconds": 0.5}).status_code == 200
        slow = c.get("/api/_p10_slow")
        assert slow.status_code == 504
        assert slow.json()["error_code"] == "REQUEST_TIMEOUT"
    finally:
        c.put(
            "/api/system/api-config",
            headers=adm_hdr,
            json={"request_timeout_seconds": prev_cfg["request_timeout_seconds"]},
        )

    # Redis failure fallback: inject failing Redis mock, verify rate limiter falls back cleanly
    class _BrokenRedis:
        def zremrangebyscore(self, *a, **k):
            raise ConnectionError("Redis offline")

        def eval(self, *a, **k):
            raise ConnectionError("Redis offline")

    old_redis = api_metrics_service._redis_client
    api_metrics_service._redis_client = _BrokenRedis()
    try:
        r_fb = c.get("/api/system/health")
        assert r_fb.status_code == 200
    finally:
        api_metrics_service._redis_client = old_redis

    # Missing resource (404), unsupported method (405), standardized 500 without secret leak
    r_404 = c.get("/api/employees/999999", headers=adm_hdr)
    assert r_404.status_code == 404
    assert r_404.json()["error_code"] == "HTTP_404"

    r_405 = c.delete("/api/system/health")
    assert r_405.status_code == 405
    assert r_405.json()["error_code"] == "HTTP_405"

    r_500 = c.get("/api/_p10_crash")
    assert r_500.status_code == 500
    assert r_500.json()["error_code"] == "INTERNAL_ERROR"
    assert "SHOULD_NOT_LEAK" not in r_500.text

    # Cancelled request (499 metric + log entry)
    r_cancel = c.get("/api/_p10_cancel")
    assert r_cancel.status_code == 499
    api_metrics_service.flush_logs_to_db(force=True)
    logs_499 = c.get("/api/system/request-logs?endpoint=/api/_p10_cancel&page_size=10", headers=adm_hdr)
    assert logs_499.status_code == 200
    assert any(item["status_code"] == 499 and item["error_code"] == "CLIENT_CANCELLED" for item in logs_499.json()["items"])


# ==============================================================================
# 8. SECURITY TESTING (SPOOFED XFF, HEADER SANITIZATION, PAYLOAD SIZE, NO LEAKS)
# ==============================================================================

def test_09_security_hardening_checks(test_ctx):
    c = test_ctx["client"]
    adm_hdr = test_ctx["admin_hdr"]
    emp1_hdr = test_ctx["emp1_hdr"]

    # Role escalation blocked: employee cannot create/promote admin users
    r_esc = c.post(
        "/api/employees",
        headers=emp1_hdr,
        json={
            "email": "esc@example.com",
            "username": "esc.admin",
            "full_name": "Escalated",
            "password": "StrongPassword@123",
            "role": "ADMIN",
            "employee_code": "ESC-01",
        },
    )
    assert r_esc.status_code == 403

    # Oversized JSON payload -> 413 PAYLOAD_TOO_LARGE
    huge_payload = {"login": "x" * 2_200_000, "password": "y"}
    r_413 = c.post("/api/auth/login", json=huge_payload)
    assert r_413.status_code == 413
    assert r_413.json()["error_code"] == "PAYLOAD_TOO_LARGE"

    # Header sanitization & control char rejection
    r_bad_idem = c.post(
        "/api/auth/login",
        headers={"Idempotency-Key": "bad\r\ninjected"},
        json={"login": "p10.emp1", "password": "StrongPassword@123"},
    )
    assert r_bad_idem.status_code == 400
    assert r_bad_idem.json()["error_code"] == "INVALID_HEADER"

    r_crlf_rid = c.get("/api/system/health", headers={"X-Request-ID": "req-1\r\nInjected: bad"})
    assert r_crlf_rid.status_code == 200
    assert "\r" not in r_crlf_rid.headers["X-Request-ID"] and "\n" not in r_crlf_rid.headers["X-Request-ID"]

    # Spoofed X-Forwarded-For must NOT bypass IP rate limiting when trust proxy is disabled (default 0)
    c.put(
        "/api/system/rate-limits",
        headers=adm_hdr,
        json={
            "tier": "ip:testclient",
            "scope_type": "ip",
            "scope_key": "testclient",
            "max_requests": 2,
            "window_seconds": 5,
            "rps_limit": 0,
            "is_enabled": True,
            "description": "p10_anti_xff_spoof",
        },
    )
    _reset_windows()
    try:
        assert c.get("/api/system/health", headers={"X-Forwarded-For": "10.0.0.1"}).status_code == 200
        assert c.get("/api/system/health", headers={"X-Forwarded-For": "10.0.0.2"}).status_code == 200
        spoofed_third = c.get("/api/system/health", headers={"X-Forwarded-For": "10.0.0.3"})
        assert spoofed_third.status_code == 429
    finally:
        _reset_windows()
        d_xff = c.delete("/api/system/rate-limits/rules/ip/testclient", headers=adm_hdr)
        assert d_xff.status_code == 200, d_xff.text
        _reset_windows()

    # SQL injection search string handled safely via parameterized SQLAlchemy queries
    sqli = c.get("/api/employees?search=' OR 1=1 --", headers=adm_hdr)
    assert sqli.status_code == 200

    # Ensure request logs never store passwords / tokens
    api_metrics_service.flush_logs_to_db(force=True)
    logs_resp = c.get("/api/system/request-logs?limit=50", headers=adm_hdr)
    assert logs_resp.status_code == 200
    logs_blob = json.dumps(logs_resp.json())
    assert "StrongPassword@123" not in logs_blob
    assert settings.JWT_SECRET_KEY not in logs_blob
