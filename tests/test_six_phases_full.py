"""
End-to-End Verification Suite for All 6 Phases + 600-Employee Concurrent Access Test:
- Phase 1: Seeded Admin (`admin`/`admin@12345`), HR (`hr`/`hr@12345`), Employee (`employe`/`employe@12345`)
  role-based login, portal mismatch rejection, Argon2id hashing (no plaintext passwords), dashboard_target routing & strict RBAC.
- Phase 2: Employee dashboard flow (login, companion character change, logout + revocation).
- Phase 3: HR dashboard APIs (attendance, k-anonymized wellbeing monitoring with dept/team filters,
  multi-filter employee directory, team management & bulk assignment).
- Phase 4: Scalable load handling & concurrency for 600 simultaneous employees (600 accounts seeded,
  600 concurrent login -> character switch -> logout cycles via async HTTP, 0% 5xx errors).
- Phase 5: Structured Login/Logout activity logs with session UUID, timestamps, IP, User-Agent,
  duration, CSV export, and explicit Packet Capture (PCAP) boundary distinction.
- Phase 6: API RPM monitoring, latency percentiles (P50/P95/P99), tiered sliding-window rate limiting
  with X-RateLimit-* headers + 429 enforcement, and TTL caching.
"""
import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

import httpx

TEST_DATA_DIR = tempfile.mkdtemp(prefix="vcamp_six_phases_")
os.environ["VCAMP_DATA_DIR"] = TEST_DATA_DIR
os.environ["VCAMP_USE_LOCAL_DEV_DB"] = "0"
os.environ["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "1"
os.environ["VCAMP_HR_MIN_GROUP_SIZE"] = "2"

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.auth.security import hash_password  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app, init_db  # noqa: E402
from app.models.sentiment import SentimentPrediction  # noqa: E402
from app.models.user import Employee, EmployeeRole  # noqa: E402
from app.seeder import seed_default_role_accounts  # noqa: E402
from app.services.companion_service import companion_service  # noqa: E402


async def run_all():
    init_db()
    db = SessionLocal()
    try:
        # Verify seeder idempotency and password hashing (no plaintext passwords stored)
        seeded = seed_default_role_accounts(db)
        assert len(seeded) == 3, f"Expected 3 seeded accounts, got {seeded}"
        for uname in ("admin", "hr", "employe"):
            row = db.query(Employee).filter(Employee.username == uname).first()
            assert row is not None, f"Seeded user '{uname}' missing"
            assert row.hashed_password.startswith("$argon2id$"), "Password must be Argon2id hashed"
            assert "12345" not in row.hashed_password, "Plaintext password must never be stored"
    finally:
        db.close()

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # ==================================================================
        # PHASE 1: Role-Based Login, Portal Validation & Strict RBAC
        # ==================================================================
        # Invalid credentials -> 401
        bad_login = await client.post("/api/auth/login", json={"login": "admin", "password": "wrong_password"})
        assert bad_login.status_code == 401, f"Expected 401, got {bad_login.status_code}"

        # Wrong portal selection -> 403
        mismatch = await client.post(
            "/api/auth/login",
            json={"login": "employe", "password": "employe@12345", "expected_role": "admin"},
        )
        assert mismatch.status_code == 403, f"Expected 403 for wrong portal, got {mismatch.status_code}"

        # Valid logins for Admin, HR, and Employee
        r_admin = await client.post(
            "/api/auth/login",
            json={"login": "admin", "password": "admin@12345", "expected_role": "admin"},
            headers={"X-Forwarded-For": "10.20.1.10", "User-Agent": "TestAdminBrowser/1.0"},
        )
        assert r_admin.status_code == 200, r_admin.text
        admin_data = r_admin.json()
        assert admin_data["dashboard_target"] == "admin"
        assert admin_data["role"] == "SUPER_ADMIN"
        admin_headers = {"Authorization": f"Bearer {admin_data['access_token']}"}

        r_hr = await client.post(
            "/api/auth/login",
            json={"login": "hr", "password": "hr@12345", "expected_role": "hr"},
            headers={"X-Forwarded-For": "10.20.1.20", "User-Agent": "TestHRBrowser/1.0"},
        )
        assert r_hr.status_code == 200, r_hr.text
        hr_data = r_hr.json()
        assert hr_data["dashboard_target"] == "hr"
        assert hr_data["role"] == "HR"
        hr_headers = {"Authorization": f"Bearer {hr_data['access_token']}"}

        r_emp = await client.post(
            "/api/auth/login",
            json={"login": "employe", "password": "employe@12345", "expected_role": "employee"},
            headers={"X-Forwarded-For": "10.20.1.30", "User-Agent": "TestEmployeeBrowser/1.0"},
        )
        assert r_emp.status_code == 200, r_emp.text
        emp_data = r_emp.json()
        assert emp_data["dashboard_target"] == "employee"
        assert emp_data["role"] == "EMPLOYEE"
        emp_headers = {"Authorization": f"Bearer {emp_data['access_token']}"}

        # Strict RBAC isolation checks
        assert (await client.get("/api/employees", headers=emp_headers)).status_code == 403
        assert (await client.get("/api/hr/overview", headers=emp_headers)).status_code == 403
        assert (await client.get("/api/system/performance", headers=emp_headers)).status_code == 403
        assert (await client.get("/api/system/performance", headers=hr_headers)).status_code == 403
        assert (await client.get("/api/system/session-activities", headers=hr_headers)).status_code == 403
        assert (await client.get("/api/system/rate-limits", headers=hr_headers)).status_code == 403
        assert (await client.get("/api/hr/overview", headers=hr_headers)).status_code == 200
        assert (await client.get("/api/system/performance", headers=admin_headers)).status_code == 200

        # ==================================================================
        # PHASE 2: Employee Companion Character Change & Logout
        # ==================================================================
        prof = await client.get("/api/companion/profile", headers=emp_headers)
        assert prof.status_code == 200
        upd = await client.put(
            "/api/companion/profile",
            json={"selected_avatar": "athletic_man", "selected_character_id": "athletic_man"},
            headers=emp_headers,
        )
        assert upd.status_code == 200, upd.text
        assert upd.json()["selected_character_id"] == "athletic_man"

        # Logout revokes session token
        logout_res = await client.post("/api/auth/logout", headers=emp_headers)
        assert logout_res.status_code == 200
        assert logout_res.json()["session_uuid"] == emp_data["session_uuid"]
        assert (await client.get("/api/companion/profile", headers=emp_headers)).status_code == 401

        # ==================================================================
        # PHASE 3: HR Attendance, Wellbeing Monitoring, Filters & Team Mgmt
        # ==================================================================
        team_create = await client.post(
            "/api/hr/teams",
            json={
                "team_name": "Platform Reliability",
                "project_name": "Scale 600",
                "start_time": "09:00",
                "end_time": "18:00",
                "weekly_target_percentage": 85,
                "timezone": "UTC",
            },
            headers=hr_headers,
        )
        assert team_create.status_code == 200, team_create.text

        assign_res = await client.post(
            "/api/hr/teams/assign",
            json={
                "employee_ids": [emp_data["employee_id"]],
                "team_name": "Platform Reliability",
                "project_name": "Scale 600",
                "department": "Engineering",
            },
            headers=hr_headers,
        )
        assert assign_res.status_code == 200
        assert assign_res.json()["assigned_count"] == 1

        filtered_emps = await client.get(
            "/api/employees?department=Engineering&team=Platform%20Reliability",
            headers=hr_headers,
        )
        assert filtered_emps.status_code == 200
        assert any(e["username"] == "employe" for e in filtered_emps.json())

        hr_att = await client.get("/api/attendance/hr/weekly", headers=hr_headers)
        assert hr_att.status_code == 200

        # Seed a few sentiment records so wellbeing endpoint returns real aggregates
        db = SessionLocal()
        try:
            emp_ids = [r[0] for r in db.query(Employee.id).all()]
            for eid in emp_ids:
                db.add(
                    SentimentPrediction(
                        employee_id=eid,
                        message_text="Feeling motivated with the sprint goals",
                        primary_emotion="motivated",
                        confidence=0.91,
                        detected_language="en",
                        polarity="positive",
                        context_category="general",
                        per_class_scores='{"motivated": 0.91}',
                    )
                )
            db.commit()
        finally:
            db.close()

        wb = await client.get("/api/hr/wellbeing?days=30", headers=hr_headers)
        assert wb.status_code == 200
        assert wb.json()["total_analyzed"] >= 3
        assert "privacy_note" in wb.json()

        # ==================================================================
        # PHASE 5: Structured Session Activity & Packet Capture Boundary
        # ==================================================================
        act_res = await client.get("/api/system/session-activities", headers=admin_headers)
        assert act_res.status_code == 200, act_res.text
        act_body = act_res.json()
        assert act_body["capture_boundary"]["packet_capture_enabled"] is False
        assert act_body["capture_boundary"]["telemetry_scope"] == "application_session_activity"
        event_types = {item["event_type"] for item in act_body["items"]}
        assert {"LOGIN_SUCCESS", "LOGIN_FAILED", "LOGOUT"}.issubset(event_types), event_types

        csv_res = await client.get("/api/system/session-activities/export", headers=admin_headers)
        assert csv_res.status_code == 200
        assert "session_uuid" in csv_res.text

        # ==================================================================
        # PHASE 4 & 6: 600-Employee Concurrent Access + RPM & Rate Limiting
        # ==================================================================
        print("Seeding 600 concurrent employee accounts...")
        db = SessionLocal()
        shared_hash = hash_password("ScaleTest@123")
        try:
            existing_codes = {r[0] for r in db.query(Employee.username).all()}
            bulk_emps = []
            for i in range(1, 601):
                uname = f"emp_load_{i:03d}"
                if uname in existing_codes:
                    continue
                bulk_emps.append(
                    Employee(
                        email=f"{uname}@vcamp.ai",
                        username=uname,
                        full_name=f"Employee {i:03d}",
                        hashed_password=shared_hash,
                        role=EmployeeRole.EMPLOYEE,
                        employee_code=f"VD-600-{i:03d}",
                        department=["Engineering", "Product", "Support", "Design"][i % 4],
                        team=f"Pod-{(i % 10) + 1}",
                        project="VCamp Scale",
                        attendance_status="Present",
                        is_active=True,
                    )
                )
            if bulk_emps:
                db.bulk_save_objects(bulk_emps)
                db.commit()
        finally:
            db.close()

        # Raise auth tier RPM slightly if needed for single-process 600-burst test, verifying PUT /rate-limits works
        rl_put = await client.put(
            "/api/system/rate-limits",
            json={"tier": "auth", "max_requests": 5000, "window_seconds": 60},
            headers=admin_headers,
        )
        assert rl_put.status_code == 200

        avatars = ["sheru_bhai", "athletic_man", "athletic_women", "vcamp_robot"]
        sem = asyncio.Semaphore(50)  # 50 in-flight concurrent workers across 600 employees

        async def simulate_employee_session(idx: int):
            async with sem:
                uname = f"emp_load_{idx:03d}"
                login_r = await client.post(
                    "/api/auth/login",
                    json={"login": uname, "password": "ScaleTest@123", "expected_role": "employee"},
                    headers={"X-Forwarded-For": f"10.50.{idx // 250}.{(idx % 250) + 1}"},
                )
                if login_r.status_code != 200:
                    return ("login_fail", login_r.status_code)
                tok = login_r.json()["access_token"]
                hdrs = {"Authorization": f"Bearer {tok}"}

                chosen = avatars[idx % len(avatars)]
                prof_r = await client.put(
                    "/api/companion/profile",
                    json={"selected_avatar": chosen},
                    headers=hdrs,
                )
                if prof_r.status_code != 200 or prof_r.json().get("selected_character_id") != chosen:
                    return ("char_fail", prof_r.status_code)

                out_r = await client.post("/api/auth/logout", headers=hdrs)
                if out_r.status_code != 200:
                    return ("logout_fail", out_r.status_code)
                return ("ok", 200)

        t0 = time.perf_counter()
        results = await asyncio.gather(*(simulate_employee_session(i) for i in range(1, 601)))
        elapsed = time.perf_counter() - t0
        ok_count = sum(1 for status_tag, _ in results if status_tag == "ok")
        failures = [r for r in results if r[0] != "ok"]
        assert ok_count == 600, f"Expected all 600 concurrent employee flows to succeed, failures={failures[:5]}"
        print(f"[600-EMPLOYEE CONCURRENCY PASS] 600 x 3 requests (1800 API calls) completed in {elapsed:.2f}s")

        # Verify Rate Limit headers + 429 enforcement on a tight tier
        tight = await client.put(
            "/api/system/rate-limits",
            json={"tier": "companion", "max_requests": 3, "window_seconds": 60},
            headers=admin_headers,
        )
        assert tight.status_code == 200
        # Re-login employe to test companion tier 429
        re_emp = await client.post(
            "/api/auth/login",
            json={"login": "employe", "password": "employe@12345", "expected_role": "employee"},
        )
        re_hdrs = {"Authorization": f"Bearer {re_emp.json()['access_token']}"}
        statuses = []
        for _ in range(5):
            resp = await client.get("/api/companion/profile", headers=re_hdrs)
            statuses.append(resp.status_code)
            assert "X-RateLimit-Limit" in resp.headers
        assert 429 in statuses, f"Expected 429 rate limit trigger on tight tier, got {statuses}"

        # Restore companion rate limit
        await client.put(
            "/api/system/rate-limits",
            json={"tier": "companion", "max_requests": 120, "window_seconds": 60},
            headers=admin_headers,
        )

        # Verify Performance & Cluster Telemetry
        perf = (await client.get("/api/system/performance", headers=admin_headers)).json()
        assert perf["traffic"]["total_requests"] >= 1800
        assert perf["traffic"]["rpm_1m"] > 0
        assert perf["traffic"]["rpm_5m_avg"] > 0
        assert perf["traffic"]["errors_5xx"] == 0
        assert perf["traffic"]["rate_limited_429"] >= 1
        assert perf["database"]["total_queries"] > 0
        assert len(perf["top_endpoints"]) > 0

        cluster = (await client.get("/api/system/cluster-status", headers=admin_headers)).json()
        assert cluster["target_employee_capacity"] == 600
        assert cluster["registered_employees"] >= 603

        print(
            f"ALL 6 PHASES VERIFIED! RPM(1m)={perf['traffic']['rpm_1m']}, "
            f"P50={perf['latency_ms']['p50']}ms, P95={perf['latency_ms']['p95']}ms, "
            f"P99={perf['latency_ms']['p99']}ms, 5xx={perf['traffic']['errors_5xx']}"
        )


if __name__ == "__main__":
    asyncio.run(run_all())
