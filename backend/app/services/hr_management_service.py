"""
Enterprise HR Management Service:
- Employee filtering, sorting, pagination, profile & CSV export
- Check-in / Check-out, attendance history, monthly summaries & correction requests
- Department & Team segregation with manager authorization guards
- Wellbeing check-ins, EAP assistance info, and confidential HR follow-up workflows
- Immutable HR activity audit logging and retention enforcement
"""
from __future__ import annotations

import calendar
import csv
import io
import json
import threading
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import asc, desc, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..models.attendance import (
    AttendanceException,
    AttendanceSession,
    DailyAttendance,
    EmployeeDevice,
    EmployeeLeaveRecord,
    EmployeeTeamHistory,
    OvertimeRecord,
    TeamSchedule,
)
from ..models.hr import (
    AttendanceCorrectionRequest,
    Department,
    HRActivityLog,
    Team,
    WellbeingCheckin,
    WellbeingFollowup,
)
from ..models.sentiment import SentimentPrediction
from ..models.user import AuditLog, Employee, EmployeeRole
from .api_metrics_service import api_metrics_service
from .attendance_audit_service import attendance_audit_service
from .team_schedule_service import team_schedule_service

VALID_EMPLOYMENT_STATUSES = ("Active", "Inactive", "On Leave", "Probation", "Terminated")
VALID_CORRECTION_STATUSES = ("Present", "Late", "Half Day", "Absent", "On Leave")
VALID_FOLLOWUP_STATUSES = ("pending", "in_progress", "resolved")

NON_DIAGNOSTIC_DISCLAIMER = (
    "Wellbeing check-ins and affective indicators are supportive workplace signals only and must "
    "never be used as medical diagnoses, clinical assessments, or disciplinary evaluations."
)

EAP_ASSISTANCE_INFO = {
    "disclaimer": NON_DIAGNOSTIC_DISCLAIMER,
    "support_channels": [
        {
            "title": "Employee Assistance Program (EAP)",
            "description": "Confidential counseling, workload coaching, and personal support sessions.",
            "availability": "24/7 Confidential Helpline & Portal",
            "contact": "eap-support@vcamp.ai",
        },
        {
            "title": "HR People Operations Desk",
            "description": "Schedule flexibility, leave planning, ergonomic setup, and team workload review.",
            "availability": "Mon–Fri, 09:00–18:00 Local Time",
            "contact": "hr@vcamp.ai",
        },
        {
            "title": "Focus & Recovery Guidance",
            "description": "Micro-break reminders, quiet-hours configuration, and manager 1:1 workload check-ins.",
            "availability": "Self-service in Desktop Companion Settings",
            "contact": "In-app Quiet Hours & Reminders",
        },
    ],
}


def sanitize_csv_cell(val: Any) -> str:
    text = "" if val is None else str(val)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + text
    return text


def _safe_zone(tz_name: Optional[str]) -> ZoneInfo:
    try:
        return ZoneInfo((tz_name or "UTC").strip() or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def _parse_hhmm(raw: str, fallback: time) -> time:
    try:
        hh, mm = raw.strip().split(":")
        return time(int(hh), int(mm))
    except Exception:
        return fallback


def record_hr_activity(
    db: Session,
    *,
    actor_id: Optional[int],
    action: str,
    entity_type: str,
    entity_id: Optional[Any] = None,
    target_employee_id: Optional[int] = None,
    previous_value: Optional[Any] = None,
    new_value: Optional[Any] = None,
    details: Optional[str] = None,
    ip_address: str = "127.0.0.1",
) -> HRActivityLog:
    prev_str = (
        json.dumps(previous_value, default=str)
        if previous_value is not None and not isinstance(previous_value, str)
        else previous_value
    )
    new_str = (
        json.dumps(new_value, default=str)
        if new_value is not None and not isinstance(new_value, str)
        else new_value
    )
    entry = HRActivityLog(
        actor_id=actor_id,
        target_employee_id=target_employee_id,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        previous_value=prev_str,
        new_value=new_str,
        details=details,
        ip_address=ip_address,
    )
    db.add(entry)
    db.add(
        AuditLog(
            employee_id=actor_id,
            action=action,
            resource=f"{entity_type}_{entity_id}" if entity_id is not None else entity_type,
            ip_address=ip_address,
            details=details,
        )
    )
    return entry


_org_sync_lock = threading.Lock()


def sync_employee_org_links(db: Session, emp: Employee) -> None:
    """Ensure Department and Team relational records exist and stay linked to Employee."""
    with _org_sync_lock:
        dept_name = (emp.department or "Engineering").strip() or "Engineering"
        dept = db.query(Department).filter(Department.name == dept_name).first()
        if not dept:
            dept_code = "".join(ch for ch in dept_name.upper() if ch.isalnum())[:8] or "DEPT"
            existing_code = db.query(Department).filter(Department.code == dept_code).first()
            if existing_code:
                dept_code = f"{dept_code[:5]}{abs(hash(dept_name)) % 900 + 100}"
            try:
                with db.begin_nested():
                    dept = Department(name=dept_name, code=dept_code)
                    db.add(dept)
                    db.flush()
            except IntegrityError:
                dept = db.query(Department).filter(Department.name == dept_name).first()
        emp.department_id = dept.id if dept else None

        team_name = (emp.team or "").strip()
        if team_name:
            team_obj = db.query(Team).filter(Team.name == team_name).first()
            if not team_obj:
                sched = db.query(TeamSchedule).filter(TeamSchedule.team_name == team_name).first()
                try:
                    with db.begin_nested():
                        team_obj = Team(
                            name=team_name,
                            department_id=dept.id if dept else None,
                            schedule_id=sched.id if sched else None,
                        )
                        db.add(team_obj)
                        db.flush()
                except IntegrityError:
                    team_obj = db.query(Team).filter(Team.name == team_name).first()
            elif team_obj.department_id is None and dept:
                team_obj.department_id = dept.id
            emp.team_id = team_obj.id if team_obj else None
        else:
            emp.team_id = None


def assert_team_access(db: Session, actor: Employee, team_obj: Team) -> None:
    """Allow HR/Admin org-wide access or the assigned team manager; block unauthorized cross-team access."""
    if actor.role in (EmployeeRole.HR, EmployeeRole.ADMIN, EmployeeRole.SUPER_ADMIN):
        return
    if team_obj.manager_id is not None and team_obj.manager_id == actor.id:
        return
    raise HTTPException(
        status_code=403,
        detail="Access denied: you are not authorized to view records for this team",
    )


def _escape_like_term(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def apply_employee_filters(
    db: Session,
    query,
    *,
    search: Optional[str] = None,
    employee_code: Optional[str] = None,
    department: Optional[str] = None,
    designation: Optional[str] = None,
    team: Optional[str] = None,
    project: Optional[str] = None,
    employment_status: Optional[str] = None,
    attendance_status: Optional[str] = None,
    role: Optional[str] = None,
    is_active: Optional[bool] = None,
    joining_from: Optional[date] = None,
    joining_to: Optional[date] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    sort_by: str = "id",
    sort_dir: str = "asc",
):
    if search and search.strip():
        term = f"%{_escape_like_term(search.strip())}%"
        query = query.filter(
            or_(
                Employee.full_name.ilike(term, escape="\\"),
                Employee.email.ilike(term, escape="\\"),
                Employee.username.ilike(term, escape="\\"),
                Employee.employee_code.ilike(term, escape="\\"),
                Employee.department.ilike(term, escape="\\"),
                Employee.designation.ilike(term, escape="\\"),
                Employee.team.ilike(term, escape="\\"),
                Employee.project.ilike(term, escape="\\"),
                Employee.attendance_status.ilike(term, escape="\\"),
                Employee.employment_status.ilike(term, escape="\\"),
            )
        )
    if employee_code and employee_code.strip():
        query = query.filter(
            Employee.employee_code.ilike(f"%{_escape_like_term(employee_code.strip())}%", escape="\\")
        )
    if department and department.strip() and department.lower() != "all":
        query = query.filter(Employee.department == department.strip())
    if designation and designation.strip() and designation.lower() != "all":
        query = query.filter(Employee.designation == designation.strip())
    if team and team.strip() and team.lower() != "all":
        query = query.filter(Employee.team == team.strip())
    if project and project.strip() and project.lower() != "all":
        query = query.filter(Employee.project == project.strip())
    if employment_status and employment_status.strip() and employment_status.lower() != "all":
        query = query.filter(Employee.employment_status == employment_status.strip())
    if attendance_status and attendance_status.strip() and attendance_status.lower() != "all":
        if not date_from and not date_to:
            query = query.filter(Employee.attendance_status == attendance_status.strip())
    if role and role.strip() and role.lower() != "all":
        try:
            query = query.filter(Employee.role == EmployeeRole(role.strip().upper()))
        except ValueError:
            pass
    if is_active is not None:
        query = query.filter(Employee.is_active == is_active)
    if joining_from is not None:
        query = query.filter(Employee.joining_date >= joining_from)
    if joining_to is not None:
        query = query.filter(Employee.joining_date <= joining_to)

    if date_from is not None or date_to is not None:
        att_q = db.query(DailyAttendance.employee_id)
        if date_from is not None:
            att_q = att_q.filter(DailyAttendance.attendance_date >= date_from)
        if date_to is not None:
            att_q = att_q.filter(DailyAttendance.attendance_date <= date_to)
        if attendance_status and attendance_status.strip() and attendance_status.lower() != "all":
            att_q = att_q.filter(DailyAttendance.attendance_status == attendance_status.strip())
        matched_ids = [r[0] for r in att_q.distinct().all()]
        query = query.filter(Employee.id.in_(matched_ids)) if matched_ids else query.filter(Employee.id == -1)

    sort_col_map = {
        "id": Employee.id,
        "full_name": Employee.full_name,
        "employee_code": Employee.employee_code,
        "department": Employee.department,
        "designation": Employee.designation,
        "team": Employee.team,
        "employment_status": Employee.employment_status,
        "attendance_status": Employee.attendance_status,
        "joining_date": Employee.joining_date,
        "created_at": Employee.created_at,
    }
    col = sort_col_map.get((sort_by or "id").strip(), Employee.id)
    order_fn = desc if (sort_dir or "asc").strip().lower() == "desc" else asc
    return query.order_by(order_fn(col), Employee.id.asc())


def serialize_employee_dict(emp: Employee) -> Dict[str, Any]:
    return {
        "id": emp.id,
        "email": emp.email,
        "username": emp.username,
        "full_name": emp.full_name,
        "role": emp.role.value if hasattr(emp.role, "value") else str(emp.role),
        "employee_code": emp.employee_code,
        "department": emp.department,
        "designation": emp.designation,
        "team": emp.team,
        "project": emp.project,
        "employment_status": emp.employment_status or ("Active" if emp.is_active else "Inactive"),
        "joining_date": emp.joining_date.isoformat() if emp.joining_date else None,
        "phone": emp.phone,
        "department_id": emp.department_id,
        "team_id": emp.team_id,
        "manager_id": emp.manager_id,
        "attendance_status": emp.attendance_status,
        "last_activity": emp.last_activity.isoformat() if emp.last_activity else None,
        "is_active": bool(emp.is_active),
        "created_at": emp.created_at.isoformat() if emp.created_at else None,
    }


def export_employees_csv(employees: List[Employee]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Employee ID",
            "Full Name",
            "Email",
            "Username",
            "Role",
            "Department",
            "Designation",
            "Team",
            "Project",
            "Employment Status",
            "Attendance Status",
            "Joining Date",
            "Phone",
            "Active Account",
        ]
    )
    for e in employees:
        writer.writerow(
            [
                sanitize_csv_cell(e.employee_code or f"EMP-{e.id:04d}"),
                sanitize_csv_cell(e.full_name),
                sanitize_csv_cell(e.email),
                sanitize_csv_cell(e.username),
                sanitize_csv_cell(e.role.value if hasattr(e.role, "value") else e.role),
                sanitize_csv_cell(e.department),
                sanitize_csv_cell(e.designation or ""),
                sanitize_csv_cell(e.team or ""),
                sanitize_csv_cell(e.project or ""),
                sanitize_csv_cell(e.employment_status or "Active"),
                sanitize_csv_cell(e.attendance_status or "Active"),
                sanitize_csv_cell(e.joining_date.isoformat() if e.joining_date else ""),
                sanitize_csv_cell(e.phone or ""),
                "Yes" if e.is_active else "No",
            ]
        )
    return buf.getvalue()


def get_employee_profile(db: Session, target_emp: Employee) -> Dict[str, Any]:
    manager = None
    if target_emp.manager_id:
        mgr = db.query(Employee).filter(Employee.id == target_emp.manager_id).first()
        if mgr:
            manager = {
                "id": mgr.id,
                "full_name": mgr.full_name,
                "employee_code": mgr.employee_code,
                "email": mgr.email,
                "designation": mgr.designation,
            }

    team_info = None
    if target_emp.team:
        t_obj = db.query(Team).filter(Team.name == target_emp.team).first()
        if t_obj:
            t_mgr = (
                db.query(Employee).filter(Employee.id == t_obj.manager_id).first()
                if t_obj.manager_id
                else None
            )
            team_info = {
                "id": t_obj.id,
                "name": t_obj.name,
                "manager_id": t_obj.manager_id,
                "manager_name": t_mgr.full_name if t_mgr else None,
            }

    since = date.today() - timedelta(days=29)
    recent_att = (
        db.query(DailyAttendance)
        .filter(
            DailyAttendance.employee_id == target_emp.id,
            DailyAttendance.attendance_date >= since,
        )
        .order_by(DailyAttendance.attendance_date.desc())
        .all()
    )
    status_counts = Counter(r.attendance_status for r in recent_att)
    total_hours = round(sum(max(0, r.effective_working_seconds) for r in recent_att) / 3600.0, 2)
    leaves = (
        db.query(EmployeeLeaveRecord)
        .filter(EmployeeLeaveRecord.employee_id == target_emp.id)
        .order_by(EmployeeLeaveRecord.leave_date.desc())
        .limit(10)
        .all()
    )
    corrections = (
        db.query(AttendanceCorrectionRequest)
        .filter(AttendanceCorrectionRequest.employee_id == target_emp.id)
        .order_by(AttendanceCorrectionRequest.created_at.desc())
        .limit(10)
        .all()
    )

    return {
        "employee": serialize_employee_dict(target_emp),
        "manager": manager,
        "team_details": team_info,
        "attendance_30d_summary": {
            "tracked_days": len(recent_att),
            "present_days": status_counts.get("Present", 0) + status_counts.get("Late", 0),
            "late_days": status_counts.get("Late", 0),
            "absent_days": status_counts.get("Absent", 0),
            "leave_days": status_counts.get("On Leave", 0),
            "total_hours": total_hours,
            "status_breakdown": dict(status_counts),
        },
        "recent_attendance": [
            {
                "id": r.id,
                "attendance_date": r.attendance_date.isoformat(),
                "status": r.attendance_status,
                "check_in": r.first_startup.isoformat() if r.first_startup else None,
                "check_out": r.last_logout.isoformat() if r.last_logout else None,
                "working_minutes": r.effective_working_seconds // 60,
                "late_minutes": r.late_minutes,
                "overtime_minutes": r.overtime_minutes,
            }
            for r in recent_att[:14]
        ],
        "recent_leaves": [
            {
                "id": l.id,
                "leave_date": l.leave_date.isoformat(),
                "leave_type": l.leave_type,
                "is_approved": l.is_approved,
                "notes": l.notes,
            }
            for l in leaves
        ],
        "recent_corrections": [
            {
                "id": c.id,
                "attendance_date": c.attendance_date.isoformat(),
                "requested_status": c.requested_status,
                "status": c.status,
                "reason": c.reason,
                "created_at": c.created_at.isoformat() if c.created_at else None,
            }
            for c in corrections
        ],
    }


def perform_check_in(
    db: Session,
    emp: Employee,
    *,
    timezone_name: Optional[str] = None,
) -> Dict[str, Any]:
    now_utc = datetime.utcnow()
    schedule, team_name, project_name = team_schedule_service.resolve_schedule_for_date(db, emp, date.today())
    tz_str = timezone_name or getattr(schedule, "timezone", None) or "UTC"
    tz = _safe_zone(tz_str)
    local_now = now_utc.replace(tzinfo=timezone.utc).astimezone(tz)
    local_date = local_now.date()

    sched_start = _parse_hhmm(schedule.start_time, time(9, 0)) if schedule else time(9, 0)
    grace_min = schedule.grace_period_minutes if schedule else 15
    late_thresh = max(grace_min, schedule.late_threshold_minutes if schedule else 15)
    min_work_min = schedule.min_working_minutes if schedule else 480

    expected_start_local = datetime.combine(local_date, sched_start, tzinfo=tz)
    delay_min = max(0, int((local_now - expected_start_local).total_seconds() // 60))
    late_minutes = delay_min if delay_min > grace_min else 0
    status_val = "Late" if late_minutes > late_thresh else "Present"

    rec = (
        db.query(DailyAttendance)
        .filter(
            DailyAttendance.employee_id == emp.id,
            DailyAttendance.attendance_date == local_date,
        )
        .first()
    )
    if rec is None:
        rec = DailyAttendance(
            employee_id=emp.id,
            attendance_date=local_date,
            team_id=schedule.id if schedule else None,
            team_name=team_name,
            project_name=project_name,
            first_startup=now_utc,
            late_minutes=late_minutes,
            scheduled_minutes=min_work_min,
            attendance_status=status_val,
        )
        db.add(rec)
    else:
        if rec.first_startup is not None:
            raise HTTPException(
                status_code=409,
                detail="Duplicate check-in prevented: employee has already checked in for today",
            )
        rec.first_startup = now_utc
        rec.late_minutes = late_minutes
        if not rec.hr_adjusted and rec.attendance_status in ("Absent", "Holiday"):
            rec.attendance_status = status_val

    emp.attendance_status = status_val
    emp.last_activity = now_utc
    db.commit()
    db.refresh(rec)
    api_metrics_service.cache.invalidate("hr:")
    return {
        "record_id": rec.id,
        "attendance_date": rec.attendance_date.isoformat(),
        "timezone": str(tz),
        "check_in_utc": rec.first_startup.isoformat() if rec.first_startup else now_utc.isoformat(),
        "check_in_local": local_now.strftime("%Y-%m-%d %H:%M:%S"),
        "attendance_status": rec.attendance_status,
        "late_minutes": rec.late_minutes,
    }


def perform_check_out(
    db: Session,
    emp: Employee,
    *,
    timezone_name: Optional[str] = None,
) -> Dict[str, Any]:
    now_utc = datetime.utcnow()
    schedule, _, _ = team_schedule_service.resolve_schedule_for_date(db, emp, date.today())
    tz_str = timezone_name or getattr(schedule, "timezone", None) or "UTC"
    tz = _safe_zone(tz_str)
    local_now = now_utc.replace(tzinfo=timezone.utc).astimezone(tz)
    local_date = local_now.date()

    rec = (
        db.query(DailyAttendance)
        .filter(
            DailyAttendance.employee_id == emp.id,
            DailyAttendance.attendance_date == local_date,
        )
        .first()
    )
    if rec is None or rec.first_startup is None:
        raise HTTPException(status_code=400, detail="Cannot check out before checking in today")

    rec.last_logout = now_utc
    worked_sec = max(0, int((now_utc - rec.first_startup).total_seconds()))
    rec.total_active_seconds = max(rec.total_active_seconds, worked_sec)
    rec.effective_working_seconds = max(rec.effective_working_seconds, worked_sec)

    half_day_min = schedule.half_day_threshold_minutes if schedule else 240
    if not rec.hr_adjusted and (rec.effective_working_seconds // 60) < half_day_min:
        rec.attendance_status = "Half Day"

    emp.last_activity = now_utc
    db.commit()
    db.refresh(rec)
    api_metrics_service.cache.invalidate("hr:")
    return {
        "record_id": rec.id,
        "attendance_date": rec.attendance_date.isoformat(),
        "timezone": str(tz),
        "check_in_utc": rec.first_startup.isoformat() if rec.first_startup else None,
        "check_out_utc": rec.last_logout.isoformat() if rec.last_logout else None,
        "check_out_local": local_now.strftime("%Y-%m-%d %H:%M:%S"),
        "working_minutes": rec.effective_working_seconds // 60,
        "attendance_status": rec.attendance_status,
    }


def get_monthly_attendance_summary(
    db: Session,
    *,
    month_str: Optional[str] = None,
    department: Optional[str] = None,
    team: Optional[str] = None,
    employee_id: Optional[int] = None,
) -> Dict[str, Any]:
    today = date.today()
    if month_str and "-" in month_str:
        try:
            year_s, mon_s = month_str.split("-", 1)
            yr, mo = int(year_s), int(mon_s)
        except Exception:
            raise HTTPException(status_code=400, detail="month must be formatted as YYYY-MM")
    else:
        yr, mo = today.year, today.month
    _, last_day = calendar.monthrange(yr, mo)
    start_d = date(yr, mo, 1)
    end_d = date(yr, mo, last_day)

    emp_q = db.query(Employee).filter(Employee.is_active == True)
    if department and department.lower() != "all":
        emp_q = emp_q.filter(Employee.department == department.strip())
    if team and team.lower() != "all":
        emp_q = emp_q.filter(Employee.team == team.strip())
    if employee_id is not None:
        emp_q = emp_q.filter(Employee.id == employee_id)
    employees = emp_q.order_by(Employee.full_name.asc()).all()
    emp_ids = [e.id for e in employees]

    recs = (
        db.query(DailyAttendance)
        .filter(
            DailyAttendance.employee_id.in_(emp_ids),
            DailyAttendance.attendance_date >= start_d,
            DailyAttendance.attendance_date <= end_d,
        )
        .all()
        if emp_ids
        else []
    )
    recs_by_emp: Dict[int, List[DailyAttendance]] = defaultdict(list)
    daily_counts: Dict[str, Counter] = defaultdict(Counter)
    for r in recs:
        recs_by_emp[r.employee_id].append(r)
        daily_counts[r.attendance_date.isoformat()][r.attendance_status] += 1

    rows = []
    for emp in employees:
        e_recs = recs_by_emp.get(emp.id, [])
        c = Counter(r.attendance_status for r in e_recs)
        present_days = c.get("Present", 0) + c.get("Late", 0) + c.get("Half Day", 0)
        late_days = c.get("Late", 0)
        absent_days = c.get("Absent", 0)
        leave_days = c.get("On Leave", 0)
        total_hours = round(sum(max(0, r.effective_working_seconds) for r in e_recs) / 3600.0, 2)
        ot_hours = round(sum(max(0, r.overtime_minutes) for r in e_recs) / 60.0, 2)
        denom = present_days + absent_days
        att_pct = round(((present_days + leave_days) / (denom + leave_days)) * 100.0, 1) if (denom + leave_days) > 0 else 0.0
        rows.append(
            {
                "employee_id": emp.id,
                "employee_code": emp.employee_code or f"EMP-{emp.id:04d}",
                "full_name": emp.full_name,
                "department": emp.department,
                "designation": emp.designation,
                "team": emp.team or "Unassigned",
                "tracked_days": len(e_recs),
                "present_days": present_days,
                "late_days": late_days,
                "absent_days": absent_days,
                "leave_days": leave_days,
                "total_hours": total_hours,
                "overtime_hours": ot_hours,
                "attendance_percentage": att_pct,
            }
        )

    return {
        "month": f"{yr:04d}-{mo:02d}",
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "total_employees": len(rows),
        "rows": rows,
        "daily_trend": [
            {
                "date": d_str,
                "present": cnt.get("Present", 0),
                "late": cnt.get("Late", 0),
                "absent": cnt.get("Absent", 0),
                "leave": cnt.get("On Leave", 0),
            }
            for d_str, cnt in sorted(daily_counts.items())
        ],
    }


def review_correction_request(
    db: Session,
    *,
    req_id: int,
    decision: str,
    review_notes: Optional[str],
    hr_actor: Employee,
) -> AttendanceCorrectionRequest:
    req = db.query(AttendanceCorrectionRequest).filter(AttendanceCorrectionRequest.id == req_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Attendance correction request not found")
    if req.status != "pending":
        raise HTTPException(status_code=400, detail="Correction request has already been reviewed")

    norm_dec = decision.strip().lower()
    if norm_dec not in ("approved", "rejected"):
        raise HTTPException(status_code=400, detail="decision must be 'approved' or 'rejected'")

    req.status = norm_dec
    req.reviewed_by = hr_actor.id
    req.review_notes = (review_notes or "").strip() or None
    req.reviewed_at = datetime.utcnow()

    if norm_dec == "approved":
        rec = (
            db.query(DailyAttendance)
            .filter(
                DailyAttendance.employee_id == req.employee_id,
                DailyAttendance.attendance_date == req.attendance_date,
            )
            .first()
        )
        emp = db.query(Employee).filter(Employee.id == req.employee_id).first()
        prev_val = (
            {"status": rec.attendance_status, "working_minutes": rec.effective_working_seconds // 60}
            if rec
            else None
        )
        if rec is None:
            rec = DailyAttendance(
                employee_id=req.employee_id,
                attendance_date=req.attendance_date,
                team_name=emp.team if emp else None,
                project_name=emp.project if emp else None,
            )
            db.add(rec)
        rec.attendance_status = req.requested_status
        if req.requested_check_in is not None:
            rec.first_startup = req.requested_check_in
        if req.requested_check_out is not None:
            rec.last_logout = req.requested_check_out
        if req.requested_working_minutes is not None:
            secs = max(0, req.requested_working_minutes) * 60
            rec.total_active_seconds = secs
            rec.effective_working_seconds = secs
        elif req.requested_check_in and req.requested_check_out and req.requested_check_out > req.requested_check_in:
            secs = int((req.requested_check_out - req.requested_check_in).total_seconds())
            rec.total_active_seconds = secs
            rec.effective_working_seconds = secs
        rec.hr_adjusted = True
        rec.adjustment_reason = f"Correction request #{req.id}: {req.reason}"
        db.flush()
        req.daily_attendance_id = rec.id
        attendance_audit_service.record(
            db,
            hr_action="CORRECTION_REQUEST_APPROVED",
            reason=req.reason,
            actor_id=hr_actor.id,
            employee_id=req.employee_id,
            record_id=rec.id,
            previous_value=prev_val,
            updated_value={
                "status": rec.attendance_status,
                "working_minutes": rec.effective_working_seconds // 60,
            },
        )

    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        target_employee_id=req.employee_id,
        action=f"ATTENDANCE_CORRECTION_{norm_dec.upper()}",
        entity_type="ATTENDANCE_CORRECTION",
        entity_id=req.id,
        new_value={"status": req.status, "review_notes": req.review_notes},
        details=req.reason,
    )
    db.commit()
    db.refresh(req)
    api_metrics_service.cache.invalidate("hr:")
    return req
