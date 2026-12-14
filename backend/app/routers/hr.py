"""
Dedicated HR Portal APIs (Phase 3):
- HR Overview & Filter Facets (departments, teams, projects, statuses)
- Team Management (create/update teams & schedules, bulk/single employee team assignment)
- Privacy-Preserving Well-being Monitoring (k-anonymity enforced, zero private transcript exposure)
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth.dependencies import get_current_employee, require_hr
from ..config import settings
from ..database import get_db
from ..models.attendance import (
    AttendanceSession,
    DailyAttendance,
    EmployeeDevice,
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
from ..schemas.attendance import TeamScheduleCreate
from ..services.api_metrics_service import api_metrics_service
from ..services.hr_management_service import (
    EAP_ASSISTANCE_INFO,
    NON_DIAGNOSTIC_DISCLAIMER,
    VALID_FOLLOWUP_STATUSES,
    assert_team_access,
    record_hr_activity,
    sync_employee_org_links,
)
from ..services.team_schedule_service import team_schedule_service

router = APIRouter(prefix="/hr", tags=["HR Portal & Wellbeing"])


class TeamBulkAssignRequest(BaseModel):
    employee_ids: List[int] = Field(min_length=1, max_length=600)
    team_name: str = Field(min_length=1, max_length=120)
    project_name: Optional[str] = Field(default=None, max_length=150)
    department: Optional[str] = Field(default=None, max_length=100)
    effective_from: Optional[date] = None


@router.get("/overview")
def get_hr_overview(
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    cached = api_metrics_service.cache.get("hr:overview")
    if cached is not None:
        return cached

    employees = db.query(Employee).all()
    total_employees = len(employees)
    active_accounts = sum(1 for e in employees if e.is_active)

    status_counts = Counter((e.attendance_status or "Active") for e in employees)
    dept_counts = Counter((e.department or "General") for e in employees)
    team_counts = Counter((e.team or "Unassigned") for e in employees)
    projects = sorted({e.project for e in employees if e.project})
    departments = sorted({e.department for e in employees if e.department})
    teams = sorted({e.team for e in employees if e.team})

    today = date.today()
    trend_start = today - timedelta(days=13)
    recent_daily_records = (
        db.query(DailyAttendance)
        .filter(DailyAttendance.attendance_date >= trend_start)
        .all()
    )
    today_records = [r for r in recent_daily_records if r.attendance_date == today]
    today_status_counts = Counter(r.attendance_status for r in today_records)

    trend_buckets: dict[str, Counter] = defaultdict(Counter)
    for r in recent_daily_records:
        trend_buckets[r.attendance_date.isoformat()][r.attendance_status] += 1
    attendance_trends = []
    for offset in range(13, -1, -1):
        d_str = (today - timedelta(days=offset)).isoformat()
        cnt = trend_buckets.get(d_str, Counter())
        attendance_trends.append(
            {
                "date": d_str,
                "present": cnt.get("Present", 0) + cnt.get("Half Day", 0),
                "late": cnt.get("Late", 0),
                "absent": cnt.get("Absent", 0),
                "leave": cnt.get("On Leave", 0),
            }
        )

    present_employees = (
        today_status_counts.get("Present", 0)
        + today_status_counts.get("Late", 0)
        + today_status_counts.get("Half Day", 0)
    )
    absent_employees = today_status_counts.get("Absent", 0)
    leave_employees = today_status_counts.get("On Leave", 0)
    att_denom = present_employees + absent_employees + leave_employees
    attendance_percentage = (
        round(((present_employees + leave_employees) / att_denom) * 100.0, 1)
        if att_denom > 0
        else 0.0
    )

    pending_corrections = (
        db.query(func.count(AttendanceCorrectionRequest.id))
        .filter(AttendanceCorrectionRequest.status == "pending")
        .scalar()
        or 0
    )
    pending_ot = (
        db.query(func.count(OvertimeRecord.id))
        .filter(OvertimeRecord.status.in_(("Pending", "Needs Review")))
        .scalar()
        or 0
    )
    pending_devices = (
        db.query(func.count(EmployeeDevice.id))
        .filter(EmployeeDevice.status == "pending")
        .scalar()
        or 0
    )
    pending_followups = (
        db.query(func.count(WellbeingFollowup.id))
        .filter(WellbeingFollowup.status.in_(("pending", "in_progress")))
        .scalar()
        or 0
    )
    incomplete_sessions = (
        db.query(func.count(AttendanceSession.id))
        .filter(AttendanceSession.status.in_(("incomplete", "recovered")))
        .scalar()
        or 0
    )

    # K-anonymized recent 30-day wellbeing summary
    cutoff = datetime.utcnow() - timedelta(days=30)
    recent_sentiments = (
        db.query(
            SentimentPrediction.employee_id,
            SentimentPrediction.primary_emotion,
            SentimentPrediction.polarity,
            SentimentPrediction.context_category,
        )
        .filter(
            SentimentPrediction.is_deleted == False,
            SentimentPrediction.created_at >= cutoff,
        )
        .all()
    )
    emp_dept_map = {e.id: (e.department or "General") for e in employees}
    distinct_wellbeing_emps = {row[0] for row in recent_sentiments}
    positive_signals = sum(1 for row in recent_sentiments if row[2] == "positive")
    workload_signals = sum(1 for row in recent_sentiments if (row[3] or "") in ("workload", "stress"))
    total_signals = len(recent_sentiments)

    # Department alerts where distinct employees >= threshold and workload concern >= 35%
    min_group = settings.HR_MIN_AGGREGATION_THRESHOLD
    by_dept = defaultdict(list)
    dept_emps = defaultdict(set)
    for eid, emo, pol, ctx in recent_sentiments:
        d = emp_dept_map.get(eid, "General")
        by_dept[d].append((emo, pol, ctx))
        dept_emps[d].add(eid)

    wellbeing_alerts = []
    for d, items in sorted(by_dept.items()):
        if len(dept_emps[d]) >= min_group and items:
            stress_rate = sum(1 for _, _, ctx in items if (ctx or "") in ("workload", "stress")) / len(items)
            if stress_rate >= 0.35:
                wellbeing_alerts.append(
                    {
                        "department": d,
                        "employee_count": len(dept_emps[d]),
                        "workload_concern_rate": round(stress_rate, 3),
                        "severity": "high" if stress_rate >= 0.55 else "elevated",
                    }
                )

    cutoff = datetime.utcnow() - timedelta(days=30)
    recent_checkins = (
        db.query(WellbeingCheckin)
        .filter(WellbeingCheckin.created_at >= cutoff)
        .all()
    )
    avg_mood = (
        round(sum(c.mood_score for c in recent_checkins) / len(recent_checkins), 2)
        if recent_checkins
        else None
    )
    avg_workload = (
        round(sum(c.workload_level for c in recent_checkins) / len(recent_checkins), 2)
        if recent_checkins
        else None
    )

    result = {
        "headcount": {
            "total_employees": total_employees,
            "active_accounts": active_accounts,
            "inactive_accounts": total_employees - active_accounts,
            "departments_count": len(departments),
            "teams_count": len(teams),
            "projects_count": len(projects),
        },
        "attendance_snapshot": {
            "date": today.isoformat(),
            "directory_status_counts": dict(status_counts),
            "today_tracked_records": len(today_records),
            "today_tracked_breakdown": dict(today_status_counts),
            "present_employees": present_employees,
            "absent_employees": absent_employees,
            "attendance_percentage": attendance_percentage,
            "attendance_trends": attendance_trends,
        },
        "pending_actions": {
            "pending_correction_requests": int(pending_corrections),
            "pending_ot_approvals": int(pending_ot),
            "pending_device_approvals": int(pending_devices),
            "pending_wellbeing_followups": int(pending_followups),
            "incomplete_sessions": int(incomplete_sessions),
            "total_pending": int(
                pending_corrections + pending_ot + pending_devices + pending_followups + incomplete_sessions
            ),
        },
        "wellbeing_snapshot": {
            "window_days": 30,
            "k_anonymity_threshold": min_group,
            "distinct_employees_participating": len(distinct_wellbeing_emps),
            "total_signals": total_signals,
            "positive_rate": round(positive_signals / total_signals, 4) if total_signals else 0.0,
            "workload_concern_rate": round(workload_signals / total_signals, 4) if total_signals else 0.0,
            "department_alerts": wellbeing_alerts,
            "checkins_30d_count": len(recent_checkins),
            "avg_mood_score": avg_mood,
            "avg_workload_level": avg_workload,
            "disclaimer": NON_DIAGNOSTIC_DISCLAIMER,
        },
        "filter_options": {
            "departments": departments,
            "teams": teams,
            "projects": projects,
            "attendance_statuses": sorted(set(status_counts.keys()) | {"Present", "Remote", "In Meeting", "On Leave", "Active"}),
        },
        "department_headcounts": [
            {"department": k, "count": v} for k, v in sorted(dept_counts.items())
        ],
        "team_headcounts": [
            {"team": k, "count": v} for k, v in sorted(team_counts.items())
        ],
    }
    api_metrics_service.cache.set("hr:overview", result, ttl_seconds=10.0)
    return result


@router.get("/teams")
def list_hr_teams(
    search: Optional[str] = None,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    team_schedule_service.ensure_default_schedules(db)
    schedules = db.query(TeamSchedule).order_by(TeamSchedule.team_name.asc()).all()
    sched_by_name = {s.team_name: s for s in schedules}

    employees = db.query(Employee).all()
    members_by_team: dict[str, list[Employee]] = defaultdict(list)
    for emp in employees:
        tname = emp.team or "Unassigned"
        members_by_team[tname].append(emp)

    # K-anonymized team wellbeing aggregation
    min_group = settings.HR_MIN_AGGREGATION_THRESHOLD
    cutoff = datetime.utcnow() - timedelta(days=30)
    sentiments = (
        db.query(
            SentimentPrediction.employee_id,
            SentimentPrediction.primary_emotion,
            SentimentPrediction.polarity,
            SentimentPrediction.context_category,
        )
        .filter(
            SentimentPrediction.is_deleted == False,
            SentimentPrediction.created_at >= cutoff,
        )
        .all()
    )
    emp_team_map = {e.id: (e.team or "Unassigned") for e in employees}
    team_sentiments: dict[str, list[tuple]] = defaultdict(list)
    team_sent_emps: dict[str, set[int]] = defaultdict(set)
    for eid, emo, pol, ctx in sentiments:
        t = emp_team_map.get(eid, "Unassigned")
        team_sentiments[t].append((emo, pol, ctx))
        team_sent_emps[t].add(eid)

    all_team_names = sorted(set(sched_by_name.keys()) | set(members_by_team.keys()))
    if search and search.strip():
        q = search.strip().lower()
        all_team_names = [t for t in all_team_names if q in t.lower()]

    teams_out = []
    for tname in all_team_names:
        members = members_by_team.get(tname, [])
        sched = sched_by_name.get(tname)
        projects = sorted({m.project for m in members if m.project})
        departments = sorted({m.department for m in members if m.department})
        present_count = sum(1 for m in members if (m.attendance_status or "Active") in ("Present", "Active", "Remote", "In Meeting"))

        t_sigs = team_sentiments.get(tname, [])
        t_distinct = len(team_sent_emps.get(tname, set()))
        if t_distinct >= min_group and t_sigs:
            pos_rate = round(sum(1 for _, pol, _ in t_sigs if pol == "positive") / len(t_sigs), 4)
            stress_rate = round(sum(1 for _, _, ctx in t_sigs if (ctx or "") in ("workload", "stress")) / len(t_sigs), 4)
            dom_emo = Counter(emo for emo, _, _ in t_sigs).most_common(1)[0][0]
            wellbeing = {
                "suppressed_for_privacy": False,
                "participating_employees": t_distinct,
                "signal_count": len(t_sigs),
                "dominant_emotion": dom_emo,
                "positive_rate": pos_rate,
                "workload_concern_rate": stress_rate,
            }
        else:
            wellbeing = {
                "suppressed_for_privacy": True,
                "participating_employees": t_distinct,
                "signal_count": len(t_sigs),
                "dominant_emotion": None,
                "positive_rate": None,
                "workload_concern_rate": None,
            }

        teams_out.append(
            {
                "team_name": tname,
                "has_schedule": sched is not None,
                "schedule": team_schedule_service.serialize_schedule(sched) if sched else None,
                "member_count": len(members),
                "active_member_count": sum(1 for m in members if m.is_active),
                "present_count": present_count,
                "departments": departments,
                "projects": projects,
                "members": [
                    {
                        "id": m.id,
                        "employee_code": m.employee_code,
                        "full_name": m.full_name,
                        "email": m.email,
                        "department": m.department,
                        "project": m.project,
                        "attendance_status": m.attendance_status,
                        "role": m.role.value,
                    }
                    for m in members[:50]
                ],
                "wellbeing": wellbeing,
            }
        )

    return {"total_teams": len(teams_out), "teams": teams_out}


@router.post("/teams")
def upsert_hr_team(
    payload: TeamScheduleCreate,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    sched = team_schedule_service.upsert_schedule(db, payload, hr_actor.id)
    team_name = sched.team_name
    team_obj = db.query(Team).filter(Team.name == team_name).first()
    if not team_obj:
        team_obj = Team(name=team_name, schedule_id=sched.id)
        db.add(team_obj)
    else:
        team_obj.schedule_id = sched.id
    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        action="UPSERT_TEAM",
        entity_type="TEAM",
        entity_id=team_name,
        new_value={"team_name": team_name, "project_name": sched.project_name},
    )
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return team_schedule_service.serialize_schedule(sched)


@router.post("/teams/assign")
def bulk_assign_employees_to_team(
    payload: TeamBulkAssignRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    team_name = payload.team_name.strip()
    project_name = payload.project_name.strip() if payload.project_name and payload.project_name.strip() else None
    dept = payload.department.strip() if payload.department and payload.department.strip() else None
    eff = payload.effective_from or date.today()

    updated = []
    for emp_id in payload.employee_ids:
        hist = team_schedule_service.assign_employee_team(
            db,
            employee_id=emp_id,
            team_name=team_name,
            project_name=project_name,
            effective_from=eff,
            actor_id=hr_actor.id,
        )
        if dept:
            emp = db.query(Employee).filter(Employee.id == emp_id).first()
            if emp:
                emp.department = dept
                sync_employee_org_links(db, emp)
                db.commit()
        else:
            emp = db.query(Employee).filter(Employee.id == emp_id).first()
            if emp:
                sync_employee_org_links(db, emp)
                db.commit()
        updated.append(
            {
                "employee_id": hist.employee_id,
                "team_name": hist.team_name,
                "project_name": hist.project_name,
                "effective_from": hist.effective_from.isoformat(),
            }
        )

    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        action="HR_TEAM_ASSIGN",
        entity_type="TEAM",
        entity_id=team_name,
        details=f"Assigned {len(updated)} employee(s) to {team_name}",
    )
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return {"assigned_count": len(updated), "team_name": team_name, "assignments": updated}


@router.get("/wellbeing")
def get_hr_wellbeing_monitoring(
    department: Optional[str] = None,
    team: Optional[str] = None,
    days: int = Query(30, ge=1, le=365),
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    """
    Filterable HR Wellbeing Monitoring across departments & teams.
    Enforces k-anonymity threshold and never exposes individual transcripts.
    """
    min_group = settings.HR_MIN_AGGREGATION_THRESHOLD
    cutoff = datetime.utcnow() - timedelta(days=days)

    emp_q = db.query(Employee)
    if department and department.strip() and department.lower() != "all":
        emp_q = emp_q.filter(Employee.department == department.strip())
    if team and team.strip() and team.lower() != "all":
        emp_q = emp_q.filter(Employee.team == team.strip())
    matched_emps = emp_q.all()
    emp_map = {e.id: e for e in matched_emps}

    if not emp_map:
        return {
            "window_days": days,
            "k_anonymity_threshold": min_group,
            "total_analyzed": 0,
            "participating_employees": 0,
            "dominant_emotion": "neutral",
            "positive_rate": 0.0,
            "workload_concern_rate": 0.0,
            "emotion_distribution": {},
            "team_aggregates": [],
            "department_aggregates": [],
            "privacy_note": "No employees match the selected filters.",
        }

    records = (
        db.query(SentimentPrediction)
        .filter(
            SentimentPrediction.is_deleted == False,
            SentimentPrediction.created_at >= cutoff,
            SentimentPrediction.employee_id.in_(list(emp_map.keys())),
        )
        .all()
    )

    if not records:
        return {
            "window_days": days,
            "k_anonymity_threshold": min_group,
            "total_analyzed": 0,
            "participating_employees": 0,
            "dominant_emotion": "neutral",
            "positive_rate": 0.0,
            "workload_concern_rate": 0.0,
            "emotion_distribution": {},
            "team_aggregates": [],
            "department_aggregates": [],
            "privacy_note": "No consented wellbeing signals in the selected period.",
        }

    emotions = [r.primary_emotion for r in records]
    distinct_emps = {r.employee_id for r in records}
    pos_total = sum(1 for r in records if r.polarity == "positive")
    stress_total = sum(1 for r in records if (r.context_category or "") in ("workload", "stress"))

    def _aggregate(group_fn):
        buckets = defaultdict(list)
        bucket_emps = defaultdict(set)
        for r in records:
            emp = emp_map.get(r.employee_id)
            key = group_fn(emp) if emp else "General"
            buckets[key].append(r)
            bucket_emps[key].add(r.employee_id)
        out = []
        for g_name, grp_recs in sorted(buckets.items()):
            n_emps = len(bucket_emps[g_name])
            if n_emps < min_group:
                out.append(
                    {
                        "name": g_name,
                        "employee_count": n_emps,
                        "record_count": len(grp_recs),
                        "suppressed_for_privacy": True,
                        "dominant_emotion": None,
                        "positive_rate": None,
                        "workload_concern_rate": None,
                    }
                )
            else:
                g_pos = sum(1 for x in grp_recs if x.polarity == "positive")
                g_stress = sum(1 for x in grp_recs if (x.context_category or "") in ("workload", "stress"))
                g_dom = Counter(x.primary_emotion for x in grp_recs).most_common(1)[0][0]
                out.append(
                    {
                        "name": g_name,
                        "employee_count": n_emps,
                        "record_count": len(grp_recs),
                        "suppressed_for_privacy": False,
                        "dominant_emotion": g_dom,
                        "positive_rate": round(g_pos / len(grp_recs), 4),
                        "workload_concern_rate": round(g_stress / len(grp_recs), 4),
                    }
                )
        return out

    return {
        "window_days": days,
        "k_anonymity_threshold": min_group,
        "total_analyzed": len(records),
        "participating_employees": len(distinct_emps),
        "dominant_emotion": Counter(emotions).most_common(1)[0][0],
        "positive_rate": round(pos_total / len(records), 4),
        "workload_concern_rate": round(stress_total / len(records), 4),
        "emotion_distribution": dict(Counter(emotions)),
        "department_aggregates": _aggregate(lambda e: e.department or "General"),
        "team_aggregates": _aggregate(lambda e: e.team or "Unassigned"),
        "privacy_note": (
            f"Aggregated HR wellbeing monitoring only (k-anonymity threshold: >= {min_group} employees per group). "
            "Individual messages and personal identifiers are never exposed."
        ),
    }


# ==============================================================================
# DEPARTMENTS, SEGREGATED TEAMS, MANAGERS & DEPARTMENT/TEAM REPORTS
# ==============================================================================


class DepartmentUpsertRequest(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    code: Optional[str] = Field(default=None, max_length=32)
    description: Optional[str] = Field(default=None, max_length=500)
    head_employee_id: Optional[int] = None
    is_active: bool = True


class TeamManagerAssignRequest(BaseModel):
    manager_id: Optional[int] = None
    department_id: Optional[int] = None
    description: Optional[str] = Field(default=None, max_length=500)


class TeamMoveEmployeesRequest(BaseModel):
    employee_ids: List[int] = Field(min_length=1, max_length=500)
    effective_from: Optional[date] = None
    project_name: Optional[str] = Field(default=None, max_length=150)


@router.get("/departments")
def list_departments(
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    employees = db.query(Employee).all()
    for e in employees:
        if e.department_id is None:
            sync_employee_org_links(db, e)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()

    depts = db.query(Department).order_by(Department.name.asc()).all()
    emp_by_id = {e.id: e for e in employees}
    counts = Counter((e.department or "Engineering") for e in employees)
    active_counts = Counter((e.department or "Engineering") for e in employees if e.is_active)
    return [
        {
            "id": d.id,
            "name": d.name,
            "code": d.code,
            "description": d.description,
            "head_employee_id": d.head_employee_id,
            "head_name": emp_by_id[d.head_employee_id].full_name if d.head_employee_id in emp_by_id else None,
            "employee_count": counts.get(d.name, 0),
            "active_count": active_counts.get(d.name, 0),
            "is_active": d.is_active,
        }
        for d in depts
    ]


@router.post("/departments")
def create_department(
    payload: DepartmentUpsertRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    clean_name = " ".join(payload.name.strip().split())
    if db.query(Department).filter(func.lower(Department.name) == clean_name.lower()).first():
        raise HTTPException(status_code=400, detail="Department name already exists")
    clean_code = payload.code.strip().upper() if payload.code and payload.code.strip() else None
    if clean_code and db.query(Department).filter(Department.code == clean_code).first():
        raise HTTPException(status_code=400, detail="Department code already exists")
    if payload.head_employee_id is not None:
        if not db.query(Employee.id).filter(Employee.id == payload.head_employee_id).first():
            raise HTTPException(status_code=404, detail="Department head employee not found")

    dept = Department(
        name=clean_name,
        code=clean_code,
        description=payload.description.strip() if payload.description else None,
        head_employee_id=payload.head_employee_id,
        is_active=payload.is_active,
    )
    db.add(dept)
    db.flush()
    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        action="CREATE_DEPARTMENT",
        entity_type="DEPARTMENT",
        entity_id=dept.id,
        new_value={"name": dept.name, "code": dept.code},
    )
    db.commit()
    db.refresh(dept)
    api_metrics_service.cache.invalidate("hr:")
    return {
        "id": dept.id,
        "name": dept.name,
        "code": dept.code,
        "description": dept.description,
        "head_employee_id": dept.head_employee_id,
        "is_active": dept.is_active,
    }


@router.put("/departments/{dept_id}")
def update_department(
    dept_id: int,
    payload: DepartmentUpsertRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    dept = db.query(Department).filter(Department.id == dept_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found")
    clean_name = " ".join(payload.name.strip().split())
    dup = (
        db.query(Department)
        .filter(func.lower(Department.name) == clean_name.lower(), Department.id != dept_id)
        .first()
    )
    if dup:
        raise HTTPException(status_code=400, detail="Another department already uses this name")
    old_name = dept.name
    dept.name = clean_name
    dept.code = payload.code.strip().upper() if payload.code and payload.code.strip() else dept.code
    dept.description = payload.description.strip() if payload.description else None
    dept.head_employee_id = payload.head_employee_id
    dept.is_active = payload.is_active
    if old_name != clean_name:
        db.query(Employee).filter(Employee.department_id == dept.id).update({"department": clean_name})
    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        action="UPDATE_DEPARTMENT",
        entity_type="DEPARTMENT",
        entity_id=dept.id,
        previous_value={"name": old_name},
        new_value={"name": dept.name},
    )
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return {"id": dept.id, "name": dept.name, "code": dept.code, "is_active": dept.is_active}


@router.delete("/departments/{dept_id}")
def delete_department(
    dept_id: int,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    dept = db.query(Department).filter(Department.id == dept_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found")
    assigned_emp = (
        db.query(Employee.id)
        .filter((Employee.department_id == dept.id) | (func.lower(Employee.department) == dept.name.lower()))
        .first()
    )
    if assigned_emp:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete department while employees remain assigned to it",
        )
    assigned_team = db.query(Team.id).filter(Team.department_id == dept.id).first()
    if assigned_team:
        raise HTTPException(
            status_code=409,
            detail="Cannot delete department while teams are linked to it",
        )
    dept_name = dept.name
    db.delete(dept)
    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        action="DELETE_DEPARTMENT",
        entity_type="DEPARTMENT",
        entity_id=dept_id,
        previous_value={"name": dept_name},
        details=f"Deleted empty department '{dept_name}'",
    )
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return {"message": f"Department '{dept_name}' deleted", "id": dept_id}


@router.get("/teams/directory")
def list_segregated_teams_directory(
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    team_schedule_service.ensure_default_schedules(db)
    employees = db.query(Employee).all()
    for e in employees:
        if (e.team and e.team_id is None) or e.department_id is None:
            sync_employee_org_links(db, e)
    for sched in db.query(TeamSchedule).all():
        if not db.query(Team).filter(Team.name == sched.team_name).first():
            try:
                with db.begin_nested():
                    db.add(Team(name=sched.team_name, schedule_id=sched.id))
                    db.flush()
            except IntegrityError:
                pass
    try:
        db.commit()
    except IntegrityError:
        db.rollback()

    teams = db.query(Team).order_by(Team.name.asc()).all()
    dept_map = {d.id: d.name for d in db.query(Department).all()}
    emp_map = {e.id: e for e in employees}
    members_by_team = Counter(e.team for e in employees if e.team)
    return [
        {
            "id": t.id,
            "name": t.name,
            "department_id": t.department_id,
            "department_name": dept_map.get(t.department_id),
            "manager_id": t.manager_id,
            "manager_name": emp_map[t.manager_id].full_name if t.manager_id in emp_map else None,
            "manager_code": emp_map[t.manager_id].employee_code if t.manager_id in emp_map else None,
            "description": t.description,
            "member_count": members_by_team.get(t.name, 0),
            "is_active": t.is_active,
        }
        for t in teams
    ]


@router.put("/teams/{team_id}/manager")
def assign_team_manager(
    team_id: int,
    payload: TeamManagerAssignRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    team_obj = db.query(Team).filter(Team.id == team_id).first()
    if not team_obj:
        raise HTTPException(status_code=404, detail="Team not found")
    if payload.manager_id is not None:
        mgr = db.query(Employee).filter(Employee.id == payload.manager_id).first()
        if not mgr:
            raise HTTPException(status_code=404, detail="Manager employee not found")
    if payload.department_id is not None:
        if not db.query(Department.id).filter(Department.id == payload.department_id).first():
            raise HTTPException(status_code=404, detail="Department not found")
        team_obj.department_id = payload.department_id

    prev_mgr = team_obj.manager_id
    team_obj.manager_id = payload.manager_id
    if payload.description is not None:
        team_obj.description = payload.description.strip() or None
    if payload.manager_id is not None:
        db.query(Employee).filter(
            Employee.team == team_obj.name,
            Employee.id != payload.manager_id,
        ).update({"manager_id": payload.manager_id})

    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        target_employee_id=payload.manager_id,
        action="ASSIGN_TEAM_MANAGER",
        entity_type="TEAM",
        entity_id=team_obj.id,
        previous_value={"manager_id": prev_mgr},
        new_value={"manager_id": team_obj.manager_id},
    )
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return {
        "id": team_obj.id,
        "name": team_obj.name,
        "manager_id": team_obj.manager_id,
        "department_id": team_obj.department_id,
    }


class TeamUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    department_id: Optional[int] = None
    description: Optional[str] = Field(default=None, max_length=500)
    is_active: Optional[bool] = None


class TeamRemoveEmployeesRequest(BaseModel):
    employee_ids: List[int] = Field(min_length=1, max_length=600)


@router.put("/teams/{team_id}")
def update_segregated_team(
    team_id: int,
    payload: TeamUpdateRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    team_obj = db.query(Team).filter(Team.id == team_id).first()
    if not team_obj:
        raise HTTPException(status_code=404, detail="Team not found")
    old_name = team_obj.name
    if payload.name is not None:
        clean_name = " ".join(payload.name.strip().split())
        if not clean_name:
            raise HTTPException(status_code=400, detail="Team name cannot be empty")
        dup = db.query(Team).filter(func.lower(Team.name) == clean_name.lower(), Team.id != team_id).first()
        if dup:
            raise HTTPException(status_code=400, detail="Another team already uses this name")
        team_obj.name = clean_name
        if old_name != clean_name:
            db.query(Employee).filter(
                (Employee.team_id == team_obj.id) | (Employee.team == old_name)
            ).update({"team": clean_name, "team_id": team_obj.id}, synchronize_session=False)
            if team_obj.schedule_id:
                sched = db.query(TeamSchedule).filter(TeamSchedule.id == team_obj.schedule_id).first()
                if sched and not db.query(TeamSchedule).filter(TeamSchedule.team_name == clean_name, TeamSchedule.id != sched.id).first():
                    sched.team_name = clean_name
    if payload.department_id is not None:
        if not db.query(Department.id).filter(Department.id == payload.department_id).first():
            raise HTTPException(status_code=404, detail="Department not found")
        team_obj.department_id = payload.department_id
    if payload.description is not None:
        team_obj.description = payload.description.strip() or None
    if payload.is_active is not None:
        team_obj.is_active = payload.is_active

    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        action="UPDATE_TEAM",
        entity_type="TEAM",
        entity_id=team_obj.id,
        previous_value={"name": old_name},
        new_value={"name": team_obj.name, "department_id": team_obj.department_id},
    )
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return {
        "id": team_obj.id,
        "name": team_obj.name,
        "department_id": team_obj.department_id,
        "description": team_obj.description,
        "is_active": team_obj.is_active,
    }


@router.post("/teams/{team_id}/remove")
def remove_employees_from_team(
    team_id: int,
    payload: TeamRemoveEmployeesRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    team_obj = db.query(Team).filter(Team.id == team_id).first()
    if not team_obj:
        raise HTTPException(status_code=404, detail="Team not found")
    removed = []
    for eid in payload.employee_ids:
        emp = db.query(Employee).filter(Employee.id == eid).first()
        if not emp:
            raise HTTPException(status_code=404, detail=f"Employee {eid} not found")
        if emp.team_id == team_obj.id or emp.team == team_obj.name:
            emp.team = None
            emp.team_id = None
            if team_obj.manager_id and emp.manager_id == team_obj.manager_id:
                emp.manager_id = None
            if team_obj.manager_id == emp.id:
                team_obj.manager_id = None
            removed.append(emp.id)
    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        action="REMOVE_TEAM_EMPLOYEES",
        entity_type="TEAM",
        entity_id=team_obj.id,
        new_value={"team": team_obj.name, "removed_employee_ids": removed},
    )
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return {"team_id": team_obj.id, "team_name": team_obj.name, "removed_count": len(removed), "removed_ids": removed}


@router.post("/teams/{team_id}/move")
def move_employees_to_team(
    team_id: int,
    payload: TeamMoveEmployeesRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    team_obj = db.query(Team).filter(Team.id == team_id).first()
    if not team_obj:
        raise HTTPException(status_code=404, detail="Target team not found")

    if not db.query(TeamSchedule).filter(TeamSchedule.team_name == team_obj.name).first():
        db.add(TeamSchedule(team_name=team_obj.name, project_name=payload.project_name))
        db.commit()

    eff = payload.effective_from or date.today()
    moved = []
    for eid in payload.employee_ids:
        emp = db.query(Employee).filter(Employee.id == eid).first()
        if not emp:
            raise HTTPException(status_code=404, detail=f"Employee {eid} not found")
        prev_team = emp.team
        team_schedule_service.assign_employee_team(
            db,
            employee_id=eid,
            team_name=team_obj.name,
            project_name=payload.project_name or emp.project,
            effective_from=eff,
            actor_id=hr_actor.id,
        )
        emp.team = team_obj.name
        emp.team_id = team_obj.id
        if team_obj.manager_id and emp.id != team_obj.manager_id:
            emp.manager_id = team_obj.manager_id
        moved.append({"employee_id": emp.id, "from_team": prev_team, "to_team": team_obj.name})

    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        action="MOVE_TEAM_EMPLOYEES",
        entity_type="TEAM",
        entity_id=team_obj.id,
        new_value={"team": team_obj.name, "moved": moved},
    )
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return {"team_id": team_obj.id, "team_name": team_obj.name, "moved_count": len(moved), "moved": moved}


@router.get("/teams/{team_id}/members")
def get_segregated_team_members(
    team_id: int,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    """Segregated team employee roster: accessible to HR/Admin or that team's assigned manager only."""
    team_obj = db.query(Team).filter(Team.id == team_id).first()
    if not team_obj:
        raise HTTPException(status_code=404, detail="Team not found")
    assert_team_access(db, current_employee, team_obj)

    members = (
        db.query(Employee)
        .filter((Employee.team_id == team_obj.id) | (Employee.team == team_obj.name))
        .order_by(Employee.full_name.asc())
        .all()
    )
    return {
        "team_id": team_obj.id,
        "team_name": team_obj.name,
        "manager_id": team_obj.manager_id,
        "member_count": len(members),
        "members": [
            {
                "id": m.id,
                "employee_code": m.employee_code,
                "full_name": m.full_name,
                "email": m.email,
                "department": m.department,
                "designation": m.designation,
                "employment_status": m.employment_status,
                "attendance_status": m.attendance_status,
                "is_active": m.is_active,
            }
            for m in members
        ],
    }


@router.get("/reports/team-attendance")
def get_team_wise_attendance_summary(
    team_id: Optional[int] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    end_d = end_date or date.today()
    start_d = start_date or (end_d - timedelta(days=6))

    if team_id is not None:
        t_obj = db.query(Team).filter(Team.id == team_id).first()
        if not t_obj:
            raise HTTPException(status_code=404, detail="Team not found")
        assert_team_access(db, current_employee, t_obj)
        teams = [t_obj]
    elif current_employee.role in (EmployeeRole.HR, EmployeeRole.ADMIN, EmployeeRole.SUPER_ADMIN):
        teams = db.query(Team).order_by(Team.name.asc()).all()
    else:
        teams = db.query(Team).filter(Team.manager_id == current_employee.id).order_by(Team.name.asc()).all()
        if not teams:
            raise HTTPException(status_code=403, detail="Not authorized to view team attendance reports")

    all_emps = db.query(Employee).all()
    emps_by_team: dict[str, list[Employee]] = defaultdict(list)
    for e in all_emps:
        emps_by_team[e.team or "Unassigned"].append(e)

    recs = (
        db.query(DailyAttendance)
        .filter(DailyAttendance.attendance_date >= start_d, DailyAttendance.attendance_date <= end_d)
        .all()
    )
    recs_by_emp: dict[int, list[DailyAttendance]] = defaultdict(list)
    for r in recs:
        recs_by_emp[r.employee_id].append(r)

    summaries = []
    for t in teams:
        t_emps = emps_by_team.get(t.name, [])
        t_recs = [r for e in t_emps for r in recs_by_emp.get(e.id, [])]
        c = Counter(r.attendance_status for r in t_recs)
        present = c.get("Present", 0) + c.get("Late", 0) + c.get("Half Day", 0)
        absent = c.get("Absent", 0)
        leave = c.get("On Leave", 0)
        hours = round(sum(max(0, r.effective_working_seconds) for r in t_recs) / 3600.0, 2)
        total_tracked = present + absent + leave
        summaries.append(
            {
                "team_id": t.id,
                "team_name": t.name,
                "member_count": len(t_emps),
                "present_records": present,
                "late_records": c.get("Late", 0),
                "absent_records": absent,
                "leave_records": leave,
                "total_hours": hours,
                "attendance_rate_pct": round(((present + leave) / total_tracked) * 100.0, 1)
                if total_tracked
                else 0.0,
            }
        )
    return {"start_date": start_d.isoformat(), "end_date": end_d.isoformat(), "teams": summaries}


@router.get("/reports/department")
def get_department_wise_report(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    end_d = end_date or date.today()
    start_d = start_date or (end_d - timedelta(days=29))
    min_group = settings.HR_MIN_AGGREGATION_THRESHOLD

    emps = db.query(Employee).all()
    emps_by_dept: dict[str, list[Employee]] = defaultdict(list)
    for e in emps:
        emps_by_dept[e.department or "Engineering"].append(e)

    recs = (
        db.query(DailyAttendance)
        .filter(DailyAttendance.attendance_date >= start_d, DailyAttendance.attendance_date <= end_d)
        .all()
    )
    recs_by_emp: dict[int, list[DailyAttendance]] = defaultdict(list)
    for r in recs:
        recs_by_emp[r.employee_id].append(r)

    checkins = (
        db.query(WellbeingCheckin)
        .filter(WellbeingCheckin.checkin_date >= start_d, WellbeingCheckin.checkin_date <= end_d)
        .all()
    )
    chk_by_dept: dict[str, list[WellbeingCheckin]] = defaultdict(list)
    for ch in checkins:
        chk_by_dept[ch.department or "Engineering"].append(ch)

    rows = []
    for dept_name in sorted(emps_by_dept.keys()):
        d_emps = emps_by_dept[dept_name]
        d_recs = [r for e in d_emps for r in recs_by_emp.get(e.id, [])]
        c = Counter(r.attendance_status for r in d_recs)
        present = c.get("Present", 0) + c.get("Late", 0) + c.get("Half Day", 0)
        absent = c.get("Absent", 0)
        leave = c.get("On Leave", 0)
        d_chks = chk_by_dept.get(dept_name, [])
        distinct_chk_emps = {x.employee_id for x in d_chks}
        suppressed = len(distinct_chk_emps) < min_group
        rows.append(
            {
                "department": dept_name,
                "headcount": len(d_emps),
                "active_count": sum(1 for e in d_emps if e.is_active),
                "teams": sorted({e.team for e in d_emps if e.team}),
                "present_records": present,
                "late_records": c.get("Late", 0),
                "absent_records": absent,
                "leave_records": leave,
                "total_hours": round(sum(max(0, r.effective_working_seconds) for r in d_recs) / 3600.0, 2),
                "wellbeing_suppressed_for_privacy": suppressed,
                "avg_mood_score": None if suppressed or not d_chks else round(sum(x.mood_score for x in d_chks) / len(d_chks), 2),
                "avg_workload_level": None if suppressed or not d_chks else round(sum(x.workload_level for x in d_chks) / len(d_chks), 2),
            }
        )
    return {
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "k_anonymity_threshold": min_group,
        "disclaimer": NON_DIAGNOSTIC_DISCLAIMER,
        "departments": rows,
    }


# ==============================================================================
# EMPLOYEE WELLBEING CHECK-INS, EAP ASSISTANCE & HR FOLLOW-UPS
# ==============================================================================


class WellbeingCheckinCreateRequest(BaseModel):
    mood_score: int = Field(ge=1, le=5)
    workload_level: int = Field(ge=1, le=5)
    stress_level: int = Field(ge=1, le=5)
    energy_level: int = Field(ge=1, le=5)
    optional_feedback: Optional[str] = Field(default=None, max_length=1000)
    wants_hr_followup: bool = False
    is_anonymous: bool = False


class WellbeingFollowupCreateRequest(BaseModel):
    checkin_id: Optional[int] = None
    employee_id: Optional[int] = None
    followup_type: str = Field(default="1:1 Check-in", min_length=2, max_length=60)
    action_notes: str = Field(min_length=3, max_length=1000)
    scheduled_at: Optional[datetime] = None


class WellbeingFollowupUpdateRequest(BaseModel):
    status: Optional[str] = None
    action_notes: Optional[str] = Field(default=None, min_length=2, max_length=1000)


@router.get("/wellbeing/assistance")
def get_employee_assistance_info(
    _current: Employee = Depends(get_current_employee),
):
    return EAP_ASSISTANCE_INFO


@router.post("/wellbeing/checkins")
def submit_wellbeing_checkin(
    payload: WellbeingCheckinCreateRequest,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    fb = payload.optional_feedback.strip() if payload.optional_feedback and payload.optional_feedback.strip() else None
    checkin = WellbeingCheckin(
        employee_id=current_employee.id,
        department=current_employee.department,
        team=current_employee.team,
        mood_score=payload.mood_score,
        workload_level=payload.workload_level,
        stress_level=payload.stress_level,
        energy_level=payload.energy_level,
        optional_feedback=fb,
        wants_hr_followup=bool(payload.wants_hr_followup and not payload.is_anonymous),
        is_anonymous=bool(payload.is_anonymous),
        checkin_date=date.today(),
    )
    db.add(checkin)
    db.commit()
    db.refresh(checkin)
    api_metrics_service.cache.invalidate("hr:")
    return {
        "id": checkin.id,
        "checkin_date": checkin.checkin_date.isoformat(),
        "mood_score": checkin.mood_score,
        "workload_level": checkin.workload_level,
        "stress_level": checkin.stress_level,
        "energy_level": checkin.energy_level,
        "wants_hr_followup": checkin.wants_hr_followup,
        "is_anonymous": checkin.is_anonymous,
        "assistance": EAP_ASSISTANCE_INFO,
    }


@router.get("/wellbeing/my-checkins")
def get_my_wellbeing_checkins(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(WellbeingCheckin)
        .filter(WellbeingCheckin.employee_id == current_employee.id)
        .order_by(WellbeingCheckin.created_at.desc())
        .limit(30)
        .all()
    )
    return {
        "disclaimer": NON_DIAGNOSTIC_DISCLAIMER,
        "items": [
            {
                "id": r.id,
                "checkin_date": r.checkin_date.isoformat(),
                "mood_score": r.mood_score,
                "workload_level": r.workload_level,
                "stress_level": r.stress_level,
                "energy_level": r.energy_level,
                "optional_feedback": r.optional_feedback,
                "wants_hr_followup": r.wants_hr_followup,
                "is_anonymous": r.is_anonymous,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.get("/wellbeing/checkins")
def hr_get_wellbeing_checkins_summary(
    department: Optional[str] = None,
    team: Optional[str] = None,
    days: int = Query(30, ge=1, le=365),
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    """Privacy-preserving check-in summary + explicit HR follow-up requests (anonymous never reveals identity)."""
    min_group = settings.HR_MIN_AGGREGATION_THRESHOLD
    cutoff = date.today() - timedelta(days=days - 1)

    q = db.query(WellbeingCheckin).filter(WellbeingCheckin.checkin_date >= cutoff)
    if department and department.lower() != "all":
        q = q.filter(WellbeingCheckin.department == department.strip())
    if team and team.lower() != "all":
        q = q.filter(WellbeingCheckin.team == team.strip())
    rows = q.order_by(WellbeingCheckin.created_at.desc()).all()

    distinct_emps = {r.employee_id for r in rows}
    suppressed = len(distinct_emps) < min_group

    emp_ids_followup = {r.employee_id for r in rows if r.wants_hr_followup and not r.is_anonymous}
    emp_map = (
        {e.id: e for e in db.query(Employee).filter(Employee.id.in_(list(emp_ids_followup))).all()}
        if emp_ids_followup
        else {}
    )
    followup_requests = [
        {
            "checkin_id": r.id,
            "employee_id": r.employee_id,
            "employee_name": emp_map[r.employee_id].full_name if r.employee_id in emp_map else "Employee",
            "department": r.department,
            "team": r.team,
            "checkin_date": r.checkin_date.isoformat(),
            "workload_level": r.workload_level,
            "stress_level": r.stress_level,
            "optional_feedback": r.optional_feedback,
        }
        for r in rows
        if r.wants_hr_followup and not r.is_anonymous
    ]

    return {
        "disclaimer": NON_DIAGNOSTIC_DISCLAIMER,
        "window_days": days,
        "k_anonymity_threshold": min_group,
        "total_checkins": len(rows),
        "participating_employees": len(distinct_emps),
        "suppressed_for_privacy": suppressed,
        "averages": None
        if suppressed or not rows
        else {
            "mood_score": round(sum(r.mood_score for r in rows) / len(rows), 2),
            "workload_level": round(sum(r.workload_level for r in rows) / len(rows), 2),
            "stress_level": round(sum(r.stress_level for r in rows) / len(rows), 2),
            "energy_level": round(sum(r.energy_level for r in rows) / len(rows), 2),
        },
        "followup_requests": followup_requests,
        "assistance": EAP_ASSISTANCE_INFO,
    }


@router.get("/wellbeing/followups")
def list_wellbeing_followups(
    status_filter: Optional[str] = Query(default="all", alias="status"),
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    q = db.query(WellbeingFollowup)
    if status_filter and status_filter.lower() != "all":
        q = q.filter(WellbeingFollowup.status == status_filter.strip().lower())
    rows = q.order_by(WellbeingFollowup.created_at.desc()).limit(100).all()
    emp_ids = {r.employee_id for r in rows if r.employee_id} | {r.hr_actor_id for r in rows if r.hr_actor_id}
    emp_map = (
        {e.id: e for e in db.query(Employee).filter(Employee.id.in_(list(emp_ids))).all()}
        if emp_ids
        else {}
    )
    return {
        "disclaimer": NON_DIAGNOSTIC_DISCLAIMER,
        "items": [
            {
                "id": r.id,
                "checkin_id": r.checkin_id,
                "employee_id": r.employee_id,
                "employee_name": emp_map[r.employee_id].full_name if r.employee_id in emp_map else None,
                "hr_actor_id": r.hr_actor_id,
                "hr_actor_name": emp_map[r.hr_actor_id].full_name if r.hr_actor_id in emp_map else None,
                "followup_type": r.followup_type,
                "status": r.status,
                "action_notes": r.action_notes,
                "confidential_flag": r.confidential_flag,
                "scheduled_at": r.scheduled_at.isoformat() if r.scheduled_at else None,
                "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.post("/wellbeing/followups")
def create_wellbeing_followup(
    payload: WellbeingFollowupCreateRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    target_emp_id = payload.employee_id
    if payload.checkin_id is not None:
        chk = db.query(WellbeingCheckin).filter(WellbeingCheckin.id == payload.checkin_id).first()
        if not chk:
            raise HTTPException(status_code=404, detail="Check-in not found")
        if chk.is_anonymous:
            raise HTTPException(status_code=400, detail="Cannot link personal follow-up to an anonymous check-in")
        target_emp_id = target_emp_id or chk.employee_id

    if target_emp_id is not None:
        if not db.query(Employee.id).filter(Employee.id == target_emp_id).first():
            raise HTTPException(status_code=404, detail="Target employee not found")

    followup = WellbeingFollowup(
        checkin_id=payload.checkin_id,
        employee_id=target_emp_id,
        hr_actor_id=hr_actor.id,
        followup_type=payload.followup_type.strip(),
        status="pending",
        action_notes=payload.action_notes.strip(),
        confidential_flag=True,
        scheduled_at=payload.scheduled_at,
    )
    db.add(followup)
    db.flush()
    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        target_employee_id=target_emp_id,
        action="CREATE_WELLBEING_FOLLOWUP",
        entity_type="WELLBEING_FOLLOWUP",
        entity_id=followup.id,
        details=f"Recorded confidential wellbeing follow-up ({followup.followup_type})",
    )
    db.commit()
    db.refresh(followup)
    api_metrics_service.cache.invalidate("hr:")
    return {
        "id": followup.id,
        "checkin_id": followup.checkin_id,
        "employee_id": followup.employee_id,
        "followup_type": followup.followup_type,
        "status": followup.status,
        "confidential_flag": followup.confidential_flag,
    }


@router.patch("/wellbeing/followups/{followup_id}")
def update_wellbeing_followup(
    followup_id: int,
    payload: WellbeingFollowupUpdateRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    followup = db.query(WellbeingFollowup).filter(WellbeingFollowup.id == followup_id).first()
    if not followup:
        raise HTTPException(status_code=404, detail="Follow-up record not found")
    if payload.status is not None:
        st = payload.status.strip().lower()
        if st not in VALID_FOLLOWUP_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid status. Allowed: {', '.join(VALID_FOLLOWUP_STATUSES)}",
            )
        followup.status = st
        if st == "resolved":
            followup.resolved_at = datetime.utcnow()
    if payload.action_notes is not None:
        followup.action_notes = payload.action_notes.strip()

    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        target_employee_id=followup.employee_id,
        action="UPDATE_WELLBEING_FOLLOWUP",
        entity_type="WELLBEING_FOLLOWUP",
        entity_id=followup.id,
        new_value={"status": followup.status},
    )
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return {"id": followup.id, "status": followup.status, "resolved_at": followup.resolved_at}


# ==============================================================================
# HR ACTIVITY LOGS & RETENTION POLICY
# ==============================================================================


@router.get("/activity-logs")
def get_hr_activity_logs(
    action: Optional[str] = None,
    limit: int = Query(100, ge=1, le=500),
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    q = db.query(HRActivityLog)
    if action and action.lower() != "all":
        q = q.filter(HRActivityLog.action == action.strip().upper())
    rows = q.order_by(HRActivityLog.created_at.desc()).limit(limit).all()
    emp_ids = {r.actor_id for r in rows if r.actor_id} | {r.target_employee_id for r in rows if r.target_employee_id}
    emp_map = (
        {e.id: e.full_name for e in db.query(Employee).filter(Employee.id.in_(list(emp_ids))).all()}
        if emp_ids
        else {}
    )
    return [
        {
            "id": r.id,
            "actor_id": r.actor_id,
            "actor_name": emp_map.get(r.actor_id, "System"),
            "target_employee_id": r.target_employee_id,
            "target_employee_name": emp_map.get(r.target_employee_id) if r.target_employee_id else None,
            "action": r.action,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "details": r.details,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.post("/retention/apply")
def apply_hr_data_retention_policy(
    retention_days: int = Query(90, ge=7, le=730),
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    """Purges expired wellbeing check-in feedback beyond configured retention window."""
    cutoff_dt = datetime.utcnow() - timedelta(days=retention_days)
    purged_checkins = (
        db.query(WellbeingCheckin)
        .filter(WellbeingCheckin.created_at < cutoff_dt)
        .delete(synchronize_session=False)
    )
    purged_sentiments = (
        db.query(SentimentPrediction)
        .filter(SentimentPrediction.created_at < cutoff_dt, SentimentPrediction.is_deleted == True)
        .delete(synchronize_session=False)
    )
    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        action="RETENTION_POLICY_APPLIED",
        entity_type="PRIVACY_POLICY",
        details=f"Purged {purged_checkins} expired check-ins and {purged_sentiments} soft-deleted sentiment records older than {retention_days} days",
    )
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return {
        "retention_days": retention_days,
        "purged_checkins": int(purged_checkins),
        "purged_sentiments": int(purged_sentiments),
    }
