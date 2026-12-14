import json
import uuid
from datetime import datetime, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import or_
from sqlalchemy.orm import Session
from ..database import get_db
from ..models.user import Employee, EmployeeRole, EmployeeSession, LoginActivityLog, AuditLog
from ..schemas.auth import RegisterRequest, LoginRequest, PasswordResetRequest, TokenResponse
from ..schemas.employee import EmployeeResponse
from ..auth.security import (
    hash_password,
    verify_password,
    create_access_token,
    decode_access_token,
    hash_token_digest,
)
from ..auth.dependencies import get_current_employee, oauth2_scheme
from ..services.api_metrics_service import api_metrics_service
from ..services.companion_service import companion_service
from ..logging_config import logger

router = APIRouter(prefix="/auth", tags=["Authentication"])


def resolve_dashboard_target(role: EmployeeRole) -> str:
    if role in (EmployeeRole.ADMIN, EmployeeRole.SUPER_ADMIN):
        return "admin"
    if role == EmployeeRole.HR:
        return "hr"
    return "employee"


def _extract_client_context(http_request: Optional[Request]) -> tuple[str, str, str]:
    if http_request is None:
        return "127.0.0.1", "DirectServiceCall/1.0", "VCamp Client"
    xff = http_request.headers.get("x-forwarded-for", "").strip()
    if xff:
        ip_address = xff.split(",")[0].strip()[:64]
    else:
        real_ip = http_request.headers.get("x-real-ip", "").strip()
        if real_ip:
            ip_address = real_ip[:64]
        elif http_request.client and http_request.client.host:
            ip_address = http_request.client.host[:64]
        else:
            ip_address = "127.0.0.1"
    user_agent = (http_request.headers.get("user-agent") or "Unknown")[:500]
    device_hint = http_request.headers.get("x-vcamp-device") or (
        "Windows Desktop Companion" if "Electron" in user_agent else "Web Browser"
    )
    return ip_address, user_agent, device_hint[:255]


def _record_login_activity(
    db: Session,
    *,
    event_type: str,
    status_val: str,
    employee: Optional[Employee] = None,
    session_uuid: Optional[str] = None,
    ip_address: str = "127.0.0.1",
    user_agent: Optional[str] = None,
    device_info: Optional[str] = None,
    failure_reason: Optional[str] = None,
    login_timestamp: Optional[datetime] = None,
    logout_timestamp: Optional[datetime] = None,
    duration_seconds: Optional[int] = None,
    extra_metadata: Optional[dict] = None,
) -> None:
    meta = {"telemetry_scope": "application_session_activity", "packet_capture": False}
    if extra_metadata:
        meta.update(extra_metadata)
    db.add(
        LoginActivityLog(
            session_uuid=session_uuid,
            employee_id=employee.id if employee else None,
            employee_code=employee.employee_code if employee else None,
            email=employee.email if employee else None,
            username=employee.username if employee else None,
            role=employee.role.value if employee else None,
            event_type=event_type,
            status=status_val,
            failure_reason=failure_reason,
            ip_address=ip_address,
            user_agent=user_agent,
            device_info=device_info,
            auth_method="password_jwt",
            login_timestamp=login_timestamp,
            logout_timestamp=logout_timestamp,
            duration_seconds=duration_seconds,
            metadata_json=json.dumps(meta),
        )
    )


@router.post("/register", response_model=TokenResponse)
def register(request: RegisterRequest, db: Session = Depends(get_db), http_request: Request = None):
    if db.query(Employee).filter(Employee.email == request.email).first():
        raise HTTPException(status_code=400, detail="Email is already registered")
    if db.query(Employee).filter(Employee.username == request.username).first():
        raise HTTPException(status_code=400, detail="Username is already taken")

    hashed = hash_password(request.password)

    # First user bootstraps SUPER_ADMIN; all subsequent self-registrations are strictly EMPLOYEE.
    is_first_user = db.query(Employee).count() == 0
    assigned_role = EmployeeRole.SUPER_ADMIN if is_first_user else EmployeeRole.EMPLOYEE

    clean_emp_code = request.employee_code.strip() if request.employee_code and request.employee_code.strip() else None
    if clean_emp_code and db.query(Employee).filter(Employee.employee_code == clean_emp_code).first():
        raise HTTPException(status_code=400, detail="Employee ID is already registered")

    now = datetime.utcnow()
    new_emp = Employee(
        email=request.email,
        username=request.username,
        full_name=request.full_name,
        hashed_password=hashed,
        role=assigned_role,
        employee_code=clean_emp_code,
        department=request.department or "Engineering",
        team=request.team.strip() if request.team and request.team.strip() else None,
        project=request.project.strip() if request.project and request.project.strip() else None,
        attendance_status=(request.attendance_status.strip() if request.attendance_status and request.attendance_status.strip() else "Active"),
        last_activity=now,
    )
    db.add(new_emp)
    db.commit()
    db.refresh(new_emp)

    companion_service.get_or_create_profile(db, new_emp)

    session_uuid = uuid.uuid4().hex
    token = create_access_token(
        data={"sub": str(new_emp.id), "email": new_emp.email, "role": new_emp.role.value},
        jti=session_uuid,
    )
    ip_address, user_agent, device_info = _extract_client_context(http_request)

    db.add(
        EmployeeSession(
            employee_id=new_emp.id,
            session_uuid=session_uuid,
            token=hash_token_digest(token),
            device_info=device_info,
            ip_address=ip_address,
            user_agent=user_agent,
            expires_at=now + timedelta(hours=24),
            created_at=now,
            last_seen_at=now,
        )
    )
    _record_login_activity(
        db,
        event_type="REGISTER",
        status_val="success",
        employee=new_emp,
        session_uuid=session_uuid,
        ip_address=ip_address,
        user_agent=user_agent,
        device_info=device_info,
        login_timestamp=now,
    )
    db.add(
        AuditLog(
            employee_id=new_emp.id,
            action="REGISTER",
            resource="AUTH",
            ip_address=ip_address,
            details=json.dumps({"session_uuid": session_uuid, "role": assigned_role.value}),
        )
    )
    db.commit()
    logger.info("Registered new account id=%s role=%s", new_emp.id, assigned_role.value)

    return TokenResponse(
        access_token=token,
        session_uuid=session_uuid,
        dashboard_target=resolve_dashboard_target(new_emp.role),
        employee_id=new_emp.id,
        employee_code=new_emp.employee_code,
        email=new_emp.email,
        username=new_emp.username,
        full_name=new_emp.full_name,
        role=new_emp.role,
        department=new_emp.department,
        team=new_emp.team,
        project=new_emp.project,
    )


@router.post("/login", response_model=TokenResponse)
def login(request: LoginRequest, db: Session = Depends(get_db), http_request: Request = None):
    if not (request.login or "").strip() or not (request.password or "").strip():
        raise HTTPException(status_code=400, detail="Username/email and password cannot be blank")
    ip_address, user_agent, device_info = _extract_client_context(http_request)
    now = datetime.utcnow()
    login_key = f"{ip_address}:{(request.login or '').strip().lower()[:120]}"
    employee = (
        db.query(Employee)
        .filter((Employee.email == request.login) | (Employee.username == request.login))
        .first()
    )

    if not employee or not verify_password(request.password, employee.hashed_password):
        allowed_acct, _, _, _ = api_metrics_service.check_rate_limit("auth_account", login_key)
        _record_login_activity(
            db,
            event_type="LOGIN_FAILED",
            status_val="failed",
            employee=employee,
            ip_address=ip_address,
            user_agent=user_agent,
            device_info=device_info,
            failure_reason="Rate limited after repeated failed attempts" if not allowed_acct else "Invalid credentials",
            login_timestamp=now,
            extra_metadata={"login_identifier": request.login[:120]},
        )
        db.commit()
        if not allowed_acct:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed login attempts for this account; please retry shortly.",
            )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username/email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not employee.is_active:
        _record_login_activity(
            db,
            event_type="LOGIN_FAILED",
            status_val="failed",
            employee=employee,
            ip_address=ip_address,
            user_agent=user_agent,
            device_info=device_info,
            failure_reason="Account deactivated",
            login_timestamp=now,
        )
        db.commit()
        raise HTTPException(status_code=400, detail="Account is deactivated")

    if request.expected_role and request.expected_role.strip():
        portal = request.expected_role.strip().lower()
        actual_portal = resolve_dashboard_target(employee.role)
        portal_valid = (
            (portal in ("admin", "super_admin") and actual_portal == "admin")
            or (portal == "hr" and actual_portal == "hr")
            or (portal == "employee" and actual_portal == "employee")
        )
        if not portal_valid:
            _record_login_activity(
                db,
                event_type="LOGIN_FAILED",
                status_val="failed",
                employee=employee,
                ip_address=ip_address,
                user_agent=user_agent,
                device_info=device_info,
                failure_reason=f"Role portal mismatch (selected={portal}, actual={employee.role.value})",
                login_timestamp=now,
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Access denied: this account ({employee.role.value}) must sign in using the {actual_portal.upper()} Login option.",
            )

    employee.last_activity = now
    companion_service.get_or_create_profile(db, employee)

    session_uuid = uuid.uuid4().hex
    token = create_access_token(
        data={"sub": str(employee.id), "email": employee.email, "role": employee.role.value},
        jti=session_uuid,
    )

    db.add(
        EmployeeSession(
            employee_id=employee.id,
            session_uuid=session_uuid,
            token=hash_token_digest(token),
            device_info=device_info,
            ip_address=ip_address,
            user_agent=user_agent,
            expires_at=now + timedelta(hours=24),
            created_at=now,
            last_seen_at=now,
        )
    )
    _record_login_activity(
        db,
        event_type="LOGIN_SUCCESS",
        status_val="success",
        employee=employee,
        session_uuid=session_uuid,
        ip_address=ip_address,
        user_agent=user_agent,
        device_info=device_info,
        login_timestamp=now,
    )
    db.add(
        AuditLog(
            employee_id=employee.id,
            action="LOGIN",
            resource="AUTH",
            ip_address=ip_address,
            details=json.dumps({"session_uuid": session_uuid, "role": employee.role.value}),
        )
    )
    db.commit()

    return TokenResponse(
        access_token=token,
        session_uuid=session_uuid,
        dashboard_target=resolve_dashboard_target(employee.role),
        employee_id=employee.id,
        employee_code=employee.employee_code,
        email=employee.email,
        username=employee.username,
        full_name=employee.full_name,
        role=employee.role,
        department=employee.department,
        team=employee.team,
        project=employee.project,
    )


@router.post("/logout")
def logout(
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
    http_request: Request = None,
    token: Optional[str] = Depends(oauth2_scheme),
):
    ip_address, user_agent, device_info = _extract_client_context(http_request)
    now = datetime.utcnow()
    raw_token = token if isinstance(token, str) and token else None

    session_uuid: Optional[str] = None
    duration_seconds: Optional[int] = None
    login_ts: Optional[datetime] = None

    if raw_token:
        payload = decode_access_token(raw_token) or {}
        session_uuid = payload.get("jti")
        token_digest = hash_token_digest(raw_token)
        filters = [EmployeeSession.token == raw_token, EmployeeSession.token == token_digest]
        if session_uuid:
            filters.append(EmployeeSession.session_uuid == str(session_uuid))
        active_sessions = (
            db.query(EmployeeSession)
            .filter(EmployeeSession.employee_id == current_employee.id, or_(*filters), EmployeeSession.is_revoked == False)
            .all()
        )
    else:
        active_sessions = (
            db.query(EmployeeSession)
            .filter(EmployeeSession.employee_id == current_employee.id, EmployeeSession.is_revoked == False)
            .all()
        )

    for sess in active_sessions:
        sess.is_revoked = True
        sess.logout_at = now
        sess.logout_reason = "user_logout"
        if not session_uuid and sess.session_uuid:
            session_uuid = sess.session_uuid
        if sess.created_at and login_ts is None:
            login_ts = sess.created_at
            duration_seconds = max(0, int((now - sess.created_at).total_seconds()))

    _record_login_activity(
        db,
        event_type="LOGOUT",
        status_val="success",
        employee=current_employee,
        session_uuid=session_uuid,
        ip_address=ip_address,
        user_agent=user_agent,
        device_info=device_info,
        login_timestamp=login_ts,
        logout_timestamp=now,
        duration_seconds=duration_seconds,
        extra_metadata={"revoked_sessions_count": len(active_sessions)},
    )
    db.add(
        AuditLog(
            employee_id=current_employee.id,
            action="LOGOUT",
            resource="AUTH",
            ip_address=ip_address,
            details=json.dumps({"session_uuid": session_uuid, "duration_seconds": duration_seconds}),
        )
    )
    db.commit()
    return {
        "message": "Successfully logged out and session revoked",
        "session_uuid": session_uuid,
        "logout_timestamp": now.isoformat(),
        "duration_seconds": duration_seconds,
    }


@router.get("/me", response_model=EmployeeResponse)
def get_me(current_employee: Employee = Depends(get_current_employee)):
    res = EmployeeResponse.model_validate(current_employee)
    res.dashboard_target = resolve_dashboard_target(current_employee.role)
    return res


@router.post("/reset-password")
def reset_password(
    request: PasswordResetRequest,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
    http_request: Request = None,
):
    if not verify_password(request.current_password, current_employee.hashed_password):
        raise HTTPException(status_code=400, detail="Current password incorrect")

    ip_address, user_agent, device_info = _extract_client_context(http_request)
    current_employee.hashed_password = hash_password(request.new_password)
    _record_login_activity(
        db,
        event_type="PASSWORD_RESET",
        status_val="success",
        employee=current_employee,
        ip_address=ip_address,
        user_agent=user_agent,
        device_info=device_info,
    )
    db.add(AuditLog(employee_id=current_employee.id, action="RESET_PASSWORD", resource="AUTH", ip_address=ip_address))
    db.commit()
    return {"message": "Password successfully updated"}
