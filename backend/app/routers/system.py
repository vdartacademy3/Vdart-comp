import csv
import io
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session
from ..database import get_db, get_db_pool_stats
from ..models.user import Employee, EmployeeSession, LoginActivityLog, AuditLog
from ..models.api_management import (
    APIIdempotencyRecord,
    APIRateLimitBucket,
    APIRateLimitEvent,
    APIRateLimitRuleModel,
    APIRequestLog,
)
from ..models.conversation import Conversation, Message, UserMemory
from ..models.sentiment import SentimentPrediction, QuestionInteraction
from ..models.reminder import Reminder
from ..auth.dependencies import get_current_employee, require_admin
from ..config import settings
from ..services.api_metrics_service import api_metrics_service

router = APIRouter(prefix="/system", tags=["System & Diagnostics"])

_BUNDLED_ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent.parent.parent))
QUESTIONS_FILE = (
    _BUNDLED_ROOT / "data" / "questions_db.json"
    if (_BUNDLED_ROOT / "data" / "questions_db.json").exists()
    else Path(__file__).resolve().parent.parent.parent.parent / "data" / "questions_db.json"
)


@router.get("/health")
def system_health(db: Session = Depends(get_db)):
    db_status = "connected"
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=503, detail="Database healthcheck failed")
    return {
        "status": "healthy",
        "environment": settings.ENVIRONMENT,
        "platform": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "database": db_status,
        "db_dialect": "sqlite" if settings.DATABASE_URL.startswith("sqlite") else "postgresql",
        "ai_provider": settings.AI_PROVIDER,
        "groq_model": settings.GROQ_MODEL,
        "whisper_model": settings.GROQ_WHISPER_MODEL,
        "multilingual_sentiment_engine": "online",
        "supported_languages": ["ta", "en", "tanglish"],
    }


@router.get("/audit-logs")
def get_audit_logs(
    limit: int = 100,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    logs = db.query(AuditLog).order_by(AuditLog.timestamp.desc()).limit(limit).all()
    return [
        {
            "id": l.id,
            "employee_id": l.employee_id,
            "action": l.action,
            "resource": l.resource,
            "ip_address": l.ip_address,
            "details": l.details,
            "timestamp": l.timestamp,
        }
        for l in logs
    ]


@router.get("/privacy-export")
def export_personal_data(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    """Exports only the authenticated employee's own isolated data."""
    convs = db.query(Conversation).filter(Conversation.employee_id == current_employee.id).all()
    memories = db.query(UserMemory).filter(UserMemory.employee_id == current_employee.id).all()
    sentiments = (
        db.query(SentimentPrediction)
        .filter(SentimentPrediction.employee_id == current_employee.id, SentimentPrediction.is_deleted == False)
        .all()
    )
    reminders = db.query(Reminder).filter(Reminder.employee_id == current_employee.id).all()
    questions = db.query(QuestionInteraction).filter(QuestionInteraction.employee_id == current_employee.id).all()

    return {
        "exported_at": datetime.utcnow().isoformat(),
        "employee": {
            "id": current_employee.id,
            "email": current_employee.email,
            "username": current_employee.username,
            "full_name": current_employee.full_name,
            "department": current_employee.department,
        },
        "conversations": [
            {
                "id": c.id,
                "title": c.title,
                "messages": [{"sender": m.sender, "text": m.text, "created_at": m.created_at.isoformat()} for m in c.messages],
            }
            for c in convs
        ],
        "memories": [{"key": m.memory_key, "value": m.memory_value, "category": m.category} for m in memories],
        "sentiment_records": [
            {
                "emotion": s.primary_emotion,
                "confidence": s.confidence,
                "context_category": s.context_category,
                "created_at": s.created_at.isoformat(),
            }
            for s in sentiments
        ],
        "reminders": [{"title": r.title, "status": r.status, "due_time": r.due_time.isoformat()} for r in reminders],
        "question_interactions": [
            {"question": q.question_text, "status": q.status, "created_at": q.created_at.isoformat()}
            for q in questions
        ],
    }


@router.post("/backup")
def create_database_backup(
    current_employee: Employee = Depends(require_admin),
):
    """Creates an atomic SQLite backup in development or reports managed PostgreSQL PITR status in production."""
    stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    if not settings.DATABASE_URL.startswith("sqlite"):
        return {
            "mode": "postgresql_managed",
            "status": "Backups are handled via managed PostgreSQL snapshots / pg_dump automation (see BACKUP_AND_RECOVERY.md).",
            "requested_at": stamp,
        }
    db_path = settings.DATA_DIR / "vcamp_enterprise.db"
    if not db_path.exists():
        raise HTTPException(status_code=404, detail="SQLite database file not found")
    dest = settings.BACKUP_DIR / f"vcamp_backup_{stamp}.db"
    src_conn = sqlite3.connect(str(db_path))
    dst_conn = sqlite3.connect(str(dest))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    return {"mode": "sqlite", "backup_file": dest.name, "created_at": stamp, "size_bytes": dest.stat().st_size}


@router.get("/questions")
def get_question_bank(
    category: str = None,
    limit: int = 50,
    current_employee: Employee = Depends(get_current_employee),
):
    if not QUESTIONS_FILE.exists():
        return {"questions": []}
    try:
        with open(QUESTIONS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            questions = data if isinstance(data, list) else data.get("questions", [])
            if category:
                questions = [q for q in questions if q.get("category") == category]
            return {"total": len(questions), "questions": questions[:limit]}
    except Exception:
        return {"questions": []}


# ==============================================================================
# PHASE 5: STRUCTURED LOGIN/LOGOUT SESSION ACTIVITY LOGS (ADMIN ONLY)
# ==============================================================================

CAPTURE_BOUNDARY_NOTICE = {
    "telemetry_scope": "application_session_activity",
    "packet_capture_enabled": False,
    "captured_fields": [
        "Authenticated user ID, employee code, email & RBAC role",
        "Session UUID (JWT jti), auth method & login/logout/failure timestamps",
        "Session duration in seconds, client IP (proxy-aware X-Forwarded-For), User-Agent & device label",
    ],
    "excluded_from_capture": [
        "Raw network packets (L2/L3/L4 PCAP, TCP/UDP payloads, TLS inspection)",
        "Keystrokes, screenshots, microphone/camera streams, or browser history",
    ],
    "distinction_note": (
        "This log captures structured application-layer authentication & session lifecycle events in the database. "
        "It is NOT a network packet capture (PCAP/DPI) tool and never intercepts raw network traffic."
    ),
}


@router.get("/session-activities")
def get_session_activities(
    event_type: Optional[str] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    role: Optional[str] = None,
    employee_id: Optional[int] = None,
    search: Optional[str] = None,
    ip_address: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = db.query(LoginActivityLog)
    if event_type and event_type.lower() != "all":
        query = query.filter(LoginActivityLog.event_type == event_type.strip().upper())
    if status_filter and status_filter.lower() != "all":
        query = query.filter(LoginActivityLog.status == status_filter.strip().lower())
    if role and role.lower() != "all":
        query = query.filter(LoginActivityLog.role == role.strip().upper())
    if employee_id is not None:
        query = query.filter(LoginActivityLog.employee_id == employee_id)
    if ip_address and ip_address.strip():
        query = query.filter(LoginActivityLog.ip_address.ilike(f"%{ip_address.strip()}%"))
    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                LoginActivityLog.email.ilike(term),
                LoginActivityLog.username.ilike(term),
                LoginActivityLog.employee_code.ilike(term),
                LoginActivityLog.session_uuid.ilike(term),
                LoginActivityLog.ip_address.ilike(term),
                LoginActivityLog.device_info.ilike(term),
            )
        )

    total = query.count()
    rows = (
        query.order_by(LoginActivityLog.created_at.desc(), LoginActivityLog.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    now = datetime.utcnow()
    since_24h = now - timedelta(hours=24)
    active_sessions = (
        db.query(func.count(EmployeeSession.id))
        .filter(EmployeeSession.is_revoked == False, EmployeeSession.expires_at > now)
        .scalar()
        or 0
    )
    logins_24h = (
        db.query(func.count(LoginActivityLog.id))
        .filter(LoginActivityLog.event_type == "LOGIN_SUCCESS", LoginActivityLog.created_at >= since_24h)
        .scalar()
        or 0
    )
    failed_24h = (
        db.query(func.count(LoginActivityLog.id))
        .filter(LoginActivityLog.event_type == "LOGIN_FAILED", LoginActivityLog.created_at >= since_24h)
        .scalar()
        or 0
    )
    avg_dur = (
        db.query(func.avg(LoginActivityLog.duration_seconds))
        .filter(LoginActivityLog.duration_seconds.isnot(None))
        .scalar()
    )

    return {
        "capture_boundary": CAPTURE_BOUNDARY_NOTICE,
        "summary": {
            "total_matching_events": total,
            "active_sessions": int(active_sessions),
            "logins_last_24h": int(logins_24h),
            "failed_logins_last_24h": int(failed_24h),
            "avg_session_duration_seconds": round(float(avg_dur), 1) if avg_dur is not None else 0.0,
        },
        "items": [
            {
                "id": r.id,
                "session_uuid": r.session_uuid,
                "employee_id": r.employee_id,
                "employee_code": r.employee_code,
                "email": r.email,
                "username": r.username,
                "role": r.role,
                "event_type": r.event_type,
                "status": r.status,
                "failure_reason": r.failure_reason,
                "ip_address": r.ip_address,
                "user_agent": r.user_agent,
                "device_info": r.device_info,
                "auth_method": r.auth_method,
                "login_timestamp": r.login_timestamp.isoformat() if r.login_timestamp else None,
                "logout_timestamp": r.logout_timestamp.isoformat() if r.logout_timestamp else None,
                "duration_seconds": r.duration_seconds,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.get("/session-activities/export")
def export_session_activities_csv(
    event_type: Optional[str] = None,
    limit: int = Query(default=1000, ge=1, le=10000),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = db.query(LoginActivityLog)
    if event_type and event_type.lower() != "all":
        query = query.filter(LoginActivityLog.event_type == event_type.strip().upper())
    rows = query.order_by(LoginActivityLog.created_at.desc()).limit(limit).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "id",
            "event_type",
            "status",
            "session_uuid",
            "employee_id",
            "employee_code",
            "email",
            "role",
            "ip_address",
            "device_info",
            "login_timestamp",
            "logout_timestamp",
            "duration_seconds",
            "failure_reason",
            "created_at",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r.id,
                r.event_type,
                r.status,
                r.session_uuid or "",
                r.employee_id or "",
                r.employee_code or "",
                r.email or "",
                r.role or "",
                r.ip_address or "",
                r.device_info or "",
                r.login_timestamp.isoformat() if r.login_timestamp else "",
                r.logout_timestamp.isoformat() if r.logout_timestamp else "",
                r.duration_seconds if r.duration_seconds is not None else "",
                r.failure_reason or "",
                r.created_at.isoformat() if r.created_at else "",
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=vcamp_session_activity_logs.csv"},
    )


# ==============================================================================
# PHASE 4 & 6: RPM MONITORING, RATE LIMITING, PERFORMANCE & CLUSTER STATUS
# ==============================================================================


class RateLimitUpdateRequest(BaseModel):
    tier: str = Field(min_length=1, max_length=160)
    max_requests: int = Field(ge=1, le=100000)
    window_seconds: Optional[int] = Field(default=None, ge=1, le=3600)
    scope_type: str = Field(default="tier", pattern="^(tier|global|role|endpoint|ip|user)$")
    scope_key: Optional[str] = Field(default=None, max_length=160)
    rps_limit: Optional[int] = Field(default=None, ge=0, le=50000)
    is_enabled: Optional[bool] = None
    description: Optional[str] = Field(default=None, max_length=300)


class ApiConfigUpdateRequest(BaseModel):
    request_timeout_seconds: Optional[float] = Field(default=None, ge=0.5, le=120.0)
    max_request_body_bytes: Optional[int] = Field(default=None, ge=1024, le=52428800)
    shared_db_rate_limiting: Optional[bool] = None


@router.get("/performance")
def get_api_performance_metrics(
    current_employee: Employee = Depends(require_admin),
):
    return api_metrics_service.get_performance_snapshot(db_pool_stats=get_db_pool_stats())


@router.get("/rate-limits")
def get_rate_limit_rules(
    current_employee: Employee = Depends(require_admin),
):
    return {
        "rules": api_metrics_service.get_rules(),
        "scoped_rules": api_metrics_service.get_all_rules(),
        "storage_backend": api_metrics_service.get_storage_mode(),
    }


@router.put("/rate-limits")
def update_rate_limit_rule(
    payload: RateLimitUpdateRequest,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    s_type = payload.scope_type.strip().lower()
    s_key = (payload.scope_key or payload.tier).strip()
    if s_type != "tier" and ":" in s_key and payload.scope_key is None:
        s_key = s_key.split(":", 1)[1]

    try:
        updated = api_metrics_service.update_rule(
            tier=payload.tier,
            max_requests=payload.max_requests,
            window_seconds=payload.window_seconds,
            scope_type=s_type,
            scope_key=s_key,
            rps_limit=payload.rps_limit,
            is_enabled=payload.is_enabled,
            description=payload.description,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    row = (
        db.query(APIRateLimitRuleModel)
        .filter(
            APIRateLimitRuleModel.scope_type == updated["scope_type"],
            APIRateLimitRuleModel.scope_key == updated["scope_key"],
        )
        .first()
    )
    if row is None:
        row = APIRateLimitRuleModel(
            scope_type=updated["scope_type"],
            scope_key=updated["scope_key"],
            max_requests=updated["max_requests"],
            window_seconds=updated["window_seconds"],
            rps_limit=updated["rps_limit"],
            description=updated["description"],
            is_enabled=updated["is_enabled"],
            updated_by=current_employee.id,
        )
        db.add(row)
    else:
        row.max_requests = updated["max_requests"]
        row.window_seconds = updated["window_seconds"]
        row.rps_limit = updated["rps_limit"]
        row.description = updated["description"]
        row.is_enabled = updated["is_enabled"]
        row.updated_by = current_employee.id

    db.add(
        AuditLog(
            employee_id=current_employee.id,
            action="UPDATE_RATE_LIMIT",
            resource=f"{updated['scope_type'].upper()}_{updated['scope_key']}",
            details=json.dumps(updated),
        )
    )
    db.commit()
    return updated


@router.delete("/rate-limits/rules/{scope_type}/{scope_key:path}")
def delete_custom_rate_limit_rule(
    scope_type: str,
    scope_key: str,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    s_type = scope_type.strip().lower()
    if s_type not in ("endpoint", "ip", "user"):
        raise HTTPException(status_code=400, detail="Only custom endpoint, ip, or user override rules can be deleted")
    deleted = (
        db.query(APIRateLimitRuleModel)
        .filter(APIRateLimitRuleModel.scope_type == s_type, APIRateLimitRuleModel.scope_key == scope_key)
        .delete(synchronize_session=False)
    )
    with api_metrics_service._lock:
        removed_mem = api_metrics_service._scoped_rules.pop((s_type, scope_key), None)
    if not deleted and removed_mem is None:
        raise HTTPException(status_code=404, detail="Custom rate-limit rule not found")
    db.add(
        AuditLog(
            employee_id=current_employee.id,
            action="DELETE_RATE_LIMIT",
            resource=f"{s_type.upper()}_{scope_key}",
        )
    )
    db.commit()
    return {"message": f"Deleted rule {s_type}:{scope_key}"}


@router.get("/api-config")
def get_api_gateway_config(
    current_employee: Employee = Depends(require_admin),
):
    return {
        "request_timeout_seconds": api_metrics_service.request_timeout_seconds,
        "max_request_body_bytes": api_metrics_service.max_request_body_bytes,
        "max_upload_size_bytes": settings.MAX_UPLOAD_SIZE_BYTES,
        "rate_limit_backend": api_metrics_service.get_storage_mode(),
        "idempotency_ttl_hours": settings.IDEMPOTENCY_TTL_HOURS,
        "api_log_retention_days": settings.API_LOG_RETENTION_DAYS,
    }


@router.put("/api-config")
def update_api_gateway_config(
    payload: ApiConfigUpdateRequest,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if payload.request_timeout_seconds is not None:
        api_metrics_service.request_timeout_seconds = float(payload.request_timeout_seconds)
    if payload.max_request_body_bytes is not None:
        api_metrics_service.max_request_body_bytes = int(payload.max_request_body_bytes)
    if payload.shared_db_rate_limiting is not None:
        api_metrics_service.set_shared_db_mode(payload.shared_db_rate_limiting)

    cfg = {
        "request_timeout_seconds": api_metrics_service.request_timeout_seconds,
        "max_request_body_bytes": api_metrics_service.max_request_body_bytes,
        "rate_limit_backend": api_metrics_service.get_storage_mode(),
    }
    db.add(
        AuditLog(
            employee_id=current_employee.id,
            action="UPDATE_API_CONFIG",
            resource="API_GATEWAY_CONFIG",
            details=json.dumps(cfg),
        )
    )
    db.commit()
    return cfg


@router.get("/rate-limit-events")
def list_rate_limit_events(
    scope_type: Optional[str] = None,
    tier: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    api_metrics_service.flush_logs_to_db(force=True)
    q = db.query(APIRateLimitEvent)
    if scope_type and scope_type.lower() != "all":
        q = q.filter(APIRateLimitEvent.scope_type == scope_type.strip().lower())
    if tier and tier.lower() != "all":
        q = q.filter(APIRateLimitEvent.tier == tier.strip().lower())
    total = q.count()
    rows = (
        q.order_by(APIRateLimitEvent.created_at.desc(), APIRateLimitEvent.id.desc())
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
                "id": r.id,
                "request_id": r.request_id,
                "scope_type": r.scope_type,
                "scope_key": r.scope_key,
                "tier": r.tier,
                "method": r.method,
                "endpoint": r.endpoint,
                "client_ip": r.client_ip,
                "employee_id": r.employee_id,
                "role": r.role,
                "limit_value": r.limit_value,
                "window_seconds": r.window_seconds,
                "retry_after_seconds": r.retry_after_seconds,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.get("/request-logs")
def list_api_request_logs(
    status_code: Optional[int] = None,
    method: Optional[str] = None,
    endpoint: Optional[str] = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=30, ge=1, le=200),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    api_metrics_service.flush_logs_to_db(force=True)
    q = db.query(APIRequestLog)
    if status_code is not None:
        q = q.filter(APIRequestLog.status_code == status_code)
    if method and method.lower() != "all":
        q = q.filter(APIRequestLog.method == method.strip().upper())
    if endpoint and endpoint.strip():
        q = q.filter(APIRequestLog.endpoint.ilike(f"%{endpoint.strip()}%"))
    total = q.count()
    rows = (
        q.order_by(APIRequestLog.created_at.desc(), APIRequestLog.id.desc())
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
                "id": r.id,
                "request_id": r.request_id,
                "method": r.method,
                "endpoint": r.endpoint,
                "status_code": r.status_code,
                "duration_ms": r.duration_ms,
                "client_ip": r.client_ip,
                "employee_id": r.employee_id,
                "role": r.role,
                "tier": r.tier,
                "rate_limited": r.rate_limited,
                "error_code": r.error_code,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ],
    }


@router.post("/retention/apply")
def apply_api_telemetry_retention(
    retention_days: int = Query(default=30, ge=1, le=365),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Prune expired idempotency records, old API logs, 429 events, and stale rate-limit buckets."""
    now = datetime.utcnow()
    cutoff = now - timedelta(days=retention_days)
    purged_idem = (
        db.query(APIIdempotencyRecord)
        .filter(APIIdempotencyRecord.expires_at < now)
        .delete(synchronize_session=False)
    )
    purged_logs = (
        db.query(APIRequestLog)
        .filter(APIRequestLog.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    purged_events = (
        db.query(APIRateLimitEvent)
        .filter(APIRateLimitEvent.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    stale_epoch = now.timestamp() - 7200
    purged_buckets = (
        db.query(APIRateLimitBucket)
        .filter(APIRateLimitBucket.updated_at < stale_epoch)
        .delete(synchronize_session=False)
    )
    db.add(
        AuditLog(
            employee_id=current_employee.id,
            action="API_RETENTION_APPLIED",
            resource="API_TELEMETRY",
            details=json.dumps({
                "retention_days": retention_days,
                "purged_idempotency": int(purged_idem),
                "purged_logs": int(purged_logs),
                "purged_events": int(purged_events),
                "purged_buckets": int(purged_buckets),
            }),
        )
    )
    db.commit()
    return {
        "retention_days": retention_days,
        "purged_idempotency": int(purged_idem),
        "purged_logs": int(purged_logs),
        "purged_events": int(purged_events),
        "purged_buckets": int(purged_buckets),
    }


@router.get("/cluster-status")
def get_cluster_capacity_status(
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    total_employees = db.query(func.count(Employee.id)).scalar() or 0
    active_sessions = (
        db.query(func.count(EmployeeSession.id))
        .filter(EmployeeSession.is_revoked == False, EmployeeSession.expires_at > datetime.utcnow())
        .scalar()
        or 0
    )
    pool_stats = get_db_pool_stats()
    is_pg = not settings.DATABASE_URL.startswith("sqlite")
    configured_workers = int(os.getenv("WEB_CONCURRENCY", os.getenv("UVICORN_WORKERS", "2")))
    return {
        "target_employee_capacity": 600,
        "registered_employees": int(total_employees),
        "active_sessions": int(active_sessions),
        "configured_workers": configured_workers,
        "load_balancer_strategy": "nginx_least_conn",
        "gzip_compression": True,
        "database_pool": pool_stats,
        "production_pg_ready": is_pg,
        "worker_pid": os.getpid(),
        "redis_shared_rate_limit": bool(os.getenv("REDIS_URL", "").strip()),
        "recommendations": (
            []
            if is_pg
            else [
                "SQLite WAL is active for local/single-node testing; use PostgreSQL + Nginx least_conn upstream for multi-replica 600-employee production deployment."
            ]
        ),
    }
