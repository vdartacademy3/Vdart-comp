from datetime import datetime
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..logging_config import update_request_user_context
from ..models.user import Employee, EmployeeRole, EmployeeSession, LoginActivityLog
from ..services.telemetry_service import telemetry_service
from .security import decode_access_token, hash_token_digest

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


def get_current_employee(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> Employee:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials or session expired",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token or not isinstance(token, str):
        raise credentials_exception

    payload = decode_access_token(token)
    if not payload:
        raise credentials_exception

    sub_val = payload.get("sub")
    if sub_val is None:
        raise credentials_exception

    try:
        employee_id = int(sub_val)
    except (ValueError, TypeError):
        raise credentials_exception

    now = datetime.utcnow()
    token_digest = hash_token_digest(token)
    jti = payload.get("jti")
    filters = [
        EmployeeSession.token == token,
        EmployeeSession.token == token_digest,
    ]
    if jti:
        filters.append(EmployeeSession.session_uuid == str(jti))

    session_row = (
        db.query(EmployeeSession)
        .filter(or_(*filters))
        .order_by(EmployeeSession.id.desc())
        .first()
    )
    if session_row is not None:
        if session_row.is_revoked:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session has been revoked",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if session_row.expires_at and session_row.expires_at <= now:
            session_row.is_revoked = True
            session_row.logout_at = session_row.logout_at or now
            session_row.logout_reason = session_row.logout_reason or "expired"
            db.add(
                LoginActivityLog(
                    session_uuid=session_row.session_uuid,
                    employee_id=employee_id,
                    event_type="SESSION_EXPIRED",
                    status="failed",
                    failure_reason="Session expired",
                    ip_address=session_row.ip_address or "127.0.0.1",
                    device_info=session_row.device_info,
                    auth_method="password_jwt",
                    logout_timestamp=now,
                )
            )
            db.commit()
            telemetry_service.record_activity(
                activity_type="SESSION_EXPIRED",
                activity_category="auth",
                module_name="sessions",
                action_status="failed",
                user_id=employee_id,
                session_uuid=session_row.session_uuid,
                summary="Expired user session rejected",
                critical=True,
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session has expired",
                headers={"WWW-Authenticate": "Bearer"},
            )

    employee = db.query(Employee).filter(Employee.id == employee_id).first()
    if not employee or not employee.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Employee account is deactivated or does not exist",
        )

    # Throttle last_seen_at writes to keep high-concurrency read paths fast
    if session_row is not None:
        interval = max(1, int(settings.SESSION_ACTIVITY_UPDATE_INTERVAL_SEC))
        if session_row.last_seen_at is None or (now - session_row.last_seen_at).total_seconds() >= interval:
            try:
                session_row.last_seen_at = now
                employee.last_activity = now
                db.commit()
            except Exception:
                db.rollback()

    update_request_user_context(
        user_id=employee.id,
        user_role=employee.role.value,
        session_uuid=str(jti) if jti else (session_row.session_uuid if session_row else None),
    )

    return employee


def require_hr(
    current_employee: Employee = Depends(get_current_employee),
) -> Employee:
    if current_employee.role not in [EmployeeRole.HR, EmployeeRole.ADMIN, EmployeeRole.SUPER_ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="HR or Administrative privileges required",
        )
    return current_employee


def require_admin(
    current_employee: Employee = Depends(get_current_employee),
) -> Employee:
    if current_employee.role not in [EmployeeRole.ADMIN, EmployeeRole.SUPER_ADMIN]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrative privileges required",
        )
    return current_employee


def require_super_admin(
    current_employee: Employee = Depends(get_current_employee),
) -> Employee:
    if current_employee.role != EmployeeRole.SUPER_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Super Administrator privileges required",
        )
    return current_employee


def verify_employee_tenant(employee_id: int, current_employee: Employee):
    """
    Strict Tenant Isolation Check:
    Ensures that an employee can ONLY access their own records.
    Even administrators must not silently masquerade as another employee's private session without authorization.
    """
    if current_employee.id != employee_id and current_employee.role != EmployeeRole.SUPER_ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: you can only access your own data",
        )
