import hashlib
import os
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .database import engine, Base, SessionLocal
from .logging_config import logger
from .migrations import run_migrations
from .models.user import Employee, EmployeeRole
from .auth.security import hash_password
from .seeder import seed_default_role_accounts
from .services.api_metrics_service import api_metrics_service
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
    hr,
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

    db = SessionLocal()
    try:
        seed_default_role_accounts(db)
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

app.add_middleware(GZipMiddleware, minimum_size=500)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_origin_regex=(
        r"^(https?://(127\.0\.0\.1|localhost)(:\d+)?|app://vcamp)$"
        if settings.DESKTOP_MODE
        else None
    ),
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
)


def _resolve_rate_subject(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "").strip()
    client_ip = xff.split(",")[0].strip() if xff else (request.client.host if request.client else "unknown")
    auth_hdr = request.headers.get("authorization", "")
    if auth_hdr.startswith("Bearer ") and len(auth_hdr) > 16:
        tok_hash = hashlib.sha256(auth_hdr[7:].encode("utf-8")).hexdigest()[:16]
        return f"tok:{tok_hash}"
    return f"ip:{client_ip}"


@app.middleware("http")
async def security_and_request_logging_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    path = request.url.path
    method = request.method

    rl_limit: int | None = None
    rl_remaining: int | None = None
    rl_reset: int | None = None

    if path.startswith("/api/") and method != "OPTIONS":
        tier = api_metrics_service.classify_tier(path)
        subject = _resolve_rate_subject(request)
        allowed, rl_limit, rl_remaining, rl_reset = api_metrics_service.check_rate_limit(tier, subject)
        if not allowed:
            retry_after = max(1, rl_reset - int(time.time()))
            api_metrics_service.begin_request()
            api_metrics_service.end_request(
                method=method,
                path=path,
                status_code=429,
                duration_ms=0.5,
                request_id=request_id,
            )
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "Rate limit exceeded; please retry shortly.",
                    "tier": tier,
                    "request_id": request_id,
                },
                headers={
                    "X-Request-ID": request_id,
                    "X-RateLimit-Limit": str(rl_limit),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(rl_reset),
                    "Retry-After": str(retry_after),
                },
            )

    start = time.monotonic()
    api_metrics_service.begin_request()
    try:
        response = await call_next(request)
    except Exception as exc:
        elapsed_ms = round((time.monotonic() - start) * 1000.0, 2)
        api_metrics_service.end_request(
            method=method,
            path=path,
            status_code=500,
            duration_ms=elapsed_ms,
            request_id=request_id,
        )
        logger.exception("Unhandled error request_id=%s path=%s: %s", request_id, path, exc)
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "request_id": request_id},
        )
    elapsed_ms = round((time.monotonic() - start) * 1000.0, 2)
    api_metrics_service.end_request(
        method=method,
        path=path,
        status_code=response.status_code,
        duration_ms=elapsed_ms,
        request_id=request_id,
    )
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Response-Time-Ms"] = str(elapsed_ms)
    response.headers["X-Worker-PID"] = str(os.getpid())
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if rl_limit is not None:
        response.headers["X-RateLimit-Limit"] = str(rl_limit)
        response.headers["X-RateLimit-Remaining"] = str(rl_remaining)
        response.headers["X-RateLimit-Reset"] = str(rl_reset)
    if path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    logger.info(
        "http request_id=%s method=%s path=%s status=%s duration_ms=%s",
        request_id,
        method,
        path,
        response.status_code,
        elapsed_ms,
    )
    return response

app.include_router(auth.router, prefix=settings.API_V1_STR)
app.include_router(employees.router, prefix=settings.API_V1_STR)
app.include_router(hr.router, prefix=settings.API_V1_STR)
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
