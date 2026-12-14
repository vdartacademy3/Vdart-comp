"""
MASTER QA AUTOMATION SUITE — Full-Stack, API, DB, Security & Analytics Verification
Covers all 10 Master Prompt sections with isolated temp database & synthetic records.
Outputs structured JSON metrics + pass/fail per module for zero-guesswork reporting.
"""
import json
import os
import sys
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

TEST_DATA_DIR = tempfile.mkdtemp(prefix="vcamp_master_qa_")
os.environ["VCAMP_DATA_DIR"] = TEST_DATA_DIR
os.environ["VCAMP_USE_LOCAL_DEV_DB"] = "0"
os.environ["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "0"

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.auth.security import create_access_token  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.migrations import run_migrations  # noqa: E402
from app.models.attendance import DailyAttendance  # noqa: E402
from app.models.hr import (  # noqa: E402
    AttendanceCorrectionRequest,
    Department,
    HRActivityLog,
    Team,
    WellbeingCheckin,
    WellbeingFollowup,
)
from app.models.user import AuditLog, Employee, EmployeeRole, EmployeeSession  # noqa: E402
from app.main import app  # noqa: E402

RESULTS: dict[str, dict[str, int]] = {}
FAILURES: list[str] = []


def check(module: str, name: str, fn):
    bucket = RESULTS.setdefault(module, {"total": 0, "passed": 0, "failed": 0})
    bucket["total"] += 1
    try:
        fn()
        bucket["passed"] += 1
    except Exception as exc:
        bucket["failed"] += 1
        FAILURES.append(f"[{module}] {name}: {exc}")


def _login(client: TestClient, login_str: str, password: str, expected_role: str | None = None):
    payload = {"login": login_str, "password": password}
    if expected_role:
        payload["expected_role"] = expected_role
    return client.post("/api/auth/login", json=payload)


def run_all():
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    client = TestClient(app)

    # Bootstrap Super Admin
    sa_reg = client.post(
        "/api/auth/register",
        json={
            "email": "sa@example.com",
            "username": "qa.superadmin",
            "full_name": "QA Super Admin",
            "password": "StrongPassword@123",
            "employee_code": "QA-SA-001",
            "department": "Executive",
            "designation": "Super Admin",
        },
    )
    assert sa_reg.status_code == 200, sa_reg.text
    sa_hdrs = {"Authorization": f"Bearer {sa_reg.json()['access_token']}"}

    # Provision HR & Admin accounts
    hr_user = client.post(
        "/api/employees",
        headers=sa_hdrs,
        json={
            "email": "hr@example.com",
            "username": "qa.hr",
            "full_name": "QA HR Manager",
            "password": "StrongPassword@123",
            "role": "HR",
            "employee_code": "QA-HR-001",
            "department": "People Ops",
            "designation": "HR Lead",
            "team": "HR Core",
        },
    ).json()
    admin_user = client.post(
        "/api/employees",
        headers=sa_hdrs,
        json={
            "email": "admin@example.com",
            "username": "qa.admin",
            "full_name": "QA Platform Admin",
            "password": "StrongPassword@123",
            "role": "ADMIN",
            "employee_code": "QA-AD-001",
            "department": "IT Ops",
            "designation": "Platform Admin",
        },
    ).json()

    hr_login_resp = _login(client, "qa.hr", "StrongPassword@123", "hr")
    assert hr_login_resp.status_code == 200, hr_login_resp.text
    hr_hdrs = {"Authorization": f"Bearer {hr_login_resp.json()['access_token']}"}
    admin_hdrs = {"Authorization": f"Bearer {_login(client, 'qa.admin', 'StrongPassword@123', 'admin').json()['access_token']}"}

    # =========================================================================
    # 1. AUTHENTICATION TESTS
    # =========================================================================
    check("Authentication", "HR login valid credentials", lambda: (
        assert_eq(hr_login_resp.json()["role"], "HR"),
        assert_eq(hr_login_resp.json()["dashboard_target"], "hr"),
    ))
    check("Authentication", "Incorrect credentials return 401", lambda: (
        assert_eq(_login(client, "qa.hr", "WrongPass@999", "hr").status_code, 401),
    ))
    check("Authentication", "Empty/blank username & password validation", lambda: (
        assert_in(_login(client, "", "", "hr").status_code, (400, 422)),
        assert_in(_login(client, "   ", "   ", "hr").status_code, (400, 422)),
    ))
    check("Authentication", "HR blocked from Admin login portal (403)", lambda: (
        assert_eq(_login(client, "qa.hr", "StrongPassword@123", "admin").status_code, 403),
    ))
    check("Authentication", "Unauthorized API access blocked (401)", lambda: (
        assert_eq(client.get("/api/employees").status_code, 401),
        assert_eq(client.get("/api/hr/overview").status_code, 401),
        assert_eq(client.get("/api/auth/me").status_code, 401),
    ))
    check("Authentication", "Expired JWT session rejected (401)", lambda: (
        assert_eq(
            client.get(
                "/api/auth/me",
                headers={"Authorization": f"Bearer {create_access_token({'sub': str(hr_user['id']), 'role': 'HR'}, expires_delta=timedelta(minutes=-5))}"},
            ).status_code,
            401,
        ),
    ))

    def _test_logout_revocation():
        tok_r = _login(client, "qa.hr", "StrongPassword@123", "hr")
        hdr = {"Authorization": f"Bearer {tok_r.json()['access_token']}"}
        assert client.get("/api/auth/me", headers=hdr).status_code == 200
        lo = client.post("/api/auth/logout", headers=hdr)
        assert lo.status_code == 200
        assert client.get("/api/auth/me", headers=hdr).status_code == 401

    check("Authentication", "Logout revokes session token cleanly", _test_logout_revocation)
    check("Authentication", "HR cannot access Admin-only system telemetry or roles", lambda: (
        assert_eq(client.get("/api/system/performance", headers=hr_hdrs).status_code, 403),
        assert_eq(client.put("/api/system/rate-limits", headers=hr_hdrs, json={}).status_code, 403),
        assert_eq(client.delete(f"/api/employees/{admin_user['id']}", headers=hr_hdrs).status_code, 403),
    ))

    # =========================================================================
    # 2. EMPLOYEE MANAGEMENT TESTS + DB PERSISTENCE
    # =========================================================================
    created_emps = []

    def _create_valid_emp():
        r = client.post(
            "/api/employees",
            headers=hr_hdrs,
            json={
                "email": "kavya@example.com",
                "username": "kavya.n",
                "full_name": "Kavya Nair",
                "password": "StrongPassword@123",
                "employee_code": "QA-ENG-101",
                "department": "Engineering",
                "designation": "Staff Engineer",
                "team": "Alpha Core",
                "project": "Apollo",
                "employment_status": "Active",
                "joining_date": "2024-02-01",
                "phone": "+1-555-234-5678",
                "attendance_status": "Present",
            },
        )
        assert r.status_code == 200, r.text
        created_emps.append(r.json())
        db = SessionLocal()
        try:
            row = db.query(Employee).filter(Employee.employee_code == "QA-ENG-101").first()
            assert row is not None and row.full_name == "Kavya Nair"
            assert row.phone == "+1-555-234-5678"
        finally:
            db.close()

    check("Employee Management", "Create employee & verify DB row", _create_valid_emp)
    check("Employee Management", "Duplicate employee_code rejected", lambda: (
        assert_in(
            client.post("/api/employees", headers=hr_hdrs, json={
                "email": "x1@example.com", "username": "x1.u", "full_name": "Dup Code",
                "password": "StrongPassword@123", "employee_code": "QA-ENG-101",
            }).status_code,
            (400, 409),
        ),
    ))
    check("Employee Management", "Duplicate email & username rejected", lambda: (
        assert_eq(
            client.post("/api/employees", headers=hr_hdrs, json={
                "email": "kavya@example.com", "username": "kavya.dup", "full_name": "Dup Email",
                "password": "StrongPassword@123",
            }).status_code,
            400,
        ),
        assert_eq(
            client.post("/api/employees", headers=hr_hdrs, json={
                "email": "kavyadup@example.com", "username": "kavya.n", "full_name": "Dup User",
                "password": "StrongPassword@123",
            }).status_code,
            400,
        ),
    ))
    check("Employee Management", "Invalid email, invalid phone, missing mandatory fields rejected", lambda: (
        assert_eq(
            client.post("/api/employees", headers=hr_hdrs, json={
                "email": "not-an-email", "username": "badmail", "full_name": "Bad Email",
                "password": "StrongPassword@123",
            }).status_code,
            422,
        ),
        assert_eq(
            client.post("/api/employees", headers=hr_hdrs, json={
                "email": "badphone@example.com", "username": "badphone", "full_name": "Bad Phone",
                "password": "StrongPassword@123", "phone": "abc!@#bad",
            }).status_code,
            400,
        ),
        assert_eq(
            client.post("/api/employees", headers=hr_hdrs, json={
                "email": "noname@example.com", "username": "noname", "full_name": "",
                "password": "StrongPassword@123",
            }).status_code,
            422,
        ),
    ))

    # Second & Third employees
    e2 = client.post(
        "/api/employees",
        headers=hr_hdrs,
        json={
            "email": "aravind@example.com", "username": "aravind.v", "full_name": "Aravind Verma",
            "password": "StrongPassword@123", "employee_code": "QA-ENG-102",
            "department": "Engineering", "designation": "Backend Dev", "team": "Alpha Core",
            "joining_date": "2024-06-15", "employment_status": "Probation", "phone": "+1-555-234-0002",
        },
    ).json()
    e3 = client.post(
        "/api/employees",
        headers=hr_hdrs,
        json={
            "email": "divya@example.com", "username": "divya.s", "full_name": "Divya Sharma",
            "password": "StrongPassword@123", "employee_code": "QA-QA-201",
            "department": "Quality", "designation": "QA Architect", "team": "QA Shield",
            "joining_date": "2023-05-01", "employment_status": "Active", "phone": "+1-555-234-0003",
        },
    ).json()
    e1 = created_emps[0]

    def _edit_and_verify_db():
        upd = client.put(
            f"/api/employees/{e2['id']}",
            headers=hr_hdrs,
            json={"designation": "Senior Backend Dev", "employment_status": "Active", "phone": "+1-555-999-8888"},
        )
        assert upd.status_code == 200, upd.text
        db = SessionLocal()
        try:
            row = db.query(Employee).filter(Employee.id == e2["id"]).first()
            assert row.designation == "Senior Backend Dev"
            assert row.employment_status == "Active"
            assert row.phone == "+1-555-999-8888"
        finally:
            db.close()

    check("Employee Management", "Edit employee & verify DB persistence", _edit_and_verify_db)

    def _reset_pw_and_deactivate():
        e2_tok = _login(client, "aravind.v", "StrongPassword@123", "employee")
        assert e2_tok.status_code == 200
        old_hdr = {"Authorization": f"Bearer {e2_tok.json()['access_token']}"}
        rst = client.post(f"/api/employees/{e2['id']}/reset-password", headers=hr_hdrs, json={"new_password": "ResetPassword@456"})
        assert rst.status_code == 200, rst.text
        # Old token revoked & new password works
        assert client.get("/api/auth/me", headers=old_hdr).status_code == 401
        assert _login(client, "aravind.v", "ResetPassword@456", "employee").status_code == 200
        # HR deactivates employee -> login blocked
        deact = client.put(f"/api/employees/{e2['id']}", headers=hr_hdrs, json={"is_active": False})
        assert deact.status_code == 200 and deact.json()["is_active"] is False
        assert _login(client, "aravind.v", "ResetPassword@456", "employee").status_code == 400
        # Re-activate for downstream attendance/wellbeing tests
        client.put(f"/api/employees/{e2['id']}", headers=hr_hdrs, json={"is_active": True})

    check("Employee Management", "Password reset revokes session & deactivation blocks login", _reset_pw_and_deactivate)
    check("Employee Management", "View employee profile & search", lambda: (
        assert_eq(client.get(f"/api/employees/{e1['id']}/profile", headers=hr_hdrs).status_code, 200),
        assert_eq(len(client.get("/api/employees?search=Kavya", headers=hr_hdrs).json()), 1),
    ))

    # =========================================================================
    # 3. ATTENDANCE MANAGEMENT TESTS
    # =========================================================================
    e1_hdrs = {"Authorization": f"Bearer {_login(client, 'kavya.n', 'StrongPassword@123', 'employee').json()['access_token']}"}
    e2_hdrs = {"Authorization": f"Bearer {_login(client, 'aravind.v', 'ResetPassword@456', 'employee').json()['access_token']}"}
    e3_hdrs = {"Authorization": f"Bearer {_login(client, 'divya.s', 'StrongPassword@123', 'employee').json()['access_token']}"}

    def _att_checkin_out():
        # Check-out before check-in fails
        assert client.post("/api/attendance/check-out", headers=e1_hdrs, json={"timezone": "Asia/Kolkata"}).status_code == 400
        ci = client.post("/api/attendance/check-in", headers=e1_hdrs, json={"timezone": "Asia/Kolkata"})
        assert ci.status_code == 200, ci.text
        assert ci.json()["timezone"] == "Asia/Kolkata"
        # Duplicate check-in prevented
        dup_ci = client.post("/api/attendance/check-in", headers=e1_hdrs, json={"timezone": "Asia/Kolkata"})
        assert dup_ci.status_code == 409, f"Expected 409 duplicate check-in, got {dup_ci.status_code}"
        co = client.post("/api/attendance/check-out", headers=e1_hdrs, json={"timezone": "Asia/Kolkata"})
        assert co.status_code == 200, co.text
        assert co.json()["check_out_utc"] is not None

    check("Attendance", "Check-in, duplicate check-in 409 prevention & check-out", _att_checkin_out)
    check("Attendance", "Other timezone check-in (America/New_York)", lambda: (
        assert_eq(client.post("/api/attendance/check-in", headers=e2_hdrs, json={"timezone": "America/New_York"}).json()["timezone"], "America/New_York"),
    ))

    def _att_statuses_and_correction():
        # Submit historical Present/Absent/Late/Leave via DailyAttendance & correction
        yday = (date.today() - timedelta(days=1)).isoformat()
        d2 = (date.today() - timedelta(days=2)).isoformat()
        db = SessionLocal()
        try:
            db.add(DailyAttendance(employee_id=e2["id"], attendance_date=date.today() - timedelta(days=1), attendance_status="Absent", team_name="Alpha Core"))
            db.add(DailyAttendance(employee_id=e3["id"], attendance_date=date.today() - timedelta(days=2), attendance_status="On Leave", team_name="QA Shield"))
            db.add(DailyAttendance(employee_id=e3["id"], attendance_date=date.today(), attendance_status="Late", late_minutes=30, team_name="QA Shield"))
            db.commit()
        finally:
            db.close()

        # Future correction rejected
        fut = (date.today() + timedelta(days=2)).isoformat()
        assert client.post("/api/attendance/correction-requests", headers=e1_hdrs, json={
            "attendance_date": fut, "requested_status": "Present", "reason": "Future date",
        }).status_code == 400
        # Invalid status rejected
        assert client.post("/api/attendance/correction-requests", headers=e1_hdrs, json={
            "attendance_date": yday, "requested_status": "InvalidStatus", "reason": "Invalid status",
        }).status_code == 400
        # Valid correction submitted & approved by HR
        sub = client.post("/api/attendance/correction-requests", headers=e1_hdrs, json={
            "attendance_date": yday, "requested_status": "Present", "requested_working_minutes": 480,
            "timezone_name": "Asia/Kolkata", "reason": "Badge sync delay",
        })
        assert sub.status_code == 200, sub.text
        cid = sub.json()["id"]
        rev = client.post(f"/api/attendance/hr/correction-requests/{cid}/review", headers=hr_hdrs, json={"decision": "approved", "review_notes": "Confirmed"})
        assert rev.status_code == 200 and rev.json()["status"] == "approved"
        # Double review rejected
        assert client.post(f"/api/attendance/hr/correction-requests/{cid}/review", headers=hr_hdrs, json={"decision": "rejected"}).status_code == 400

    check("Attendance", "Statuses, invalid correction rejection & HR correction approval", _att_statuses_and_correction)
    check("Attendance", "History, date-based filtering & monthly report", lambda: (
        assert_ge(len(client.get("/api/attendance/my-history", headers=e1_hdrs).json()), 2),
        assert_ge(client.get(f"/api/attendance/hr/history?start_date={(date.today() - timedelta(days=3)).isoformat()}&end_date={date.today().isoformat()}", headers=hr_hdrs).json()["total"], 4),
        assert_ge(len(client.get(f"/api/attendance/hr/monthly?month={date.today().strftime('%Y-%m')}", headers=hr_hdrs).json()["rows"]), 3),
    ))

    # =========================================================================
    # 4. WELLBEING TESTS
    # =========================================================================
    check("Wellbeing", "Invalid mood/workload bounds rejected (422)", lambda: (
        assert_eq(client.post("/api/hr/wellbeing/checkins", headers=e1_hdrs, json={"mood_score": 9, "workload_level": 1, "stress_level": 1, "energy_level": 1}).status_code, 422),
        assert_eq(client.post("/api/hr/wellbeing/checkins", headers=e1_hdrs, json={"mood_score": 0, "workload_level": 3, "stress_level": 2, "energy_level": 4}).status_code, 422),
    ))

    def _wellbeing_flow():
        # Empty / below k-anonymity suppression check (1 employee -> suppressed)
        c1 = client.post("/api/hr/wellbeing/checkins", headers=e1_hdrs, json={
            "mood_score": 4, "workload_level": 3, "stress_level": 2, "energy_level": 4,
            "optional_feedback": "Good sprint balance", "wants_hr_followup": True, "is_anonymous": False,
        })
        assert c1.status_code == 200
        sup_check = client.get("/api/hr/wellbeing/checkins", headers=hr_hdrs).json()
        assert sup_check["suppressed_for_privacy"] is True and sup_check["averages"] is None

        # Employee 2 anonymous (followup stripped) & Employee 3 named -> meets k=3 threshold
        c2 = client.post("/api/hr/wellbeing/checkins", headers=e2_hdrs, json={
            "mood_score": 2, "workload_level": 5, "stress_level": 4, "energy_level": 2,
            "optional_feedback": "Too many blockers", "wants_hr_followup": True, "is_anonymous": True,
        })
        assert c2.status_code == 200 and c2.json()["wants_hr_followup"] is False
        client.post("/api/hr/wellbeing/checkins", headers=e3_hdrs, json={
            "mood_score": 5, "workload_level": 2, "stress_level": 1, "energy_level": 5, "is_anonymous": False,
        })

        full_wb = client.get("/api/hr/wellbeing/checkins", headers=hr_hdrs).json()
        assert full_wb["suppressed_for_privacy"] is False and full_wb["averages"] is not None
        req_ids = [r["employee_id"] for r in full_wb["followup_requests"]]
        assert e1["id"] in req_ids and e2["id"] not in req_ids

        # Employee history + permission restriction
        assert len(client.get("/api/hr/wellbeing/my-checkins", headers=e1_hdrs).json()["items"]) == 1
        assert client.get("/api/hr/wellbeing/checkins", headers=e1_hdrs).status_code == 403
        # Cannot create follow-up linked to anonymous checkin
        assert client.post("/api/hr/wellbeing/followups", headers=hr_hdrs, json={
            "checkin_id": c2.json()["id"], "action_notes": "Trying to deanonymize",
        }).status_code == 400
        # Valid follow-up CRUD
        fu = client.post("/api/hr/wellbeing/followups", headers=hr_hdrs, json={
            "checkin_id": c1.json()["id"], "employee_id": e1["id"], "followup_type": "1:1 Check-in",
            "action_notes": "Check sprint priorities",
        })
        assert fu.status_code == 200
        assert client.patch(f"/api/hr/wellbeing/followups/{fu.json()['id']}", headers=hr_hdrs, json={"status": "resolved"}).status_code == 200

    check("Wellbeing", "K-anonymity, anonymous privacy, feedback, history & follow-ups", _wellbeing_flow)

    # =========================================================================
    # 5. TEAM & DEPARTMENT MANAGEMENT TESTS
    # =========================================================================
    def _dept_team_crud():
        d_new = client.post("/api/hr/departments", headers=hr_hdrs, json={"name": "Security Ops", "code": "SEC", "description": "AppSec"})
        assert d_new.status_code == 200, d_new.text
        did = d_new.json()["id"]
        assert client.put(f"/api/hr/departments/{did}", headers=hr_hdrs, json={"name": "Cyber Security", "code": "SEC"}).status_code == 200
        # Deleting populated Engineering dept blocked (409)
        depts = client.get("/api/hr/departments", headers=hr_hdrs).json()
        eng_dept = next(d for d in depts if d["name"] == "Engineering")
        assert client.delete(f"/api/hr/departments/{eng_dept['id']}", headers=hr_hdrs).status_code == 409
        # Deleting empty Cyber Security dept allowed (200)
        assert client.delete(f"/api/hr/departments/{did}", headers=hr_hdrs).status_code == 200

        # Segregated teams CRUD + assign + move + remove + manager + cross-team 403
        t_dir = client.get("/api/hr/teams/directory", headers=hr_hdrs).json()
        alpha = next(t for t in t_dir if t["name"] == "Alpha Core")
        qa_team = next(t for t in t_dir if t["name"] == "QA Shield")

        # Edit team name & revert
        assert client.put(f"/api/hr/teams/{alpha['id']}", headers=hr_hdrs, json={"name": "Alpha Core v2"}).status_code == 200
        assert client.put(f"/api/hr/teams/{alpha['id']}", headers=hr_hdrs, json={"name": "Alpha Core"}).status_code == 200

        # Assign manager e1 -> e1 views Alpha Core, blocked 403 on QA Shield
        assert client.put(f"/api/hr/teams/{alpha['id']}/manager", headers=hr_hdrs, json={"manager_id": e1["id"]}).status_code == 200
        assert client.get(f"/api/hr/teams/{alpha['id']}/members", headers=e1_hdrs).status_code == 200
        assert client.get(f"/api/hr/teams/{qa_team['id']}/members", headers=e1_hdrs).status_code == 403

        # Move e3 -> Alpha Core, then remove e3 from Alpha Core
        assert client.post(f"/api/hr/teams/{alpha['id']}/move", headers=hr_hdrs, json={"employee_ids": [e3["id"]]}).json()["moved_count"] == 1
        assert client.post(f"/api/hr/teams/{alpha['id']}/remove", headers=hr_hdrs, json={"employee_ids": [e3["id"]]}).json()["removed_count"] == 1
        # Department & team attendance reports
        assert len(client.get("/api/hr/reports/department", headers=hr_hdrs).json()["departments"]) >= 2
        assert len(client.get("/api/hr/reports/team-attendance", headers=hr_hdrs).json()["teams"]) >= 2

    check("Teams & Departments", "Dept create/edit/delete guard & Team edit/assign/remove/manager/403", _dept_team_crud)

    # =========================================================================
    # 6. ANALYTICS VERIFICATION AGAINST ACTUAL DB RECORDS
    # =========================================================================
    def _verify_analytics_match_db():
        ov = client.get("/api/hr/overview", headers=hr_hdrs).json()
        db = SessionLocal()
        try:
            all_emps = db.query(Employee).all()
            expected_total = len(all_emps)
            expected_active = sum(1 for x in all_emps if x.is_active)
            expected_inactive = expected_total - expected_active
            today_recs = db.query(DailyAttendance).filter(DailyAttendance.attendance_date == date.today()).all()
            exp_present = sum(1 for r in today_recs if r.attendance_status in ("Present", "Late", "Half Day"))
            exp_absent = sum(1 for r in today_recs if r.attendance_status == "Absent")
            assert ov["headcount"]["total_employees"] == expected_total, (ov["headcount"]["total_employees"], expected_total)
            assert ov["headcount"]["active_accounts"] == expected_active
            assert ov["headcount"]["inactive_accounts"] == expected_inactive
            assert ov["attendance_snapshot"]["present_employees"] == exp_present, (ov["attendance_snapshot"]["present_employees"], exp_present)
            assert ov["attendance_snapshot"]["absent_employees"] == exp_absent
            assert sum(d["count"] for d in ov["department_headcounts"]) == expected_total
            assert sum(t["count"] for t in ov["team_headcounts"]) == expected_total
            assert ov["wellbeing_snapshot"]["checkins_30d_count"] == db.query(WellbeingCheckin).count()
        finally:
            db.close()

    check("Analytics", "Overview metrics match live SQLite DB rows 1:1", _verify_analytics_match_db)

    # =========================================================================
    # 7. DATABASE & HISTORY PRESERVATION TESTS
    # =========================================================================
    def _test_db_constraints_and_delete_history():
        db = SessionLocal()
        try:
            att_before = db.query(DailyAttendance).filter(DailyAttendance.employee_id == e1["id"]).count()
            wb_before = db.query(WellbeingCheckin).filter(WellbeingCheckin.employee_id == e1["id"]).count()
            assert att_before >= 2 and wb_before >= 1
            # Test DB unique constraint on employee_code directly
            try:
                db.add(Employee(email="u1@example.com", username="u1.dup", full_name="U1", hashed_password="x", employee_code="QA-ENG-101"))
                db.commit()
                raise AssertionError("Expected IntegrityError for duplicate employee_code")
            except IntegrityError:
                db.rollback()
        finally:
            db.close()

        # Super Admin deletes e1 who HAS history -> archives instead of destroying historical records!
        del_resp = client.delete(f"/api/employees/{e1['id']}", headers=sa_hdrs)
        assert del_resp.status_code == 200, del_resp.text
        assert del_resp.json()["history_preserved"] is True

        db = SessionLocal()
        try:
            emp_row = db.query(Employee).filter(Employee.id == e1["id"]).first()
            assert emp_row is not None and emp_row.is_active is False
            assert db.query(DailyAttendance).filter(DailyAttendance.employee_id == e1["id"]).count() == att_before
            assert db.query(WellbeingCheckin).filter(WellbeingCheckin.employee_id == e1["id"]).count() == wb_before
        finally:
            db.close()

        # Super Admin deletes brand-new employee with ZERO history -> clean delete
        unused = client.post("/api/employees", headers=hr_hdrs, json={
            "email": "unused@example.com", "username": "unused.u", "full_name": "Unused Rec",
            "password": "StrongPassword@123", "employee_code": "QA-TMP-999",
        }).json()
        del_unused = client.delete(f"/api/employees/{unused['id']}", headers=sa_hdrs)
        assert del_unused.status_code == 200 and del_unused.json()["archived"] is False

    check("Database", "Unique constraints, FK history preservation on delete/archive & transactions", _test_db_constraints_and_delete_history)

    # =========================================================================
    # 8. FILTERS & LARGE DATASET (250 SYNTHETIC EMPLOYEES)
    # =========================================================================
    def _seed_large_dataset_and_test_filters():
        db = SessionLocal()
        try:
            bulk = []
            for idx in range(250):
                bulk.append(Employee(
                    email=f"synth{idx}@example.com",
                    username=f"synth_{idx}",
                    full_name=f"Synthetic Worker {idx:03d}",
                    hashed_password="x",
                    role=EmployeeRole.EMPLOYEE,
                    employee_code=f"SYN-{idx:04d}",
                    department="Engineering" if idx % 2 == 0 else "Operations",
                    designation="Associate" if idx % 3 == 0 else "Specialist",
                    team="Scale Team A" if idx % 2 == 0 else "Scale Team B",
                    employment_status="Active",
                    joining_date=date(2024, 1, 15),
                    attendance_status="Present",
                    is_active=True,
                ))
            db.add_all(bulk)
            db.commit()
        finally:
            db.close()

        # Single filters + combined + empty + special characters (% _ ') + sorting + pagination
        p1 = client.get("/api/employees/directory?page=1&page_size=25&department=Operations&sort_by=employee_code&sort_dir=asc", headers=hr_hdrs).json()
        assert p1["pagination"]["total_items"] == 125 and len(p1["items"]) == 25
        # Verify ascending order
        codes = [x["employee_code"] for x in p1["items"]]
        assert codes == sorted(codes)
        # Combined multi-filter
        comb = client.get("/api/employees/directory?employee_code=SYN-00&department=Engineering&designation=Associate&team=Scale+Team+A&employment_status=Active&attendance_status=Present&joining_from=2024-01-01&joining_to=2024-02-01", headers=hr_hdrs).json()
        assert comb["pagination"]["total_items"] > 0
        # Special chars '%', '_', SQLi must not match wildcard all rows
        wild = client.get("/api/employees/directory?search=%25", headers=hr_hdrs).json()
        assert wild["pagination"]["total_items"] == 0, f"Wildcard '%' matched {wild['pagination']['total_items']} rows!"
        sqli = client.get("/api/employees/directory?search=' OR '1'='1", headers=hr_hdrs).json()
        assert sqli["pagination"]["total_items"] == 0

    check("Filters", "All 9 filters, combined, sorting, pagination across 250 employees & special chars", _seed_large_dataset_and_test_filters)

    # =========================================================================
    # 9. API TESTING & 10. SECURITY TESTING
    # =========================================================================
    check("API Testing", "404 missing resources, wrong methods (405) & CSV export headers", lambda: (
        assert_eq(client.get("/api/employees/999999/profile", headers=hr_hdrs).status_code, 404),
        assert_eq(client.delete("/api/employees/999999", headers=sa_hdrs).status_code, 404),
        assert_eq(client.post("/api/hr/overview", headers=hr_hdrs).status_code, 405),
        assert_eq(client.get("/api/employees/export?department=Quality", headers=hr_hdrs).headers["content-type"].split(";")[0], "text/csv"),
    ))
    check("Security", "Role escalation blocked, cross-employee isolation & audit logs present", lambda: (
        # Employee tries to self-escalate role or create HR account
        assert_eq(client.post("/api/employees", headers=e2_hdrs, json={"email": "esc@example.com", "username": "esc", "full_name": "Esc", "password": "StrongPassword@123", "role": "ADMIN"}).status_code, 403),
        assert_eq(client.put(f"/api/employees/{e2['id']}", headers=hr_hdrs, json={"role": "SUPER_ADMIN"}).status_code, 403),
        # Cross-employee profile blocked (e2 cannot view e3)
        assert_eq(client.get(f"/api/employees/{e3['id']}/profile", headers=e2_hdrs).status_code, 403),
        # Admin audit + HR activity logs populated
        assert_ge(len(client.get("/api/hr/activity-logs", headers=hr_hdrs).json()), 5),
    ))

    print("\n=== MASTER QA SUMMARY JSON ===")
    print(json.dumps({"results": RESULTS, "failures": FAILURES}, indent=2))
    assert not FAILURES, f"{len(FAILURES)} checks failed: {FAILURES}"


def assert_eq(a, b):
    assert a == b, f"Expected {a!r} == {b!r}"


def assert_in(a, container):
    assert a in container, f"Expected {a!r} in {container!r}"


def assert_ge(a, b):
    assert a >= b, f"Expected {a!r} >= {b!r}"


if __name__ == "__main__":
    run_all()
