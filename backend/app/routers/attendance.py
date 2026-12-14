import csv
import io
import threading
import time as _time
from collections import deque
from datetime import date, datetime, timedelta
from typing import Annotated, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..auth.dependencies import get_current_employee, require_hr
from ..database import get_db
from ..models.attendance import (
    AttendanceAuditLog,
    AttendanceException,
    AttendanceSession,
    DailyAttendance,
    EmployeeDevice,
    EmployeeLeaveRecord,
    TeamSchedule,
)
from ..models.hr import AttendanceCorrectionRequest as AttendanceCorrectionRequestModel
from ..models.user import Employee, EmployeeRole
from ..schemas.attendance import (
    AttendanceCorrectionRequest,
    AttendanceExceptionCreateRequest,
    AttendanceSyncBatchRequest,
    DeviceActionRequest,
    DeviceRegisterRequest,
    DeviceRegisterResponse,
    DeviceResponse,
    DeviceVerifyRequest,
    EmployeeAllocationRequest,
    IncompleteSessionResolveRequest,
    LeaveCreateRequest,
    OvertimeDecisionRequest,
    OvertimeEmployeeRequestInput,
    OvertimePolicyUpsertRequest,
    TeamScheduleCreate,
)
from ..services.attendance_audit_service import attendance_audit_service
from ..services.attendance_calculation_service import attendance_calculation_service
from ..services.attendance_sync_service import attendance_sync_service
from ..services.device_registration_service import device_registration_service
from ..services.hr_attendance_service import hr_attendance_service
from ..services.hr_management_service import (
    VALID_CORRECTION_STATUSES,
    get_monthly_attendance_summary,
    perform_check_in,
    perform_check_out,
    record_hr_activity,
    review_correction_request,
    sanitize_csv_cell,
)
from ..services.overtime_service import overtime_service
from ..services.team_schedule_service import team_schedule_service

router = APIRouter(prefix="/attendance", tags=["Automatic Attendance"])

_RATE_LOCK = threading.Lock()
_RATE_BUCKETS: Dict[str, deque] = {}


def enforce_rate_limit(bucket_key: str, max_requests: int = 120, window_seconds: int = 60) -> None:
    now = _time.monotonic()
    with _RATE_LOCK:
        dq = _RATE_BUCKETS.setdefault(bucket_key, deque())
        while dq and now - dq[0] > window_seconds:
            dq.popleft()
        if len(dq) >= max_requests:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Attendance API rate limit exceeded; retry shortly.",
            )
        dq.append(now)


def _device_to_dict(d: EmployeeDevice, emp: Optional[Employee] = None) -> dict:
    return {
        "id": d.id,
        "employee_id": d.employee_id,
        "employee_name": emp.full_name if emp else None,
        "employee_code": emp.employee_code if emp else None,
        "device_registration_id": d.device_registration_id,
        "device_label": d.device_label,
        "os_version": d.os_version,
        "status": d.status,
        "is_replacement_request": d.is_replacement_request,
        "replacement_reason": d.replacement_reason,
        "registered_at": d.registered_at,
        "approved_at": d.approved_at,
        "last_verified_at": d.last_verified_at,
    }


# ==============================================================================
# EMPLOYEE DEVICE REGISTRATION & VERIFICATION
# ==============================================================================


@router.post("/device/register", response_model=DeviceRegisterResponse)
def register_device(
    payload: DeviceRegisterRequest,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    auto_actor = (
        current_employee.id
        if current_employee.role in (EmployeeRole.ADMIN, EmployeeRole.SUPER_ADMIN)
        else None
    )
    device, raw_secret, msg = device_registration_service.register_device(
        db,
        current_employee,
        fingerprint_hash=payload.device_fingerprint_hash,
        device_label=payload.device_label,
        os_version=payload.os_version,
        is_replacement_request=payload.is_replacement_request,
        replacement_reason=payload.replacement_reason,
        auto_approve_actor_id=auto_actor,
    )
    return {
        "device": DeviceResponse(**_device_to_dict(device, current_employee)),
        "device_secret": raw_secret,
        "message": msg,
    }


@router.get("/device/status")
def get_my_device_status(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    devices = (
        db.query(EmployeeDevice)
        .filter(EmployeeDevice.employee_id == current_employee.id)
        .order_by(EmployeeDevice.registered_at.desc())
        .all()
    )
    active = next((d for d in devices if d.status == "active"), None)
    pending = next((d for d in devices if d.status == "pending"), None)
    return {
        "has_active_device": active is not None,
        "active_device": _device_to_dict(active, current_employee) if active else None,
        "pending_device": _device_to_dict(pending, current_employee) if pending else None,
        "tracking_policy": {
            "collected": [
                "System startup, shutdown, sleep/resume & lock/unlock timestamps",
                "Verified hardware device registration status",
                "System idle duration thresholds (unattended vs active work time)",
            ],
            "never_collected": [
                "Keystroke contents",
                "Screenshots or screen recordings",
                "Private messages, browser history or personal files",
                "Microphone audio or camera video",
            ],
        },
    }


@router.post("/device/verify")
def verify_my_device(
    payload: DeviceVerifyRequest,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    device = device_registration_service.verify_device(
        db,
        employee_id=current_employee.id,
        device_registration_id=payload.device_registration_id,
        fingerprint_hash=payload.device_fingerprint_hash,
        device_secret=payload.device_secret,
    )
    schedule, team_name, project_name = team_schedule_service.resolve_schedule_for_date(
        db, current_employee, date.today()
    )
    db.commit()
    return {
        "verified": True,
        "device_registration_id": device.device_registration_id,
        "team": team_name,
        "project": project_name,
        "schedule": TeamScheduleService_serialize(schedule) if schedule else None,
    }


def TeamScheduleService_serialize(schedule: Optional[TeamSchedule]):
    return team_schedule_service.serialize_schedule(schedule) if schedule else None


# ==============================================================================
# REALTIME & OFFLINE SESSION SYNCHRONIZATION
# ==============================================================================


@router.post("/sync")
def sync_attendance_events(
    batch: AttendanceSyncBatchRequest,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    enforce_rate_limit(f"sync:{current_employee.id}", max_requests=120, window_seconds=60)
    return attendance_sync_service.sync_batch(
        db, employee=current_employee, batch=batch
    )


@router.get("/my-summary")
def get_my_attendance_summary(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    monday = date.today() - timedelta(days=date.today().weekday())
    recs = (
        db.query(DailyAttendance)
        .filter(
            DailyAttendance.employee_id == current_employee.id,
            DailyAttendance.attendance_date >= monday,
        )
        .order_by(DailyAttendance.attendance_date.desc())
        .all()
    )
    schedule, team_name, project_name = team_schedule_service.resolve_schedule_for_date(
        db, current_employee, date.today()
    )
    return {
        "employee_id": current_employee.id,
        "employee_code": current_employee.employee_code,
        "team": team_name,
        "project": project_name,
        "schedule": TeamScheduleService_serialize(schedule),
        "week_start": monday.isoformat(),
        "records": [
            {
                "attendance_date": r.attendance_date.isoformat(),
                "status": r.attendance_status,
                "working_hours": round(r.effective_working_seconds / 3600.0, 2),
                "late_minutes": r.late_minutes,
                "first_startup": r.first_startup.isoformat() if r.first_startup else None,
                "last_logout": r.last_logout.isoformat() if r.last_logout else None,
            }
            for r in recs
        ],
    }


@router.get("/my-ot")
def get_my_overtime_summary(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    """Minimal isolated OT visibility for the signed-in employee."""
    return overtime_service.get_employee_minimal_ot_summary(db, current_employee)


@router.post("/ot/requests")
def submit_my_overtime_request(
    payload: OvertimeEmployeeRequestInput,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    enforce_rate_limit(f"ot_req:{current_employee.id}", max_requests=30, window_seconds=60)
    rec = overtime_service.submit_employee_ot_request(db, current_employee, payload)
    return {
        "id": rec.id,
        "calculation_date": rec.calculation_date.isoformat(),
        "potential_ot_minutes": rec.potential_ot_minutes,
        "requested_ot_minutes": rec.requested_ot_minutes,
        "approved_ot_minutes": rec.approved_ot_minutes,
        "status": rec.status,
    }


@router.post("/ot/records/{record_id}/cancel")
def cancel_my_overtime_record(
    record_id: int,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    enforce_rate_limit(f"ot_cancel:{current_employee.id}", max_requests=30, window_seconds=60)
    rec = overtime_service.cancel_employee_ot_record(db, current_employee, record_id)
    return {"id": rec.id, "status": rec.status, "approved_ot_minutes": rec.approved_ot_minutes}


# ==============================================================================
# HR / ADMIN ATTENDANCE MANAGEMENT (STRICTLY ADMIN / SUPER_ADMIN ONLY)
# ==============================================================================


@router.get("/hr/weekly")
def hr_weekly_attendance(
    week_start: Optional[date] = None,
    team: Optional[str] = None,
    project: Optional[str] = None,
    employee_id: Optional[int] = None,
    search: Optional[str] = None,
    status_filter: Annotated[Optional[str], Query(alias="status")] = None,
    ot_status: Optional[str] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    return hr_attendance_service.get_weekly_employee_matrix(
        db,
        week_start=week_start,
        team=team,
        project=project,
        employee_id=employee_id,
        search=search,
        status=status_filter,
        ot_status=ot_status,
        page=page,
        page_size=page_size,
    )


@router.get("/hr/weekly/{employee_id}")
def hr_employee_attendance_detail(
    employee_id: int,
    week_start: Optional[date] = None,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    return hr_attendance_service.get_employee_detail(
        db,
        employee_id,
        week_start=week_start,
    )


@router.put("/hr/records/{record_id}")
def hr_correct_attendance_record(
    record_id: int,
    payload: AttendanceCorrectionRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    rec = hr_attendance_service.correct_daily_record(
        db, record_id=record_id, payload=payload, hr_actor=hr_actor
    )
    return {
        "id": rec.id,
        "attendance_status": rec.attendance_status,
        "effective_working_minutes": rec.effective_working_seconds // 60,
        "hr_adjusted": rec.hr_adjusted,
        "adjustment_reason": rec.adjustment_reason,
    }


@router.get("/hr/incomplete-sessions")
def hr_list_incomplete_sessions(
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    sessions = (
        db.query(AttendanceSession)
        .filter(AttendanceSession.status.in_(["incomplete", "recovered"]))
        .order_by(AttendanceSession.session_start.desc())
        .limit(100)
        .all()
    )
    emp_map = {e.id: e for e in db.query(Employee).all()}
    return [
        {
            "id": s.id,
            "employee_id": s.employee_id,
            "employee_name": emp_map[s.employee_id].full_name if s.employee_id in emp_map else "Unknown",
            "employee_code": emp_map[s.employee_id].employee_code if s.employee_id in emp_map else None,
            "attendance_date": s.attendance_date.isoformat(),
            "session_start": s.session_start.isoformat(),
            "last_heartbeat_at": s.last_heartbeat_at.isoformat(),
            "active_minutes": s.active_seconds // 60,
            "status": s.status,
            "end_reason": s.end_reason,
        }
        for s in sessions
    ]


@router.post("/hr/incomplete-sessions/{session_id}/resolve")
def hr_resolve_incomplete_session(
    session_id: int,
    payload: IncompleteSessionResolveRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    sess = hr_attendance_service.resolve_incomplete_session(
        db, session_id=session_id, payload=payload, hr_actor=hr_actor
    )
    return {"id": sess.id, "status": sess.status, "end_reason": sess.end_reason}


# --- Team Schedules & Allocations ---


@router.get("/schedules")
def list_team_schedules(
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    team_schedule_service.ensure_default_schedules(db)
    schedules = db.query(TeamSchedule).order_by(TeamSchedule.team_name.asc()).all()
    return [team_schedule_service.serialize_schedule(s) for s in schedules]


@router.post("/schedules")
def create_or_update_team_schedule(
    payload: TeamScheduleCreate,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    sched = team_schedule_service.upsert_schedule(db, payload, hr_actor.id)
    return team_schedule_service.serialize_schedule(sched)


@router.post("/allocations")
def assign_employee_team_project(
    payload: EmployeeAllocationRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    hist = team_schedule_service.assign_employee_team(
        db,
        employee_id=payload.employee_id,
        team_name=payload.team_name,
        project_name=payload.project_name,
        effective_from=payload.effective_from,
        actor_id=hr_actor.id,
    )
    return {
        "id": hist.id,
        "employee_id": hist.employee_id,
        "team_name": hist.team_name,
        "project_name": hist.project_name,
        "effective_from": hist.effective_from.isoformat(),
    }


@router.post("/hr/leaves")
def register_approved_leave(
    payload: LeaveCreateRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    emp = db.query(Employee).filter(Employee.id == payload.employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    existing = (
        db.query(EmployeeLeaveRecord)
        .filter(
            EmployeeLeaveRecord.employee_id == payload.employee_id,
            EmployeeLeaveRecord.leave_date == payload.leave_date,
        )
        .first()
    )
    if existing:
        existing.leave_type = payload.leave_type
        existing.notes = payload.notes
        existing.is_approved = True
        existing.approved_by = hr_actor.id
        rec = existing
    else:
        rec = EmployeeLeaveRecord(
            employee_id=payload.employee_id,
            leave_date=payload.leave_date,
            leave_type=payload.leave_type,
            is_approved=True,
            approved_by=hr_actor.id,
            notes=payload.notes,
        )
        db.add(rec)
    attendance_audit_service.record(
        db,
        hr_action="LEAVE_APPROVED",
        reason=payload.notes or f"Approved {payload.leave_type} for {payload.leave_date.isoformat()}",
        actor_id=hr_actor.id,
        employee_id=emp.id,
    )
    attendance_calculation_service.recalculate_day(
        db, emp, payload.leave_date, preserve_hr_adjustment=False
    )
    db.commit()
    return {"employee_id": emp.id, "leave_date": payload.leave_date.isoformat(), "leave_type": rec.leave_type}


# --- HR Device Management & Audit Logs ---


@router.get("/hr/devices")
def hr_list_devices(
    status_filter: Optional[str] = None,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    query = db.query(EmployeeDevice)
    if status_filter and status_filter != "all":
        query = query.filter(EmployeeDevice.status == status_filter)
    devices = query.order_by(EmployeeDevice.registered_at.desc()).all()
    emp_map = {e.id: e for e in db.query(Employee).all()}
    return [_device_to_dict(d, emp_map.get(d.employee_id)) for d in devices]


@router.post("/hr/devices/{device_id}/approve")
def hr_approve_device(
    device_id: int,
    payload: Optional[DeviceActionRequest] = None,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    reason = payload.reason if payload and payload.reason else "HR device approval"
    device = device_registration_service.approve_device(db, device_id, hr_actor, reason=reason)
    emp = db.query(Employee).filter(Employee.id == device.employee_id).first()
    return _device_to_dict(device, emp)


@router.post("/hr/devices/{device_id}/deactivate")
def hr_deactivate_device(
    device_id: int,
    payload: Optional[DeviceActionRequest] = None,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    reason = payload.reason if payload and payload.reason else "HR device deactivation"
    device = device_registration_service.deactivate_device(db, device_id, hr_actor, reason=reason)
    emp = db.query(Employee).filter(Employee.id == device.employee_id).first()
    return _device_to_dict(device, emp)


@router.get("/hr/audit-logs")
def hr_attendance_audit_logs(
    limit: int = Query(100, ge=1, le=500),
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    logs = (
        db.query(AttendanceAuditLog)
        .order_by(AttendanceAuditLog.timestamp.desc())
        .limit(limit)
        .all()
    )
    emp_map = {e.id: e for e in db.query(Employee).all()}
    return [
        {
            "id": l.id,
            "record_id": l.record_id,
            "employee_id": l.employee_id,
            "employee_name": emp_map[l.employee_id].full_name if l.employee_id in emp_map else None,
            "actor_id": l.actor_id,
            "actor_name": emp_map[l.actor_id].full_name if l.actor_id in emp_map else "System",
            "hr_action": l.hr_action,
            "previous_value": l.previous_value,
            "updated_value": l.updated_value,
            "reason": l.reason,
            "timestamp": l.timestamp.isoformat(),
        }
        for l in logs
    ]


@router.get("/exceptions")
def list_attendance_exceptions(
    employee_id: Optional[int] = None,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    q = db.query(AttendanceException)
    if employee_id is not None:
        q = q.filter(AttendanceException.employee_id == employee_id)
    rows = q.order_by(AttendanceException.exception_date.desc()).limit(200).all()
    emp_map = {e.id: e for e in db.query(Employee).all()}
    return [
        {
            "id": r.id,
            "employee_id": r.employee_id,
            "employee_name": emp_map[r.employee_id].full_name if r.employee_id in emp_map else None,
            "exception_date": r.exception_date.isoformat(),
            "exception_type": r.exception_type,
            "start_time": r.start_time,
            "end_time": r.end_time,
            "reason": r.reason,
        }
        for r in rows
    ]


@router.post("/exceptions")
def create_attendance_exception(
    payload: AttendanceExceptionCreateRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    exc = team_schedule_service.create_exception(db, payload, hr_actor.id)
    emp = db.query(Employee).filter(Employee.id == payload.employee_id).first()
    if emp:
        attendance_calculation_service.recalculate_day(
            db, emp, payload.exception_date, preserve_hr_adjustment=False
        )
        db.commit()
    return {
        "id": exc.id,
        "employee_id": exc.employee_id,
        "exception_date": exc.exception_date.isoformat(),
        "exception_type": exc.exception_type,
        "reason": exc.reason,
    }


# ==============================================================================
# HR / ADMIN OVERTIME (OT) POLICY, APPROVAL WORKFLOW & REPORT EXPORT
# ==============================================================================


@router.get("/hr/ot/policies")
def hr_list_ot_policies(
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    return overtime_service.list_policies(db)


@router.post("/hr/ot/policies")
def hr_upsert_ot_policy(
    payload: OvertimePolicyUpsertRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    return overtime_service.upsert_policy(db, payload, hr_actor)


@router.get("/hr/ot/records")
def hr_list_ot_records(
    search: Optional[str] = None,
    team: Optional[str] = None,
    project: Optional[str] = None,
    status_filter: Annotated[Optional[str], Query(alias="status")] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    return overtime_service.list_hr_ot_records(
        db,
        search=search,
        team=team,
        project=project,
        status_filter=status_filter,
        start_date=start_date,
        end_date=end_date,
    )


@router.post("/hr/ot/records/{record_id}/decision")
def hr_decide_ot_record(
    record_id: int,
    payload: OvertimeDecisionRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    enforce_rate_limit(f"ot_decide:{hr_actor.id}", max_requests=120, window_seconds=60)
    rec = overtime_service.review_overtime_record(
        db, record_id=record_id, payload=payload, hr_actor=hr_actor
    )
    return {
        "id": rec.id,
        "employee_id": rec.employee_id,
        "calculation_date": rec.calculation_date.isoformat(),
        "potential_ot_minutes": rec.potential_ot_minutes,
        "approved_ot_minutes": rec.approved_ot_minutes,
        "status": rec.status,
    }


@router.get("/hr/ot/export")
def hr_export_ot_report(
    fmt: Annotated[str, Query(alias="format", pattern="^(csv|xlsx)$")] = "csv",
    search: Optional[str] = None,
    team: Optional[str] = None,
    project: Optional[str] = None,
    status_filter: Annotated[Optional[str], Query(alias="status")] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    content = overtime_service.export_ot_report(
        db,
        fmt=fmt,
        search=search,
        team=team,
        project=project,
        status_filter=status_filter,
        start_date=start_date,
        end_date=end_date,
    )
    if fmt == "xlsx":
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=vcamp_overtime_report.xlsx"},
        )
    return Response(
        content=content,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=vcamp_overtime_report.csv"},
    )


# ==============================================================================
# CHECK-IN / CHECK-OUT, MONTHLY SUMMARIES, HISTORY & CORRECTION REQUESTS
# ==============================================================================


class CheckInOutRequest(BaseModel):
    timezone: Optional[str] = Field(default=None, max_length=64)


class EmployeeCorrectionSubmitRequest(BaseModel):
    attendance_date: date
    requested_status: str = Field(min_length=2, max_length=32)
    requested_check_in: Optional[datetime] = None
    requested_check_out: Optional[datetime] = None
    requested_working_minutes: Optional[int] = Field(default=None, ge=0, le=1440)
    timezone_name: str = Field(default="UTC", max_length=64)
    reason: str = Field(min_length=3, max_length=500)


class CorrectionReviewRequest(BaseModel):
    decision: str = Field(pattern="^(approved|rejected)$")
    review_notes: Optional[str] = Field(default=None, max_length=500)


@router.post("/check-in")
def employee_check_in(
    payload: Optional[CheckInOutRequest] = None,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    enforce_rate_limit(f"checkin:{current_employee.id}", max_requests=30, window_seconds=60)
    return perform_check_in(
        db,
        current_employee,
        timezone_name=payload.timezone if payload else None,
    )


@router.post("/check-out")
def employee_check_out(
    payload: Optional[CheckInOutRequest] = None,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    enforce_rate_limit(f"checkout:{current_employee.id}", max_requests=30, window_seconds=60)
    return perform_check_out(
        db,
        current_employee,
        timezone_name=payload.timezone if payload else None,
    )


@router.get("/my-history")
def get_my_attendance_history(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    status_filter: Annotated[Optional[str], Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=365)] = 60,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    q = db.query(DailyAttendance).filter(DailyAttendance.employee_id == current_employee.id)
    if start_date:
        q = q.filter(DailyAttendance.attendance_date >= start_date)
    if end_date:
        q = q.filter(DailyAttendance.attendance_date <= end_date)
    if status_filter and status_filter.lower() != "all":
        q = q.filter(DailyAttendance.attendance_status == status_filter.strip())
    rows = q.order_by(DailyAttendance.attendance_date.desc()).limit(limit).all()
    return [
        {
            "id": r.id,
            "attendance_date": r.attendance_date.isoformat(),
            "status": r.attendance_status,
            "check_in": r.first_startup.isoformat() if r.first_startup else None,
            "check_out": r.last_logout.isoformat() if r.last_logout else None,
            "working_minutes": r.effective_working_seconds // 60,
            "late_minutes": r.late_minutes,
            "overtime_minutes": r.overtime_minutes,
            "hr_adjusted": r.hr_adjusted,
        }
        for r in rows
    ]


@router.get("/my-monthly")
def get_my_monthly_attendance(
    month: Optional[str] = None,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    return get_monthly_attendance_summary(
        db, month_str=month, employee_id=current_employee.id
    )


@router.post("/correction-requests")
def submit_attendance_correction_request(
    payload: EmployeeCorrectionSubmitRequest,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    if payload.requested_status.strip() not in VALID_CORRECTION_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid requested_status. Allowed: {', '.join(VALID_CORRECTION_STATUSES)}",
        )
    if payload.attendance_date > date.today():
        raise HTTPException(status_code=400, detail="Cannot request attendance correction for a future date")

    daily = (
        db.query(DailyAttendance)
        .filter(
            DailyAttendance.employee_id == current_employee.id,
            DailyAttendance.attendance_date == payload.attendance_date,
        )
        .first()
    )
    req = AttendanceCorrectionRequestModel(
        employee_id=current_employee.id,
        daily_attendance_id=daily.id if daily else None,
        attendance_date=payload.attendance_date,
        requested_status=payload.requested_status.strip(),
        requested_check_in=payload.requested_check_in,
        requested_check_out=payload.requested_check_out,
        requested_working_minutes=payload.requested_working_minutes,
        timezone_name=payload.timezone_name.strip() or "UTC",
        reason=payload.reason.strip(),
        status="pending",
    )
    db.add(req)
    db.commit()
    db.refresh(req)
    return {
        "id": req.id,
        "employee_id": req.employee_id,
        "attendance_date": req.attendance_date.isoformat(),
        "requested_status": req.requested_status,
        "status": req.status,
        "reason": req.reason,
        "created_at": req.created_at.isoformat() if req.created_at else None,
    }


@router.get("/my-correction-requests")
def list_my_correction_requests(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(AttendanceCorrectionRequestModel)
        .filter(AttendanceCorrectionRequestModel.employee_id == current_employee.id)
        .order_by(AttendanceCorrectionRequestModel.created_at.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": r.id,
            "attendance_date": r.attendance_date.isoformat(),
            "requested_status": r.requested_status,
            "requested_working_minutes": r.requested_working_minutes,
            "status": r.status,
            "reason": r.reason,
            "review_notes": r.review_notes,
            "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@router.get("/hr/history")
def hr_attendance_history(
    employee_id: Optional[int] = None,
    department: Optional[str] = None,
    team: Optional[str] = None,
    status_filter: Annotated[Optional[str], Query(alias="status")] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 30,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    q = db.query(DailyAttendance, Employee).join(Employee, Employee.id == DailyAttendance.employee_id)
    if employee_id is not None:
        q = q.filter(DailyAttendance.employee_id == employee_id)
    if department and department.lower() != "all":
        q = q.filter(Employee.department == department.strip())
    if team and team.lower() != "all":
        q = q.filter(Employee.team == team.strip())
    if status_filter and status_filter.lower() != "all":
        q = q.filter(DailyAttendance.attendance_status == status_filter.strip())
    if start_date:
        q = q.filter(DailyAttendance.attendance_date >= start_date)
    if end_date:
        q = q.filter(DailyAttendance.attendance_date <= end_date)

    total = q.count()
    rows = (
        q.order_by(DailyAttendance.attendance_date.desc(), Employee.full_name.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [
            {
                "id": rec.id,
                "employee_id": emp.id,
                "employee_code": emp.employee_code,
                "employee_name": emp.full_name,
                "department": emp.department,
                "team": emp.team or rec.team_name or "Unassigned",
                "attendance_date": rec.attendance_date.isoformat(),
                "status": rec.attendance_status,
                "check_in": rec.first_startup.isoformat() if rec.first_startup else None,
                "check_out": rec.last_logout.isoformat() if rec.last_logout else None,
                "working_minutes": rec.effective_working_seconds // 60,
                "late_minutes": rec.late_minutes,
                "overtime_minutes": rec.overtime_minutes,
                "hr_adjusted": rec.hr_adjusted,
                "adjustment_reason": rec.adjustment_reason,
            }
            for rec, emp in rows
        ],
    }


@router.get("/hr/monthly")
def hr_monthly_attendance_summary(
    month: Optional[str] = None,
    department: Optional[str] = None,
    team: Optional[str] = None,
    employee_id: Optional[int] = None,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    return get_monthly_attendance_summary(
        db,
        month_str=month,
        department=department,
        team=team,
        employee_id=employee_id,
    )


@router.get("/hr/reports/{employee_id}")
def hr_employee_specific_attendance_report(
    employee_id: int,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    fmt: Annotated[str, Query(alias="format", pattern="^(json|csv)$")] = "json",
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    end_d = end_date or date.today()
    start_d = start_date or (end_d - timedelta(days=29))

    recs = (
        db.query(DailyAttendance)
        .filter(
            DailyAttendance.employee_id == employee_id,
            DailyAttendance.attendance_date >= start_d,
            DailyAttendance.attendance_date <= end_d,
        )
        .order_by(DailyAttendance.attendance_date.desc())
        .all()
    )
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["Employee ID", "Name", "Date", "Status", "Check In", "Check Out", "Working Minutes", "Late Minutes", "OT Minutes", "HR Adjusted"])
        for r in recs:
            w.writerow([
                sanitize_csv_cell(emp.employee_code or emp.id),
                sanitize_csv_cell(emp.full_name),
                r.attendance_date.isoformat(),
                sanitize_csv_cell(r.attendance_status),
                r.first_startup.isoformat() if r.first_startup else "",
                r.last_logout.isoformat() if r.last_logout else "",
                r.effective_working_seconds // 60,
                r.late_minutes,
                r.overtime_minutes,
                "Yes" if r.hr_adjusted else "No",
            ])
        record_hr_activity(
            db,
            actor_id=hr_actor.id,
            target_employee_id=emp.id,
            action="EXPORT_EMPLOYEE_ATTENDANCE_REPORT",
            entity_type="ATTENDANCE_REPORT",
            entity_id=emp.id,
        )
        db.commit()
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=attendance_report_{emp.id}.csv"},
        )

    present = sum(1 for r in recs if r.attendance_status in ("Present", "Late", "Half Day"))
    late = sum(1 for r in recs if r.attendance_status == "Late")
    absent = sum(1 for r in recs if r.attendance_status == "Absent")
    leave = sum(1 for r in recs if r.attendance_status == "On Leave")
    total_hours = round(sum(max(0, r.effective_working_seconds) for r in recs) / 3600.0, 2)
    return {
        "employee": {
            "id": emp.id,
            "employee_code": emp.employee_code,
            "full_name": emp.full_name,
            "department": emp.department,
            "designation": emp.designation,
            "team": emp.team,
        },
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "summary": {
            "total_records": len(recs),
            "present_days": present,
            "late_days": late,
            "absent_days": absent,
            "leave_days": leave,
            "total_hours": total_hours,
        },
        "records": [
            {
                "id": r.id,
                "attendance_date": r.attendance_date.isoformat(),
                "status": r.attendance_status,
                "check_in": r.first_startup.isoformat() if r.first_startup else None,
                "check_out": r.last_logout.isoformat() if r.last_logout else None,
                "working_minutes": r.effective_working_seconds // 60,
                "late_minutes": r.late_minutes,
                "overtime_minutes": r.overtime_minutes,
                "hr_adjusted": r.hr_adjusted,
                "adjustment_reason": r.adjustment_reason,
            }
            for r in recs
        ],
    }


@router.get("/hr/correction-requests")
def hr_list_correction_requests(
    status_filter: Annotated[Optional[str], Query(alias="status")] = "all",
    employee_id: Optional[int] = None,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    q = db.query(AttendanceCorrectionRequestModel, Employee).join(
        Employee, Employee.id == AttendanceCorrectionRequestModel.employee_id
    )
    if status_filter and status_filter.lower() != "all":
        q = q.filter(AttendanceCorrectionRequestModel.status == status_filter.strip().lower())
    if employee_id is not None:
        q = q.filter(AttendanceCorrectionRequestModel.employee_id == employee_id)
    rows = q.order_by(AttendanceCorrectionRequestModel.created_at.desc()).limit(200).all()
    return [
        {
            "id": r.id,
            "employee_id": emp.id,
            "employee_code": emp.employee_code,
            "employee_name": emp.full_name,
            "department": emp.department,
            "team": emp.team,
            "attendance_date": r.attendance_date.isoformat(),
            "requested_status": r.requested_status,
            "requested_check_in": r.requested_check_in.isoformat() if r.requested_check_in else None,
            "requested_check_out": r.requested_check_out.isoformat() if r.requested_check_out else None,
            "requested_working_minutes": r.requested_working_minutes,
            "timezone_name": r.timezone_name,
            "reason": r.reason,
            "status": r.status,
            "review_notes": r.review_notes,
            "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r, emp in rows
    ]


@router.post("/hr/correction-requests/{req_id}/review")
def hr_review_correction_request(
    req_id: int,
    payload: CorrectionReviewRequest,
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    req = review_correction_request(
        db,
        req_id=req_id,
        decision=payload.decision,
        review_notes=payload.review_notes,
        hr_actor=hr_actor,
    )
    return {
        "id": req.id,
        "status": req.status,
        "reviewed_by": req.reviewed_by,
        "review_notes": req.review_notes,
        "reviewed_at": req.reviewed_at.isoformat() if req.reviewed_at else None,
    }
