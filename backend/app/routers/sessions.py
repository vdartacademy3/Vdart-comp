"""
Centralized Session Management & Revocation Endpoints.
Allows employees to manage their own active sessions and Administrators to inspect/revoke workspace sessions.
Never exposes raw JWTs or hashed token digests.
"""
from datetime import datetime
import json
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from ..auth.dependencies import get_current_employee
from ..database import get_db
from ..models.user import AuditLog, Employee, EmployeeRole, EmployeeSession, LoginActivityLog
from ..services.telemetry_service import telemetry_service

router = APIRouter(prefix="/sessions", tags=["Session Management"])


class RevokeSessionRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=64)


class RevokeAllSessionsRequest(BaseModel):
    employee_id: Optional[int] = None
    exclude_session_uuid: Optional[str] = Field(default=None, max_length=64)
    reason: Optional[str] = Field(default=None, max_length=64)


def _is_admin(emp: Employee) -> bool:
    return emp.role in (EmployeeRole.ADMIN, EmployeeRole.SUPER_ADMIN)


def _compute_session_status(sess: EmployeeSession, now: datetime) -> str:
    if sess.is_revoked:
        return "revoked"
    if sess.expires_at and sess.expires_at <= now:
        return "expired"
    return "active"


def _serialize_session(sess: EmployeeSession, now: datetime) -> dict:
    emp = sess.employee
    return {
        "id": sess.id,
        "session_uuid": sess.session_uuid,
        "employee_id": sess.employee_id,
        "employee_code": emp.employee_code if emp else None,
        "username": emp.username if emp else None,
        "email": emp.email if emp else None,
        "full_name": emp.full_name if emp else None,
        "role": emp.role.value if emp and emp.role else None,
        "device_info": sess.device_info,
        "ip_address": sess.ip_address,
        "user_agent": sess.user_agent,
        "status": _compute_session_status(sess, now),
        "is_revoked": bool(sess.is_revoked),
        "created_at": sess.created_at.isoformat() if sess.created_at else None,
        "last_seen_at": sess.last_seen_at.isoformat() if sess.last_seen_at else None,
        "expires_at": sess.expires_at.isoformat() if sess.expires_at else None,
        "logout_at": sess.logout_at.isoformat() if sess.logout_at else None,
        "logout_reason": sess.logout_reason,
    }


@router.get("")
def list_sessions(
    employee_id: Optional[int] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    search: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    is_admin = _is_admin(current_employee)
    if not is_admin:
        if employee_id is not None and employee_id != current_employee.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access forbidden: you may only view your own sessions",
            )
        target_emp_id = current_employee.id
    else:
        target_emp_id = employee_id

    now = datetime.utcnow()
    query = db.query(EmployeeSession).options(joinedload(EmployeeSession.employee))
    if target_emp_id is not None:
        query = query.filter(EmployeeSession.employee_id == target_emp_id)

    sf = (status_filter or "").strip().lower()
    if sf == "active":
        query = query.filter(EmployeeSession.is_revoked == False, EmployeeSession.expires_at > now)
    elif sf == "revoked":
        query = query.filter(EmployeeSession.is_revoked == True)
    elif sf == "expired":
        query = query.filter(EmployeeSession.is_revoked == False, EmployeeSession.expires_at <= now)

    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.join(Employee, Employee.id == EmployeeSession.employee_id).filter(
            or_(
                EmployeeSession.session_uuid.ilike(term),
                EmployeeSession.ip_address.ilike(term),
                EmployeeSession.device_info.ilike(term),
                Employee.email.ilike(term),
                Employee.username.ilike(term),
                Employee.employee_code.ilike(term),
            )
        )

    total = query.count()
    rows = (
        query.order_by(EmployeeSession.created_at.desc(), EmployeeSession.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )

    # Summary counts respecting caller scope
    summary_base = db.query(EmployeeSession)
    if target_emp_id is not None:
        summary_base = summary_base.filter(EmployeeSession.employee_id == target_emp_id)
    active_count = summary_base.filter(EmployeeSession.is_revoked == False, EmployeeSession.expires_at > now).count()
    revoked_count = summary_base.filter(EmployeeSession.is_revoked == True).count()
    expired_count = summary_base.filter(EmployeeSession.is_revoked == False, EmployeeSession.expires_at <= now).count()

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "summary": {
            "active": active_count,
            "revoked": revoked_count,
            "expired": expired_count,
        },
        "items": [_serialize_session(s, now) for s in rows],
    }


@router.get("/{session_uuid}")
def get_session_detail(
    session_uuid: str,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    sess = (
        db.query(EmployeeSession)
        .options(joinedload(EmployeeSession.employee))
        .filter(EmployeeSession.session_uuid == session_uuid)
        .first()
    )
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")
    if sess.employee_id != current_employee.id and not _is_admin(current_employee):
        raise HTTPException(status_code=403, detail="Access forbidden: you may only inspect your own session")
    return _serialize_session(sess, datetime.utcnow())


@router.post("/{session_uuid}/revoke")
def revoke_session(
    session_uuid: str,
    payload: Optional[RevokeSessionRequest] = None,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    sess = (
        db.query(EmployeeSession)
        .options(joinedload(EmployeeSession.employee))
        .filter(EmployeeSession.session_uuid == session_uuid)
        .first()
    )
    if not sess:
        raise HTTPException(status_code=404, detail="Session not found")

    is_admin = _is_admin(current_employee)
    if sess.employee_id != current_employee.id and not is_admin:
        raise HTTPException(status_code=403, detail="Access forbidden: cannot revoke another employee's session")

    now = datetime.utcnow()
    reason = (
        (payload.reason if payload and payload.reason else None)
        or ("admin_revoked" if (is_admin and sess.employee_id != current_employee.id) else "user_revoked")
    )

    already_revoked = bool(sess.is_revoked)
    if not already_revoked:
        sess.is_revoked = True
        sess.logout_at = now
        sess.logout_reason = reason[:64]
        dur = max(0, int((now - sess.created_at).total_seconds())) if sess.created_at else None
        target_emp = sess.employee
        db.add(
            LoginActivityLog(
                session_uuid=sess.session_uuid,
                employee_id=sess.employee_id,
                employee_code=target_emp.employee_code if target_emp else None,
                email=target_emp.email if target_emp else None,
                username=target_emp.username if target_emp else None,
                role=target_emp.role.value if target_emp and target_emp.role else None,
                event_type="SESSION_REVOKED",
                status="success",
                ip_address=sess.ip_address or "127.0.0.1",
                device_info=sess.device_info,
                auth_method="password_jwt",
                login_timestamp=sess.created_at,
                logout_timestamp=now,
                duration_seconds=dur,
                metadata_json=json.dumps({"revoked_by": current_employee.id, "reason": reason}),
            )
        )
        db.add(
            AuditLog(
                employee_id=current_employee.id,
                action="REVOKE_SESSION",
                resource=f"SESSION_{sess.session_uuid}",
                details=json.dumps({"target_employee_id": sess.employee_id, "reason": reason}),
            )
        )
        db.commit()
        telemetry_service.record_activity(
            activity_type="SESSION_REVOKED",
            activity_category="security",
            module_name="sessions",
            action_status="success",
            user_id=current_employee.id,
            user_role=current_employee.role.value,
            session_uuid=sess.session_uuid,
            summary=f"Revoked session {sess.session_uuid[:12]} ({reason})",
            metadata={"target_employee_id": sess.employee_id, "reason": reason},
            critical=True,
        )
        telemetry_service.flush(timeout=1.0)

    return {
        "revoked": True,
        "already_revoked": already_revoked,
        "session": _serialize_session(sess, now),
    }


@router.post("/revoke-all")
def revoke_all_sessions(
    payload: Optional[RevokeAllSessionsRequest] = None,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    req = payload or RevokeAllSessionsRequest()
    is_admin = _is_admin(current_employee)
    target_emp_id = req.employee_id if req.employee_id is not None else current_employee.id

    if target_emp_id != current_employee.id and not is_admin:
        raise HTTPException(status_code=403, detail="Access forbidden: cannot revoke another employee's sessions")

    now = datetime.utcnow()
    query = db.query(EmployeeSession).filter(
        EmployeeSession.employee_id == target_emp_id,
        EmployeeSession.is_revoked == False,
    )
    if req.exclude_session_uuid:
        query = query.filter(EmployeeSession.session_uuid != req.exclude_session_uuid)

    rows = query.all()
    reason = req.reason or ("admin_revoke_all" if target_emp_id != current_employee.id else "user_revoke_all")
    for sess in rows:
        sess.is_revoked = True
        sess.logout_at = now
        sess.logout_reason = reason[:64]

    if rows:
        db.add(
            AuditLog(
                employee_id=current_employee.id,
                action="REVOKE_ALL_SESSIONS",
                resource=f"EMPLOYEE_{target_emp_id}",
                details=json.dumps({"revoked_count": len(rows), "reason": reason}),
            )
        )
        db.commit()
        telemetry_service.record_activity(
            activity_type="SESSION_REVOKED",
            activity_category="security",
            module_name="sessions",
            action_status="success",
            user_id=current_employee.id,
            user_role=current_employee.role.value,
            summary=f"Revoked {len(rows)} active sessions for user {target_emp_id}",
            metadata={"target_employee_id": target_emp_id, "revoked_count": len(rows)},
            critical=True,
        )
        telemetry_service.flush(timeout=1.0)

    return {"revoked_count": len(rows), "target_employee_id": target_emp_id, "reason": reason}
