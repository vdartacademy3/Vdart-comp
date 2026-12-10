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
from sqlalchemy.orm import Session

from ..auth.dependencies import require_hr
from ..config import settings
from ..database import get_db
from ..models.attendance import DailyAttendance, TeamSchedule
from ..models.sentiment import SentimentPrediction
from ..models.user import AuditLog, Employee
from ..schemas.attendance import TeamScheduleCreate
from ..services.api_metrics_service import api_metrics_service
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
    today_records = (
        db.query(DailyAttendance)
        .filter(DailyAttendance.attendance_date == today)
        .all()
    )
    today_status_counts = Counter(r.attendance_status for r in today_records)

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
        },
        "wellbeing_snapshot": {
            "window_days": 30,
            "k_anonymity_threshold": min_group,
            "distinct_employees_participating": len(distinct_wellbeing_emps),
            "total_signals": total_signals,
            "positive_rate": round(positive_signals / total_signals, 4) if total_signals else 0.0,
            "workload_concern_rate": round(workload_signals / total_signals, 4) if total_signals else 0.0,
            "department_alerts": wellbeing_alerts,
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
                db.commit()
        updated.append(
            {
                "employee_id": hist.employee_id,
                "team_name": hist.team_name,
                "project_name": hist.project_name,
                "effective_from": hist.effective_from.isoformat(),
            }
        )

    db.add(
        AuditLog(
            employee_id=hr_actor.id,
            action="HR_TEAM_ASSIGN",
            resource=f"TEAM_{team_name}",
            details=f"Assigned {len(updated)} employee(s) to {team_name}",
        )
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
