"""Comprehensive End-to-End Verification Suite for PROMPT 06 — Complete HR Management System."""
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

TEST_DATA_DIR = tempfile.mkdtemp(prefix="vcamp_hr_mgmt_")
os.environ["VCAMP_DATA_DIR"] = TEST_DATA_DIR
os.environ["VCAMP_USE_LOCAL_DEV_DB"] = "0"
os.environ["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "0"

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.migrations import run_migrations  # noqa: E402
from app.models.user import Employee, EmployeeRole  # noqa: E402


def _login(client: TestClient, username: str, password: str) -> dict[str, str]:
    resp = client.post("/api/auth/login", json={"login": username, "password": password})
    assert resp.status_code == 200, f"Login failed for {username}: {resp.status_code} {resp.text}"
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def run_all():
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)

    client = TestClient(app)

    # 1. Bootstrap initial Super Admin (first registered account becomes SUPER_ADMIN)
    reg_admin = client.post(
        "/api/auth/register",
        json={
            "email": "superadmin@vdart.com",
            "username": "superadmin",
            "full_name": "Super Admin",
            "password": "StrongPassword@123",
            "employee_code": "VD-SA-001",
            "department": "Executive",
            "designation": "Chief Admin",
        },
    )
    assert reg_admin.status_code == 200, reg_admin.text
    admin_hdrs = {"Authorization": f"Bearer {reg_admin.json()['access_token']}"}

    # Create an HR user via Admin endpoint
    create_hr = client.post(
        "/api/employees",
        headers=admin_hdrs,
        json={
            "email": "hrlead@vdart.com",
            "username": "hrlead",
            "full_name": "HR Lead",
            "password": "StrongPassword@123",
            "role": "HR",
            "employee_code": "VD-HR-001",
            "department": "Human Resources",
            "designation": "HR Manager",
            "team": "People Operations",
        },
    )
    assert create_hr.status_code == 200, create_hr.text
    hr_hdrs = _login(client, "hrlead", "StrongPassword@123")

    # 2. Employee Management: Create, duplicate employee_code check, invalid employment status, update, profile, export CSV
    e1_resp = client.post(
        "/api/employees",
        headers=hr_hdrs,
        json={
            "email": "ananya@vdart.com",
            "username": "ananya.k",
            "full_name": "Ananya Krishnan",
            "password": "StrongPassword@123",
            "role": "EMPLOYEE",
            "employee_code": "VD-ENG-101",
            "department": "Engineering",
            "designation": "Senior Software Engineer",
            "team": "Platform Core",
            "project": "VCamp 3.0",
            "employment_status": "Active",
            "joining_date": "2024-03-15",
            "phone": "+1-555-0101",
        },
    )
    assert e1_resp.status_code == 200, e1_resp.text
    e1 = e1_resp.json()
    assert e1["designation"] == "Senior Software Engineer"
    assert e1["employment_status"] == "Active"
    assert e1["joining_date"] == "2024-03-15"

    # Duplicate employee_code prevention
    dup_resp = client.post(
        "/api/employees",
        headers=hr_hdrs,
        json={
            "email": "dup@vdart.com",
            "username": "dup.user",
            "full_name": "Duplicate Code",
            "password": "StrongPassword@123",
            "employee_code": "VD-ENG-101",
        },
    )
    assert dup_resp.status_code in (400, 409), f"Expected duplicate rejection, got {dup_resp.status_code}"

    # Invalid employment_status prevention
    bad_status_resp = client.post(
        "/api/employees",
        headers=hr_hdrs,
        json={
            "email": "badstat@vdart.com",
            "username": "badstat.user",
            "full_name": "Bad Status",
            "password": "StrongPassword@123",
            "employee_code": "VD-ENG-999",
            "employment_status": "BogusStatus",
        },
    )
    assert bad_status_resp.status_code == 400, bad_status_resp.text

    # Add two more employees for team segregation & k-anonymity tests
    e2 = client.post(
        "/api/employees",
        headers=hr_hdrs,
        json={
            "email": "rohan@vdart.com",
            "username": "rohan.m",
            "full_name": "Rohan Mehta",
            "password": "StrongPassword@123",
            "employee_code": "VD-ENG-102",
            "department": "Engineering",
            "designation": "Backend Engineer",
            "team": "Platform Core",
            "joining_date": "2025-01-10",
            "employment_status": "Probation",
            "attendance_status": "Late",
        },
    ).json()

    e3 = client.post(
        "/api/employees",
        headers=hr_hdrs,
        json={
            "email": "meera@vdart.com",
            "username": "meera.r",
            "full_name": "Meera Rao",
            "password": "StrongPassword@123",
            "employee_code": "VD-QA-201",
            "department": "Quality Assurance",
            "designation": "QA Lead",
            "team": "QA Automation",
            "joining_date": "2023-06-01",
            "employment_status": "Active",
            "attendance_status": "Present",
        },
    ).json()

    e1_hdrs = _login(client, "ananya.k", "StrongPassword@123")
    e2_hdrs = _login(client, "rohan.m", "StrongPassword@123")
    e3_hdrs = _login(client, "meera.r", "StrongPassword@123")

    # Edit employee & status update by HR
    upd_resp = client.put(
        f"/api/employees/{e2['id']}",
        headers=hr_hdrs,
        json={
            "designation": "Senior Backend Engineer",
            "employment_status": "Active",
            "team": "Platform Core",
        },
    )
    assert upd_resp.status_code == 200, upd_resp.text
    assert upd_resp.json()["designation"] == "Senior Backend Engineer"

    # Profile endpoint
    prof_resp = client.get(f"/api/employees/{e1['id']}/profile", headers=hr_hdrs)
    assert prof_resp.status_code == 200, prof_resp.text
    assert prof_resp.json()["employee"]["employee_code"] == "VD-ENG-101"

    # CSV Export + unauthorized check (employee must get 403)
    assert client.get("/api/employees/export", headers=e1_hdrs).status_code == 403
    csv_resp = client.get("/api/employees/export?department=Engineering", headers=hr_hdrs)
    assert csv_resp.status_code == 200
    assert "VD-ENG-101" in csv_resp.text
    assert "VD-QA-201" not in csv_resp.text

    # 3. Advanced Filtering, Sorting, Pagination (/api/employees/directory)
    dir_resp = client.get(
        "/api/employees/directory",
        headers=hr_hdrs,
        params={
            "search": "Ananya",
            "employee_code": "VD-ENG",
            "department": "Engineering",
            "designation": "Senior Software Engineer",
            "team": "Platform Core",
            "employment_status": "Active",
            "joining_from": "2024-01-01",
            "joining_to": "2024-12-31",
            "sort_by": "full_name",
            "sort_dir": "asc",
            "page": 1,
            "page_size": 10,
        },
    )
    assert dir_resp.status_code == 200, dir_resp.text
    dir_json = dir_resp.json()
    assert dir_json["pagination"]["total_items"] == 1
    assert dir_json["items"][0]["username"] == "ananya.k"

    # 4. Attendance Management: Check-in / Check-out (Timezone), History, Monthly, Report, Correction Request & Review
    ci_resp = client.post(
        "/api/attendance/check-in",
        headers=e1_hdrs,
        json={"timezone": "Asia/Kolkata"},
    )
    assert ci_resp.status_code == 200, ci_resp.text
    assert ci_resp.json()["timezone"] == "Asia/Kolkata"

    co_resp = client.post(
        "/api/attendance/check-out",
        headers=e1_hdrs,
        json={"timezone": "Asia/Kolkata"},
    )
    assert co_resp.status_code == 200, co_resp.text
    assert co_resp.json()["check_out_utc"] is not None

    my_hist = client.get("/api/attendance/my-history", headers=e1_hdrs)
    assert my_hist.status_code == 200 and len(my_hist.json()) >= 1

    # Employee submits attendance correction request
    yday = (date.today() - timedelta(days=1)).isoformat()
    corr_sub = client.post(
        "/api/attendance/correction-requests",
        headers=e1_hdrs,
        json={
            "attendance_date": yday,
            "requested_status": "Present",
            "requested_working_minutes": 480,
            "timezone_name": "Asia/Kolkata",
            "reason": "Desktop companion offline during field visit",
        },
    )
    assert corr_sub.status_code == 200, corr_sub.text
    corr_id = corr_sub.json()["id"]

    # Unauthorized review attempt by regular employee must fail with 403
    unauth_rev = client.post(
        f"/api/attendance/hr/correction-requests/{corr_id}/review",
        headers=e2_hdrs,
        json={"decision": "approved", "review_notes": "Self approve attempt"},
    )
    assert unauth_rev.status_code == 403

    # HR approves correction request
    hr_rev = client.post(
        f"/api/attendance/hr/correction-requests/{corr_id}/review",
        headers=hr_hdrs,
        json={"decision": "approved", "review_notes": "Verified field visit"},
    )
    assert hr_rev.status_code == 200, hr_rev.text
    assert hr_rev.json()["status"] == "approved"

    # HR attendance history, monthly summary & employee report
    assert client.get("/api/attendance/hr/history", headers=hr_hdrs).json()["total"] >= 2
    cur_month = date.today().strftime("%Y-%m")
    monthly = client.get(f"/api/attendance/hr/monthly?month={cur_month}", headers=hr_hdrs)
    assert monthly.status_code == 200 and len(monthly.json()["rows"]) >= 3

    rep_json = client.get(f"/api/attendance/hr/reports/{e1['id']}", headers=hr_hdrs)
    assert rep_json.status_code == 200 and rep_json.json()["summary"]["total_records"] >= 2
    rep_csv = client.get(f"/api/attendance/hr/reports/{e1['id']}?format=csv", headers=hr_hdrs)
    assert rep_csv.status_code == 200 and "VD-ENG-101" in rep_csv.text

    # 5. Team Segregation, Departments & Cross-Team Access Control
    dept_resp = client.post(
        "/api/hr/departments",
        headers=hr_hdrs,
        json={"name": "Data Science", "code": "DS", "description": "Applied ML"},
    )
    assert dept_resp.status_code == 200, dept_resp.text

    teams_dir = client.get("/api/hr/teams/directory", headers=hr_hdrs).json()
    platform_team = next(t for t in teams_dir if t["name"] == "Platform Core")
    qa_team = next(t for t in teams_dir if t["name"] == "QA Automation")

    # Assign Ananya as manager of Platform Core
    mgr_resp = client.put(
        f"/api/hr/teams/{platform_team['id']}/manager",
        headers=hr_hdrs,
        json={"manager_id": e1["id"]},
    )
    assert mgr_resp.status_code == 200, mgr_resp.text

    # Ananya can view her own team's members
    own_roster = client.get(f"/api/hr/teams/{platform_team['id']}/members", headers=e1_hdrs)
    assert own_roster.status_code == 200, own_roster.text
    # Ananya CANNOT view QA Automation's segregated roster (403 cross-team guard)
    cross_roster = client.get(f"/api/hr/teams/{qa_team['id']}/members", headers=e1_hdrs)
    assert cross_roster.status_code == 403, f"Cross-team leak! Got {cross_roster.status_code}"

    # Move Meera to Platform Core
    move_resp = client.post(
        f"/api/hr/teams/{platform_team['id']}/move",
        headers=hr_hdrs,
        json={"employee_ids": [e3["id"]]},
    )
    assert move_resp.status_code == 200 and move_resp.json()["moved_count"] == 1

    # Team-wise & department-wise reports
    t_att = client.get("/api/hr/reports/team-attendance", headers=hr_hdrs)
    assert t_att.status_code == 200 and len(t_att.json()["teams"]) >= 1
    d_rep = client.get("/api/hr/reports/department", headers=hr_hdrs)
    assert d_rep.status_code == 200 and len(d_rep.json()["departments"]) >= 1

    # 6. Wellbeing Management: Check-ins, Anonymous privacy, k-anonymity, EAP info, Follow-ups
    # 3 distinct employees submit check-ins (>= k=3), with e2 submitting anonymously + requesting follow-up flag
    c1 = client.post(
        "/api/hr/wellbeing/checkins",
        headers=e1_hdrs,
        json={"mood_score": 4, "workload_level": 3, "stress_level": 2, "energy_level": 4, "wants_hr_followup": True, "is_anonymous": False, "optional_feedback": "Need sprint scope clarification"},
    )
    assert c1.status_code == 200, c1.text
    c1_id = c1.json()["id"]

    c2 = client.post(
        "/api/hr/wellbeing/checkins",
        headers=e2_hdrs,
        json={"mood_score": 2, "workload_level": 5, "stress_level": 4, "energy_level": 2, "wants_hr_followup": True, "is_anonymous": True, "optional_feedback": "Heavy workload"},
    )
    assert c2.status_code == 200
    assert c2.json()["is_anonymous"] is True
    assert c2.json()["wants_hr_followup"] is False  # anonymous check-ins strip follow-up identity link

    client.post(
        "/api/hr/wellbeing/checkins",
        headers=e3_hdrs,
        json={"mood_score": 5, "workload_level": 2, "stress_level": 1, "energy_level": 5, "is_anonymous": False},
    )

    wb_sum = client.get("/api/hr/wellbeing/checkins", headers=hr_hdrs)
    assert wb_sum.status_code == 200, wb_sum.text
    wb_data = wb_sum.json()
    assert wb_data["suppressed_for_privacy"] is False
    assert wb_data["averages"] is not None
    assert "medical diagnoses" in wb_data["disclaimer"].lower()
    # Verify anonymous submitter (rohan / e2) never appears in followup_requests
    req_emp_ids = [r["employee_id"] for r in wb_data["followup_requests"]]
    assert e1["id"] in req_emp_ids
    assert e2["id"] not in req_emp_ids

    # Regular employee blocked from HR wellbeing summary & followups
    assert client.get("/api/hr/wellbeing/checkins", headers=e1_hdrs).status_code == 403
    assert client.get("/api/hr/wellbeing/followups", headers=e1_hdrs).status_code == 403

    # HR logs & updates confidential follow-up record
    fu_resp = client.post(
        "/api/hr/wellbeing/followups",
        headers=hr_hdrs,
        json={
            "checkin_id": c1_id,
            "employee_id": e1["id"],
            "followup_type": "1:1 Check-in",
            "action_notes": "Scheduled workload alignment discussion with team lead",
        },
    )
    assert fu_resp.status_code == 200, fu_resp.text
    fu_id = fu_resp.json()["id"]
    fu_upd = client.patch(
        f"/api/hr/wellbeing/followups/{fu_id}",
        headers=hr_hdrs,
        json={"status": "resolved"},
    )
    assert fu_upd.status_code == 200 and fu_upd.json()["status"] == "resolved"

    # 7. HR Dashboard Overview, Activity Logs & Data Retention Policy
    ov = client.get("/api/hr/overview", headers=hr_hdrs)
    assert ov.status_code == 200, ov.text
    ov_j = ov.json()
    assert ov_j["headcount"]["total_employees"] >= 5
    assert "attendance_trends" in ov_j["attendance_snapshot"]
    assert "pending_actions" in ov_j
    assert ov_j["wellbeing_snapshot"]["checkins_30d_count"] >= 3

    logs = client.get("/api/hr/activity-logs", headers=hr_hdrs)
    assert logs.status_code == 200 and len(logs.json()) >= 4

    ret = client.post("/api/hr/retention/apply", headers=hr_hdrs)
    assert ret.status_code == 200, ret.text

    print("ALL PROMPT 06 HR MANAGEMENT SYSTEM TESTS PASSED!")


if __name__ == "__main__":
    run_all()
