from datetime import date, timedelta
import re
from typing import Annotated, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session
from ..database import get_db
from ..models.attendance import AttendanceSession, DailyAttendance, OvertimeRecord
from ..models.hr import AttendanceCorrectionRequest, WellbeingCheckin
from ..models.user import Employee, EmployeeRole, EmployeeSession, AuditLog
from ..schemas.employee import EmployeeResponse, EmployeeUpdate
from ..schemas.auth import AdminCreateEmployeeRequest, AdminResetPasswordRequest
from ..auth.security import hash_password
from ..auth.dependencies import get_current_employee, require_admin, require_hr, require_super_admin
from ..services.api_metrics_service import api_metrics_service
from ..services.hr_management_service import (
    VALID_EMPLOYMENT_STATUSES,
    apply_employee_filters,
    export_employees_csv,
    get_employee_profile,
    record_hr_activity,
    serialize_employee_dict,
    sync_employee_org_links,
)

router = APIRouter(prefix="/employees", tags=["Employee Management"])


def _clean_optional_str(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


_PHONE_RE = re.compile(r"^\+?[0-9][0-9\-\s().]{5,18}[0-9]$")


def _validate_employment_fields(
    *,
    username: Optional[str] = None,
    full_name: Optional[str] = None,
    employment_status: Optional[str] = None,
    joining_date: Optional[date] = None,
    phone: Optional[str] = None,
    manager_id: Optional[int] = None,
    self_id: Optional[int] = None,
    db: Optional[Session] = None,
) -> None:
    if username is not None and not username.strip():
        raise HTTPException(status_code=400, detail="Username cannot be blank")
    if full_name is not None and not full_name.strip():
        raise HTTPException(status_code=400, detail="Full name cannot be empty")
    if phone is not None and phone.strip():
        p = phone.strip()
        digits = sum(1 for ch in p if ch.isdigit())
        if not _PHONE_RE.match(p) or digits < 7 or digits > 15:
            raise HTTPException(status_code=400, detail="Invalid phone number format (expected 7-15 digits)")
    if employment_status is not None and employment_status.strip():
        if employment_status.strip() not in VALID_EMPLOYMENT_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid employment_status. Allowed: {', '.join(VALID_EMPLOYMENT_STATUSES)}",
            )
    if joining_date is not None and joining_date > (date.today() + timedelta(days=366)):
        raise HTTPException(status_code=400, detail="Joining date cannot be more than 1 year in the future")
    if manager_id is not None and db is not None:
        if self_id is not None and manager_id == self_id:
            raise HTTPException(status_code=400, detail="An employee cannot be assigned as their own manager")
        mgr = db.query(Employee.id).filter(Employee.id == manager_id).first()
        if not mgr:
            raise HTTPException(status_code=404, detail="Assigned manager not found")


@router.get("", response_model=List[EmployeeResponse])
def list_employees(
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
    limit: Annotated[Optional[int], Query(ge=1, le=2000)] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    current_employee: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    """HR / Admin endpoint to list, filter, sort, and search employees across 600+ records."""
    query = apply_employee_filters(
        db,
        db.query(Employee),
        search=search,
        employee_code=employee_code,
        department=department,
        designation=designation,
        team=team,
        project=project,
        employment_status=employment_status,
        attendance_status=attendance_status,
        role=role,
        is_active=is_active,
        joining_from=joining_from,
        joining_to=joining_to,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    if isinstance(offset, int) and offset > 0:
        query = query.offset(offset)
    if isinstance(limit, int) and limit > 0:
        query = query.limit(limit)
    return query.all()


@router.get("/directory")
def get_employee_directory_paginated(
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
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 25,
    _hr: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    """Paginated HR directory supporting all 9 simultaneous filters, sorting, and facet options."""
    base_q = apply_employee_filters(
        db,
        db.query(Employee),
        search=search,
        employee_code=employee_code,
        department=department,
        designation=designation,
        team=team,
        project=project,
        employment_status=employment_status,
        attendance_status=attendance_status,
        role=role,
        is_active=is_active,
        joining_from=joining_from,
        joining_to=joining_to,
        date_from=date_from,
        date_to=date_to,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    total = base_q.count()
    total_pages = max(1, (total + page_size - 1) // page_size)
    rows = base_q.offset((page - 1) * page_size).limit(page_size).all()

    all_meta = db.query(
        Employee.department,
        Employee.designation,
        Employee.team,
        Employee.project,
        Employee.employment_status,
    ).all()
    return {
        "items": [serialize_employee_dict(e) for e in rows],
        "pagination": {
            "page": page,
            "page_size": page_size,
            "total_items": total,
            "total_pages": total_pages,
        },
        "facets": {
            "departments": sorted({r[0] for r in all_meta if r[0]}),
            "designations": sorted({r[1] for r in all_meta if r[1]}),
            "teams": sorted({r[2] for r in all_meta if r[2]}),
            "projects": sorted({r[3] for r in all_meta if r[3]}),
            "employment_statuses": list(VALID_EMPLOYMENT_STATUSES),
        },
    }


@router.get("/export")
def export_authorized_employees(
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
    hr_actor: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    """Export authorized, filtered employee directory records as sanitized CSV."""
    rows = (
        apply_employee_filters(
            db,
            db.query(Employee),
            search=search,
            employee_code=employee_code,
            department=department,
            designation=designation,
            team=team,
            project=project,
            employment_status=employment_status,
            attendance_status=attendance_status,
            role=role,
            is_active=is_active,
            joining_from=joining_from,
            joining_to=joining_to,
            date_from=date_from,
            date_to=date_to,
        )
        .limit(5000)
        .all()
    )
    csv_body = export_employees_csv(rows)
    record_hr_activity(
        db,
        actor_id=hr_actor.id,
        action="EXPORT_EMPLOYEES",
        entity_type="EMPLOYEE_DIRECTORY",
        details=f"Exported {len(rows)} employee records",
    )
    db.commit()
    return Response(
        content=csv_body,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=vcamp_employees_export.csv"},
    )


@router.post("", response_model=EmployeeResponse)
def create_employee(
    request: AdminCreateEmployeeRequest,
    current_employee: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    """Admin / HR endpoint to create a new employee account (Admin required for elevated roles)."""
    requested_role = request.role or EmployeeRole.EMPLOYEE
    if requested_role != EmployeeRole.EMPLOYEE and current_employee.role not in (
        EmployeeRole.ADMIN,
        EmployeeRole.SUPER_ADMIN,
    ):
        raise HTTPException(
            status_code=403,
            detail="Only Admins can provision HR or Administrator accounts",
        )
    if requested_role == EmployeeRole.SUPER_ADMIN and current_employee.role != EmployeeRole.SUPER_ADMIN:
        raise HTTPException(status_code=403, detail="Only Super Admins can create Super Admin accounts")

    _validate_employment_fields(
        username=request.username,
        full_name=request.full_name,
        employment_status=request.employment_status,
        joining_date=request.joining_date,
        phone=request.phone,
        manager_id=request.manager_id,
        db=db,
    )

    if db.query(Employee).filter(Employee.email == request.email).first():
        raise HTTPException(status_code=400, detail="Email is already registered")
    if db.query(Employee).filter(Employee.username == request.username).first():
        raise HTTPException(status_code=400, detail="Username is already taken")

    clean_emp_code = _clean_optional_str(request.employee_code)
    if clean_emp_code and db.query(Employee).filter(Employee.employee_code == clean_emp_code).first():
        raise HTTPException(status_code=400, detail="Employee ID already assigned to another employee")

    emp_status = _clean_optional_str(request.employment_status) or "Active"
    new_emp = Employee(
        email=request.email,
        username=request.username.strip(),
        full_name=request.full_name.strip(),
        hashed_password=hash_password(request.password),
        role=requested_role,
        employee_code=clean_emp_code,
        department=_clean_optional_str(request.department) or "Engineering",
        designation=_clean_optional_str(request.designation),
        team=_clean_optional_str(request.team),
        project=_clean_optional_str(request.project),
        employment_status=emp_status,
        joining_date=request.joining_date or date.today(),
        phone=_clean_optional_str(request.phone),
        manager_id=request.manager_id,
        attendance_status=_clean_optional_str(request.attendance_status) or "Active",
        is_active=(emp_status != "Inactive" and emp_status != "Terminated"),
    )
    sync_employee_org_links(db, new_emp)
    db.add(new_emp)
    db.flush()

    record_hr_activity(
        db,
        actor_id=current_employee.id,
        target_employee_id=new_emp.id,
        action="CREATE_EMPLOYEE",
        entity_type="EMPLOYEE",
        entity_id=new_emp.id,
        new_value={"email": new_emp.email, "employee_code": new_emp.employee_code, "department": new_emp.department, "team": new_emp.team},
        details=f"Created employee {new_emp.full_name} ({new_emp.email})",
    )
    db.commit()
    db.refresh(new_emp)
    api_metrics_service.cache.invalidate("hr:")
    return new_emp


@router.get("/{employee_id}/profile")
def get_employee_full_profile(
    employee_id: int,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    """View individual employee profile with department, designation, team, manager & attendance summary."""
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    is_authorized = (
        current_employee.id == employee_id
        or current_employee.role in (EmployeeRole.HR, EmployeeRole.ADMIN, EmployeeRole.SUPER_ADMIN)
        or emp.manager_id == current_employee.id
    )
    if not is_authorized:
        raise HTTPException(status_code=403, detail="Not authorized to view this employee profile")

    return get_employee_profile(db, emp)


@router.get("/{employee_id}", response_model=EmployeeResponse)
def get_employee(
    employee_id: int,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    if current_employee.id != employee_id and current_employee.role not in [
        EmployeeRole.HR,
        EmployeeRole.ADMIN,
        EmployeeRole.SUPER_ADMIN,
    ]:
        raise HTTPException(status_code=403, detail="Not authorized to view this employee")

    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    return emp


@router.put("/{employee_id}", response_model=EmployeeResponse)
def update_employee(
    employee_id: int,
    update_data: EmployeeUpdate,
    current_employee: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    """Admin / HR endpoint to update employee directory, Employee ID, designation, team, or status."""
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")

    _validate_employment_fields(
        full_name=update_data.full_name,
        employment_status=update_data.employment_status,
        joining_date=update_data.joining_date,
        phone=update_data.phone,
        manager_id=update_data.manager_id,
        self_id=emp.id,
        db=db,
    )

    prev_snapshot = serialize_employee_dict(emp)

    if update_data.full_name is not None:
        emp.full_name = update_data.full_name.strip()
    if update_data.department is not None:
        emp.department = _clean_optional_str(update_data.department) or emp.department
    if update_data.designation is not None:
        emp.designation = _clean_optional_str(update_data.designation)
    if update_data.employee_code is not None:
        clean_code = _clean_optional_str(update_data.employee_code)
        if clean_code:
            existing_code = (
                db.query(Employee)
                .filter(Employee.employee_code == clean_code, Employee.id != emp.id)
                .first()
            )
            if existing_code:
                raise HTTPException(status_code=400, detail="Employee ID already assigned to another employee")
        emp.employee_code = clean_code
    if update_data.team is not None:
        emp.team = _clean_optional_str(update_data.team)
    if update_data.project is not None:
        emp.project = _clean_optional_str(update_data.project)
    if update_data.joining_date is not None:
        emp.joining_date = update_data.joining_date
    if update_data.phone is not None:
        emp.phone = _clean_optional_str(update_data.phone)
    if update_data.manager_id is not None:
        emp.manager_id = update_data.manager_id
    if update_data.attendance_status is not None:
        emp.attendance_status = _clean_optional_str(update_data.attendance_status) or "Active"
    if update_data.employment_status is not None:
        clean_es = _clean_optional_str(update_data.employment_status) or "Active"
        emp.employment_status = clean_es
        if emp.role == EmployeeRole.EMPLOYEE:
            emp.is_active = clean_es not in ("Inactive", "Terminated")

    if update_data.role is not None:
        if current_employee.role != EmployeeRole.SUPER_ADMIN:
            raise HTTPException(status_code=403, detail="Only Super Admins can modify employee roles")
        emp.role = update_data.role

    if update_data.is_active is not None:
        if emp.role != EmployeeRole.EMPLOYEE and current_employee.role not in (
            EmployeeRole.ADMIN,
            EmployeeRole.SUPER_ADMIN,
        ):
            raise HTTPException(status_code=403, detail="Only Admins can toggle active status on HR/Admin accounts")
        emp.is_active = update_data.is_active
        if not update_data.is_active and update_data.employment_status is None:
            emp.employment_status = "Inactive"
        elif update_data.is_active and emp.employment_status in ("Inactive", "Terminated") and update_data.employment_status is None:
            emp.employment_status = "Active"

    sync_employee_org_links(db, emp)
    record_hr_activity(
        db,
        actor_id=current_employee.id,
        target_employee_id=emp.id,
        action="UPDATE_EMPLOYEE",
        entity_type="EMPLOYEE",
        entity_id=emp.id,
        previous_value=prev_snapshot,
        new_value=serialize_employee_dict(emp),
        details=f"Updated employee {emp.full_name}",
    )
    db.commit()
    db.refresh(emp)
    api_metrics_service.cache.invalidate("hr:")
    return emp


@router.post("/{employee_id}/reset-password")
def admin_reset_employee_password(
    employee_id: int,
    payload: AdminResetPasswordRequest,
    current_employee: Employee = Depends(require_hr),
    db: Session = Depends(get_db),
):
    """Reset another account's password with strict hierarchical RBAC & session revocation."""
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    if emp.role != EmployeeRole.EMPLOYEE and current_employee.role not in (
        EmployeeRole.ADMIN,
        EmployeeRole.SUPER_ADMIN,
    ):
        raise HTTPException(status_code=403, detail="Only Admins can reset passwords for HR or Admin accounts")
    if emp.role == EmployeeRole.SUPER_ADMIN and current_employee.role != EmployeeRole.SUPER_ADMIN:
        raise HTTPException(status_code=403, detail="Only Super Admins can reset Super Admin passwords")

    emp.hashed_password = hash_password(payload.new_password)
    db.query(EmployeeSession).filter(
        EmployeeSession.employee_id == emp.id,
        EmployeeSession.is_revoked == False,
    ).update({"is_revoked": True, "logout_reason": "admin_password_reset"})

    record_hr_activity(
        db,
        actor_id=current_employee.id,
        target_employee_id=emp.id,
        action="RESET_EMPLOYEE_PASSWORD",
        entity_type="EMPLOYEE",
        entity_id=emp.id,
        details=f"Password reset for {emp.username}",
    )
    db.add(
        AuditLog(
            employee_id=current_employee.id,
            action="ADMIN_RESET_PASSWORD",
            resource="EMPLOYEE",
            details=f"Reset password for employee_id={emp.id}",
        )
    )
    db.commit()
    return {"message": f"Password updated for {emp.full_name}", "employee_id": emp.id}


@router.delete("/{employee_id}")
def delete_employee(
    employee_id: int,
    current_employee: Employee = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    emp = db.query(Employee).filter(Employee.id == employee_id).first()
    if not emp:
        raise HTTPException(status_code=404, detail="Employee not found")
    if emp.id == current_employee.id:
        raise HTTPException(status_code=400, detail="Cannot delete your own active Super Admin account")

    has_history = any(
        [
            db.query(DailyAttendance.id).filter(DailyAttendance.employee_id == emp.id).first() is not None,
            db.query(AttendanceSession.id).filter(AttendanceSession.employee_id == emp.id).first() is not None,
            db.query(OvertimeRecord.id).filter(OvertimeRecord.employee_id == emp.id).first() is not None,
            db.query(WellbeingCheckin.id).filter(WellbeingCheckin.employee_id == emp.id).first() is not None,
            db.query(AttendanceCorrectionRequest.id).filter(AttendanceCorrectionRequest.employee_id == emp.id).first() is not None,
        ]
    )

    if has_history:
        # Preserve historical attendance, wellbeing & audit records instead of cascading deletion.
        emp.is_active = False
        emp.employment_status = "Terminated"
        db.query(EmployeeSession).filter(
            EmployeeSession.employee_id == emp.id,
            EmployeeSession.is_revoked == False,
        ).update({"is_revoked": True, "logout_reason": "employee_archived"})
        record_hr_activity(
            db,
            actor_id=current_employee.id,
            target_employee_id=emp.id,
            action="ARCHIVE_EMPLOYEE",
            entity_type="EMPLOYEE",
            entity_id=emp.id,
            details=f"Archived employee {emp.full_name} ({emp.employee_code or emp.id}) while preserving historical records",
        )
        db.commit()
        api_metrics_service.cache.invalidate("hr:")
        return {
            "message": f"Employee {employee_id} archived (historical records preserved)",
            "archived": True,
            "history_preserved": True,
        }

    record_hr_activity(
        db,
        actor_id=current_employee.id,
        action="DELETE_EMPLOYEE",
        entity_type="EMPLOYEE",
        entity_id=employee_id,
        details=f"Deleted employee {employee_id} ({emp.full_name})",
    )
    db.delete(emp)
    db.commit()
    api_metrics_service.cache.invalidate("hr:")
    return {
        "message": f"Employee {employee_id} deleted successfully",
        "archived": False,
        "history_preserved": True,
    }
