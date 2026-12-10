"""
Centralized Packet Request Log, Employee Activity History, Error Monitoring & Retention API.
Enforces strict Role-Based Access Control (Admin-only for global request/error/retention logs;
employees may only query their own activity history).
"""
from datetime import datetime, timedelta
import json
import math
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from ..auth.dependencies import get_current_employee, require_admin
from ..config import settings
from ..database import get_db
from ..models.telemetry import APIRequestLog, EmployeeActivityLog, SystemErrorLog
from ..models.user import AuditLog, Employee, EmployeeRole, EmployeeSession
from ..services.telemetry_service import telemetry_service

router = APIRouter(prefix="/logs", tags=["Centralized Logging & Monitoring"])


class ErrorStatusUpdateRequest(BaseModel):
    status: str = Field(pattern="^(open|acknowledged|resolved)$")


class RetentionPurgeRequest(BaseModel):
    request_days: Optional[int] = Field(default=None, ge=1, le=3650)
    activity_days: Optional[int] = Field(default=None, ge=1, le=3650)
    error_days: Optional[int] = Field(default=None, ge=1, le=3650)
    session_days: Optional[int] = Field(default=None, ge=1, le=3650)
    include_open_errors: bool = False
    dry_run: bool = True


def _parse_iso_dt(raw: Optional[str], end_of_day: bool = False) -> Optional[datetime]:
    if not raw or not raw.strip():
        return None
    val = raw.strip()
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00")).replace(tzinfo=None)
        if end_of_day and len(val) == 10:
            dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
        return dt
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid ISO date/datetime format: {raw}")


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * 0.95
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 2)
    return round(s[f] * (c - k) + s[c] * (k - f), 2)


@router.get("/overview")
def get_logging_overview(
    hours: int = Query(default=24, ge=1, le=720),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    now = datetime.utcnow()
    since = now - timedelta(hours=hours)

    total_requests = db.query(func.count(APIRequestLog.id)).filter(APIRequestLog.created_at >= since).scalar() or 0
    successful_requests = (
        db.query(func.count(APIRequestLog.id))
        .filter(APIRequestLog.created_at >= since, APIRequestLog.processing_status == "success")
        .scalar()
        or 0
    )
    failed_requests = (
        db.query(func.count(APIRequestLog.id))
        .filter(APIRequestLog.created_at >= since, APIRequestLog.status_code >= 400)
        .scalar()
        or 0
    )
    avg_duration = (
        db.query(func.avg(APIRequestLog.duration_ms))
        .filter(APIRequestLog.created_at >= since)
        .scalar()
    )
    recent_durations = [
        float(r[0])
        for r in db.query(APIRequestLog.duration_ms)
        .filter(APIRequestLog.created_at >= since)
        .order_by(APIRequestLog.id.desc())
        .limit(1000)
        .all()
    ]

    active_sessions = (
        db.query(func.count(EmployeeSession.id))
        .filter(EmployeeSession.is_revoked == False, EmployeeSession.expires_at > now)
        .scalar()
        or 0
    )
    open_errors = (
        db.query(func.count(SystemErrorLog.id))
        .filter(SystemErrorLog.status == "open")
        .scalar()
        or 0
    )
    errors_window = (
        db.query(func.count(SystemErrorLog.id))
        .filter(SystemErrorLog.created_at >= since)
        .scalar()
        or 0
    )
    activities_window = (
        db.query(func.count(EmployeeActivityLog.id))
        .filter(EmployeeActivityLog.created_at >= since)
        .scalar()
        or 0
    )

    client_rows = (
        db.query(APIRequestLog.client_type, func.count(APIRequestLog.id))
        .filter(APIRequestLog.created_at >= since)
        .group_by(APIRequestLog.client_type)
        .all()
    )
    module_rows = (
        db.query(APIRequestLog.module_name, func.count(APIRequestLog.id))
        .filter(APIRequestLog.created_at >= since)
        .group_by(APIRequestLog.module_name)
        .order_by(func.count(APIRequestLog.id).desc())
        .limit(10)
        .all()
    )
    recent_errors = (
        db.query(SystemErrorLog)
        .order_by(SystemErrorLog.created_at.desc(), SystemErrorLog.id.desc())
        .limit(8)
        .all()
    )

    return {
        "window_hours": hours,
        "summary": {
            "total_requests": int(total_requests),
            "successful_requests": int(successful_requests),
            "failed_requests": int(failed_requests),
            "avg_response_time_ms": round(float(avg_duration), 2) if avg_duration is not None else 0.0,
            "p95_response_time_ms": _p95(recent_durations),
            "active_sessions": int(active_sessions),
            "open_errors": int(open_errors),
            "recent_errors_count": int(errors_window),
            "activities_count": int(activities_window),
        },
        "client_breakdown": {row[0]: int(row[1]) for row in client_rows},
        "top_modules": [{"module": row[0], "requests": int(row[1])} for row in module_rows],
        "recent_errors": [
            {
                "id": e.id,
                "error_uuid": e.error_uuid,
                "request_id": e.request_id,
                "module_name": e.module_name,
                "endpoint": e.endpoint,
                "http_status": e.http_status,
                "error_category": e.error_category,
                "error_message": e.error_message,
                "status": e.status,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in recent_errors
        ],
        "retention_policy": {
            "request_logs_days": settings.LOG_RETENTION_DAYS,
            "activity_logs_days": settings.LOG_RETENTION_DAYS,
            "error_logs_days": settings.ERROR_LOG_RETENTION_DAYS,
            "session_logs_days": settings.SESSION_RETENTION_DAYS,
        },
    }


@router.get("/requests")
def list_request_logs(
    request_id: Optional[str] = None,
    user_id: Optional[int] = None,
    module: Optional[str] = None,
    http_method: Optional[str] = None,
    http_status: Optional[int] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    client_type: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    search: Optional[str] = None,
    sort_by: str = Query(default="created_at", pattern="^(created_at|duration_ms|status_code)$"),
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = db.query(APIRequestLog)

    if request_id and request_id.strip():
        query = query.filter(APIRequestLog.request_id == request_id.strip())
    if user_id is not None:
        query = query.filter(APIRequestLog.user_id == user_id)
    if module and module.lower() != "all":
        query = query.filter(APIRequestLog.module_name == module.strip().lower())
    if http_method and http_method.lower() != "all":
        query = query.filter(APIRequestLog.http_method == http_method.strip().upper())
    if http_status is not None:
        query = query.filter(APIRequestLog.status_code == http_status)
    if status_filter and status_filter.lower() != "all":
        sf = status_filter.strip().lower()
        if sf == "failed":
            query = query.filter(APIRequestLog.status_code >= 400)
        else:
            query = query.filter(APIRequestLog.processing_status == sf)
    if client_type and client_type.lower() != "all":
        query = query.filter(APIRequestLog.client_type == client_type.strip().lower())

    dt_from = _parse_iso_dt(date_from, end_of_day=False)
    dt_to = _parse_iso_dt(date_to, end_of_day=True)
    if dt_from:
        query = query.filter(APIRequestLog.created_at >= dt_from)
    if dt_to:
        query = query.filter(APIRequestLog.created_at <= dt_to)

    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                APIRequestLog.request_id.ilike(term),
                APIRequestLog.endpoint.ilike(term),
                APIRequestLog.module_name.ilike(term),
                APIRequestLog.ip_address.ilike(term),
                APIRequestLog.error_category.ilike(term),
            )
        )

    total = query.count()
    sort_col = {
        "created_at": APIRequestLog.created_at,
        "duration_ms": APIRequestLog.duration_ms,
        "status_code": APIRequestLog.status_code,
    }[sort_by]
    order_clause = sort_col.asc() if sort_order == "asc" else sort_col.desc()
    rows = query.order_by(order_clause, APIRequestLog.id.desc()).offset(offset).limit(limit).all()

    user_ids = {r.user_id for r in rows if r.user_id is not None}
    emp_map = {}
    if user_ids:
        for e in db.query(Employee).filter(Employee.id.in_(user_ids)).all():
            emp_map[e.id] = e

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [
            {
                "id": r.id,
                "request_id": r.request_id,
                "user_id": r.user_id,
                "username": emp_map[r.user_id].username if r.user_id in emp_map else None,
                "employee_code": emp_map[r.user_id].employee_code if r.user_id in emp_map else None,
                "session_uuid": r.session_uuid,
                "http_method": r.http_method,
                "endpoint": r.endpoint,
                "module_name": r.module_name,
                "status_code": r.status_code,
                "processing_status": r.processing_status,
                "error_category": r.error_category,
                "client_type": r.client_type,
                "ip_address": r.ip_address,
                "duration_ms": r.duration_ms,
                "request_timestamp": r.request_timestamp.isoformat() if r.request_timestamp else None,
                "response_timestamp": r.response_timestamp.isoformat() if r.response_timestamp else None,
            }
            for r in rows
        ],
    }


@router.get("/activity")
def list_employee_activities(
    user_id: Optional[int] = None,
    activity_type: Optional[str] = None,
    activity_category: Optional[str] = None,
    module: Optional[str] = None,
    action_status: Optional[str] = None,
    source_app: Optional[str] = None,
    request_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    search: Optional[str] = None,
    sort_order: str = Query(default="desc", pattern="^(asc|desc)$"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    is_admin = current_employee.role in (EmployeeRole.ADMIN, EmployeeRole.SUPER_ADMIN)
    if not is_admin:
        if user_id is not None and user_id != current_employee.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access forbidden: you may only view your own activity history",
            )
        effective_user_id = current_employee.id
    else:
        effective_user_id = user_id

    query = db.query(EmployeeActivityLog)
    if effective_user_id is not None:
        query = query.filter(EmployeeActivityLog.user_id == effective_user_id)
    if activity_type and activity_type.lower() != "all":
        query = query.filter(EmployeeActivityLog.activity_type == activity_type.strip().upper())
    if activity_category and activity_category.lower() != "all":
        query = query.filter(EmployeeActivityLog.activity_category == activity_category.strip().lower())
    if module and module.lower() != "all":
        query = query.filter(EmployeeActivityLog.module_name == module.strip().lower())
    if action_status and action_status.lower() != "all":
        query = query.filter(EmployeeActivityLog.action_status == action_status.strip().lower())
    if source_app and source_app.lower() != "all":
        query = query.filter(EmployeeActivityLog.source_app == source_app.strip().lower())
    if request_id and request_id.strip():
        query = query.filter(EmployeeActivityLog.request_id == request_id.strip())

    dt_from = _parse_iso_dt(date_from, end_of_day=False)
    dt_to = _parse_iso_dt(date_to, end_of_day=True)
    if dt_from:
        query = query.filter(EmployeeActivityLog.created_at >= dt_from)
    if dt_to:
        query = query.filter(EmployeeActivityLog.created_at <= dt_to)

    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                EmployeeActivityLog.activity_type.ilike(term),
                EmployeeActivityLog.module_name.ilike(term),
                EmployeeActivityLog.summary.ilike(term),
                EmployeeActivityLog.request_id.ilike(term),
                EmployeeActivityLog.session_uuid.ilike(term),
            )
        )

    total = query.count()
    order_clause = (
        EmployeeActivityLog.created_at.asc() if sort_order == "asc" else EmployeeActivityLog.created_at.desc()
    )
    rows = query.order_by(order_clause, EmployeeActivityLog.id.desc()).offset(offset).limit(limit).all()

    uid_set = {r.user_id for r in rows if r.user_id is not None}
    emp_map = {}
    if uid_set:
        for e in db.query(Employee).filter(Employee.id.in_(uid_set)).all():
            emp_map[e.id] = e

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [
            {
                "id": r.id,
                "activity_uuid": r.activity_uuid,
                "user_id": r.user_id,
                "username": emp_map[r.user_id].username if r.user_id in emp_map else None,
                "email": emp_map[r.user_id].email if r.user_id in emp_map else None,
                "employee_code": emp_map[r.user_id].employee_code if r.user_id in emp_map else None,
                "user_role": r.user_role,
                "activity_type": r.activity_type,
                "activity_category": r.activity_category,
                "module_name": r.module_name,
                "source_app": r.source_app,
                "action_status": r.action_status,
                "request_id": r.request_id,
                "session_uuid": r.session_uuid,
                "summary": r.summary,
                "metadata": json.loads(r.metadata_json) if r.metadata_json else None,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.get("/errors")
def list_system_errors(
    error_category: Optional[str] = None,
    module: Optional[str] = None,
    http_status: Optional[int] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    request_id: Optional[str] = None,
    user_id: Optional[int] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = db.query(SystemErrorLog)
    if error_category and error_category.lower() != "all":
        query = query.filter(SystemErrorLog.error_category == error_category.strip().lower())
    if module and module.lower() != "all":
        query = query.filter(SystemErrorLog.module_name == module.strip().lower())
    if http_status is not None:
        query = query.filter(SystemErrorLog.http_status == http_status)
    if status_filter and status_filter.lower() != "all":
        query = query.filter(SystemErrorLog.status == status_filter.strip().lower())
    if request_id and request_id.strip():
        query = query.filter(SystemErrorLog.request_id == request_id.strip())
    if user_id is not None:
        query = query.filter(SystemErrorLog.user_id == user_id)

    dt_from = _parse_iso_dt(date_from, end_of_day=False)
    dt_to = _parse_iso_dt(date_to, end_of_day=True)
    if dt_from:
        query = query.filter(SystemErrorLog.created_at >= dt_from)
    if dt_to:
        query = query.filter(SystemErrorLog.created_at <= dt_to)

    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                SystemErrorLog.error_category.ilike(term),
                SystemErrorLog.error_message.ilike(term),
                SystemErrorLog.endpoint.ilike(term),
                SystemErrorLog.request_id.ilike(term),
            )
        )

    total = query.count()
    rows = query.order_by(SystemErrorLog.created_at.desc(), SystemErrorLog.id.desc()).offset(offset).limit(limit).all()

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [
            {
                "id": e.id,
                "error_uuid": e.error_uuid,
                "request_id": e.request_id,
                "user_id": e.user_id,
                "module_name": e.module_name,
                "endpoint": e.endpoint,
                "http_method": e.http_method,
                "http_status": e.http_status,
                "error_category": e.error_category,
                "error_message": e.error_message,
                "detail_summary": e.detail_summary,
                "client_type": e.client_type,
                "status": e.status,
                "resolved_by": e.resolved_by,
                "resolved_at": e.resolved_at.isoformat() if e.resolved_at else None,
                "created_at": e.created_at.isoformat() if e.created_at else None,
            }
            for e in rows
        ],
    }


@router.patch("/errors/{error_id}/status")
def update_error_status(
    error_id: int,
    payload: ErrorStatusUpdateRequest,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    err = db.query(SystemErrorLog).filter(SystemErrorLog.id == error_id).first()
    if not err:
        raise HTTPException(status_code=404, detail="System error record not found")

    err.status = payload.status
    if payload.status == "resolved":
        err.resolved_by = current_employee.id
        err.resolved_at = datetime.utcnow()
    elif payload.status == "open":
        err.resolved_by = None
        err.resolved_at = None

    db.add(
        AuditLog(
            employee_id=current_employee.id,
            action="UPDATE_ERROR_STATUS",
            resource=f"ERROR_{err.error_uuid}",
            details=json.dumps({"status": payload.status, "error_id": error_id}),
        )
    )
    db.commit()
    db.refresh(err)
    return {
        "id": err.id,
        "error_uuid": err.error_uuid,
        "status": err.status,
        "resolved_by": err.resolved_by,
        "resolved_at": err.resolved_at.isoformat() if err.resolved_at else None,
    }


@router.get("/retention")
def get_retention_status(
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return {
        "policy": {
            "request_logs_days": settings.LOG_RETENTION_DAYS,
            "activity_logs_days": settings.LOG_RETENTION_DAYS,
            "error_logs_days": settings.ERROR_LOG_RETENTION_DAYS,
            "session_logs_days": settings.SESSION_RETENTION_DAYS,
            "queue_enabled": settings.LOG_QUEUE_ENABLED,
            "json_log_enabled": settings.LOG_JSON_ENABLED,
            "max_concurrent_sessions_per_user": settings.SESSION_MAX_CONCURRENT_PER_USER,
        },
        "counts": {
            "api_request_logs": int(db.query(func.count(APIRequestLog.id)).scalar() or 0),
            "employee_activity_logs": int(db.query(func.count(EmployeeActivityLog.id)).scalar() or 0),
            "system_error_logs": int(db.query(func.count(SystemErrorLog.id)).scalar() or 0),
            "employee_sessions": int(db.query(func.count(EmployeeSession.id)).scalar() or 0),
        },
    }


@router.post("/maintenance/purge")
def purge_old_logs(
    payload: RetentionPurgeRequest,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    result = telemetry_service.purge_expired_logs(
        db,
        request_days=payload.request_days,
        activity_days=payload.activity_days,
        error_days=payload.error_days,
        session_days=payload.session_days,
        include_open_errors=payload.include_open_errors,
        dry_run=payload.dry_run,
    )
    if not payload.dry_run:
        db.add(
            AuditLog(
                employee_id=current_employee.id,
                action="PURGE_EXPIRED_LOGS",
                resource="SYSTEM_LOGS",
                details=json.dumps(result["deleted"]),
            )
        )
        db.commit()
    return result
