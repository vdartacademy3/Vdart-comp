"""
Database Seeder for Role-Based Accounts (Admin, HR, Employee).
Passwords are always hashed with Argon2id before persistence; plain-text passwords are never stored.

Usage (CLI):
    python -m app.seeder
"""
import os
from datetime import datetime
from sqlalchemy.orm import Session

from .auth.security import hash_password
from .database import Base, SessionLocal, engine
from .logging_config import logger
from .migrations import run_migrations
from .models.user import Employee, EmployeeRole
from .services.companion_service import companion_service


def get_seed_specs() -> list[dict]:
    admin_pw = os.getenv("VCAMP_SEED_ADMIN_PASSWORD", "").strip() or os.getenv("VCAMP_DEMO_ADMIN_PASSWORD", "").strip() or "admin@12345"
    hr_pw = os.getenv("VCAMP_SEED_HR_PASSWORD", "").strip() or os.getenv("VCAMP_DEMO_HR_PASSWORD", "").strip() or "hr@12345"
    emp_pw = os.getenv("VCAMP_SEED_EMPLOYEE_PASSWORD", "").strip() or os.getenv("VCAMP_DEMO_USER_PASSWORD", "").strip() or "employe@12345"

    return [
        {
            "email": "admin@vcamp.ai",
            "username": "admin",
            "full_name": "VCamp Administrator",
            "raw_password": admin_pw,
            "role": EmployeeRole.SUPER_ADMIN,
            "department": "Executive",
            "employee_code": "VCAMP-ADMIN",
            "team": "Platform Ops",
            "project": "Enterprise Console",
        },
        {
            "email": "hr@vcamp.ai",
            "username": "hr",
            "full_name": "VCamp HR Manager",
            "raw_password": hr_pw,
            "role": EmployeeRole.HR,
            "department": "People Operations",
            "employee_code": "VCAMP-HR01",
            "team": "People Operations",
            "project": "Wellbeing & Attendance",
        },
        {
            "email": "employe@vcamp.ai",
            "username": "employe",
            "full_name": "VCamp Employee",
            "raw_password": emp_pw,
            "role": EmployeeRole.EMPLOYEE,
            "department": "Engineering",
            "employee_code": "VCAMP-EMP01",
            "team": "Core Product",
            "project": "VCamp Companion",
        },
    ]


def seed_default_role_accounts(db: Session) -> list[dict]:
    """Idempotently seed Admin, HR, and Employee accounts using Argon2id password hashes."""
    seeded = []
    now = datetime.utcnow()
    for spec in get_seed_specs():
        existing = (
            db.query(Employee)
            .filter((Employee.username == spec["username"]) | (Employee.email == spec["email"]))
            .first()
        )
        hashed = hash_password(spec["raw_password"])
        if existing is None:
            emp = Employee(
                email=spec["email"],
                username=spec["username"],
                full_name=spec["full_name"],
                hashed_password=hashed,
                role=spec["role"],
                employee_code=spec["employee_code"],
                department=spec["department"],
                team=spec["team"],
                project=spec["project"],
                attendance_status="Present",
                last_activity=now,
                is_active=True,
            )
            db.add(emp)
            db.commit()
            db.refresh(emp)
            companion_service.get_or_create_profile(db, emp)
            seeded.append({"username": emp.username, "role": emp.role.value, "action": "created"})
        else:
            existing.username = spec["username"]
            existing.hashed_password = hashed
            existing.role = spec["role"]
            if not existing.employee_code:
                existing.employee_code = spec["employee_code"]
            if not existing.team:
                existing.team = spec["team"]
            if not existing.project:
                existing.project = spec["project"]
            if not existing.attendance_status:
                existing.attendance_status = "Present"
            existing.is_active = True
            db.commit()
            companion_service.get_or_create_profile(db, existing)
            seeded.append({"username": existing.username, "role": existing.role.value, "action": "updated"})

    logger.info("Database seeder synchronized role accounts: admin, hr, employe")
    return seeded


def run_cli_seeder() -> None:
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)
    db = SessionLocal()
    try:
        results = seed_default_role_accounts(db)
        for item in results:
            print(f"[SEEDED] username={item['username']} role={item['role']} ({item['action']})")
    finally:
        db.close()


if __name__ == "__main__":
    run_cli_seeder()
