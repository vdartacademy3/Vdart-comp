import os
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .database import engine, Base, SessionLocal
from .logging_config import logger
from .migrations import run_migrations
from .models.user import Employee, EmployeeRole
from .auth.security import hash_password
from .services.companion_service import companion_service
from .services.question_service import question_service
from .services.team_schedule_service import team_schedule_service

from .routers import (
    auth,
    employees,
    companion,
    conversations,
    sentiment,
    reminders,
    evaluation,
    questions,
    attendance,
    system,
)


def init_db():
    Base.metadata.create_all(bind=engine)
    run_migrations(engine)

    seed_db = SessionLocal()
    try:
        question_service.ensure_default_categories(seed_db)
        team_schedule_service.ensure_default_schedules(seed_db)
    finally:
        seed_db.close()

    if not settings.ENABLE_DEMO_ACCOUNTS:
        return

    admin_pw = os.getenv("VCAMP_DEMO_ADMIN_PASSWORD", "").strip()
    user_pw = os.getenv("VCAMP_DEMO_USER_PASSWORD", "").strip()
    if not admin_pw or not user_pw:
        return

    db = SessionLocal()
    try:
        demo_specs = [
            (
                "admin@vcamp.ai",
                "admin",
                "VCamp Administrator",
                admin_pw,
                EmployeeRole.SUPER_ADMIN,
                "Executive",
                "VCAMP-ADMIN",
                "HR & Platform Ops",
                "Enterprise Console",
            ),
            (
                "employee@vcamp.ai",
                "employee",
                "VCamp Employee",
                user_pw,
                EmployeeRole.EMPLOYEE,
                "Engineering",
                "VCAMP-EMP01",
                "Core Product",
                "VCamp Companion",
            ),
        ]
        for email, username, full_name, raw_pw, role, dept, emp_code, team_name, proj_name in demo_specs:
            existing = db.query(Employee).filter(Employee.email == email).first()
            if existing is None:
                emp = Employee(
                    email=email,
                    username=username,
                    full_name=full_name,
                    hashed_password=hash_password(raw_pw),
                    role=role,
                    employee_code=emp_code,
                    department=dept,
                    team=team_name,
                    project=proj_name,
                    attendance_status="Present",
                    is_active=True,
                )
                db.add(emp)
                db.commit()
                db.refresh(emp)
                companion_service.get_or_create_profile(db, emp)
            else:
                existing.hashed_password = hash_password(raw_pw)
                existing.role = role
                if not existing.employee_code:
                    existing.employee_code = emp_code
                if not existing.team:
                    existing.team = team_name
                if not existing.project:
                    existing.project = proj_name
                if not existing.attendance_status:
                    existing.attendance_status = "Present"
                existing.is_active = True
                db.commit()
                companion_service.get_or_create_profile(db, existing)
        logger.info("Synchronized configured demo accounts (admin@vcamp.ai, employee@vcamp.ai).")
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    logger.info("VCamp Backend initialized (data_dir=%s)", settings.DATA_DIR)
    yield
    logger.info("VCamp Backend shutting down.")


_is_prod = settings.ENVIRONMENT == "production" and not settings.DEBUG

app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    lifespan=lifespan,
    docs_url=None if _is_prod else "/api/docs",
    redoc_url=None if _is_prod else "/api/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_origin_regex=(
        r"^(https?://(127\.0\.0\.1|localhost)(:\d+)?|app://vcamp)$"
        if settings.DESKTOP_MODE
        else None
    ),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)


_AUTH_RATE_LOCK = threading.Lock()
_AUTH_RATE_BUCKETS: dict[str, deque] = {}


def _check_auth_http_rate_limit(key: str, max_attempts: int, window_seconds: int = 60) -> bool:
    now = time.monotonic()
    with _AUTH_RATE_LOCK:
        dq = _AUTH_RATE_BUCKETS.setdefault(key, deque())
        while dq and now - dq[0] > window_seconds:
            dq.popleft()
        if len(dq) >= max_attempts:
            return False
        dq.append(now)
        return True


@app.middleware("http")
async def security_and_request_logging_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    if request.method == "POST" and request.url.path in ("/api/auth/login", "/api/auth/register"):
        client_ip = request.client.host if request.client else "unknown"
        limit = 20 if request.url.path.endswith("/login") else 10
        if not _check_auth_http_rate_limit(f"{request.url.path}:{client_ip}", limit):
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many authentication attempts; please retry shortly.", "request_id": request_id},
            )
    start = time.monotonic()
    try:
        response = await call_next(request)
    except Exception as exc:
        logger.exception("Unhandled error request_id=%s path=%s: %s", request_id, request.url.path, exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "request_id": request_id},
        )
    elapsed_ms = round((time.monotonic() - start) * 1000.0, 2)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    logger.info(
        "http request_id=%s method=%s path=%s status=%s duration_ms=%s",
        request_id,
        request.method,
        request.url.path,
        response.status_code,
        elapsed_ms,
    )
    return response

app.include_router(auth.router, prefix=settings.API_V1_STR)
app.include_router(employees.router, prefix=settings.API_V1_STR)
app.include_router(companion.router, prefix=settings.API_V1_STR)
app.include_router(conversations.router, prefix=settings.API_V1_STR)
app.include_router(sentiment.router, prefix=settings.API_V1_STR)
app.include_router(reminders.router, prefix=settings.API_V1_STR)
app.include_router(evaluation.router, prefix=settings.API_V1_STR)
app.include_router(questions.router, prefix=settings.API_V1_STR)
app.include_router(attendance.router, prefix=settings.API_V1_STR)
app.include_router(system.router, prefix=settings.API_V1_STR)

app.mount("/uploads", StaticFiles(directory=settings.UPLOAD_DIR), name="uploads")


@app.get("/")
def root():
    return {
        "name": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "status": "running",
        "docs": "/api/docs",
    }
