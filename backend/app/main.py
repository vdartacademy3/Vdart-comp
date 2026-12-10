from datetime import datetime
import hashlib
import os
import time
import traceback
import uuid
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import (
    http_exception_handler as fastapi_http_exception_handler,
    request_validation_exception_handler as fastapi_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from .config import settings
from .database import engine, Base, SessionLocal
from .logging_config import (
    get_request_context,
    logger,
    redact_text,
    reset_request_context,
    sanitize_metadata,
    set_request_context,
)
from .migrations import run_migrations
from .models.user import Employee, EmployeeRole
from .auth.security import decode_access_token, hash_password
from .seeder import seed_default_role_accounts
from .services.api_metrics_service import api_metrics_service
from .middleware.rate_limiter import extract_client_ip, rate_limiter
from .services.companion_service import companion_service
from .services.question_service import question_service
from .services.team_schedule_service import team_schedule_service
from .services.telemetry_service import (
    classify_error_category,
    classify_route_activity,
    detect_client_type,
    resolve_module_name,
    telemetry_service,
)
from .services.ai.ai_health import check_custom_ai_health
from .services.ai.custom_model_client import custom_model_client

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
    ai_platform,
    logs,
    sessions,
)
from .services.ai_platform import (
    detect_hardware_capabilities,
    model_runtime_manager,
    resource_monitor_service,
    storage_manager,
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
    import threading

    init_db()
    storage_manager.ensure_layout()
    telemetry_service.start()
    threading.Thread(target=detect_hardware_capabilities, name="vcamp-hw-warmup", daemon=True).start()
    resource_monitor_service.start_background_sampler(interval_sec=30.0)
    logger.info("VCamp Backend initialized (data_dir=%s)", settings.DATA_DIR)
    try:
        yield
    finally:
        resource_monitor_service.stop_background_sampler()
        model_runtime_manager.unload_all()
        await custom_model_client.aclose()
        await rate_limiter.aclose()
        telemetry_service.stop(timeout=3.0)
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
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "X-VCamp-Client", "X-VCamp-Device"],
    expose_headers=["X-Request-ID", "X-Response-Time-Ms"],
)


@app.exception_handler(HTTPException)
async def tracked_http_exception_handler(request: Request, exc: HTTPException):
    request.state._vcamp_error_msg = redact_text(str(exc.detail or f"HTTP {exc.status_code}"), 450)
    return await fastapi_http_exception_handler(request, exc)


@app.exception_handler(RequestValidationError)
async def tracked_validation_exception_handler(request: Request, exc: RequestValidationError):
    safe_errs = sanitize_metadata(exc.errors()[:3])
    request.state._vcamp_error_msg = redact_text(f"Validation error: {safe_errs}", 450)
    return await fastapi_validation_exception_handler(request, exc)


def _extract_initial_jwt_context(request: Request) -> tuple[int | None, str | None, str | None]:
    auth_hdr = (request.headers.get("Authorization") or "").strip()
    if not auth_hdr.lower().startswith("bearer "):
        return None, None, None
    payload = decode_access_token(auth_hdr[7:].strip())
    if not payload:
        return None, None, None
    uid = None
    try:
        if payload.get("sub") is not None:
            uid = int(payload["sub"])
    except (ValueError, TypeError):
        uid = None
    role_val = str(payload.get("role")) if payload.get("role") else None
    jti = str(payload.get("jti")) if payload.get("jti") else None
    return uid, role_val, jti


@app.middleware("http")
async def security_and_request_logging_middleware(request: Request, call_next):
    request_id = (request.headers.get("X-Request-ID") or "").strip()[:64] or uuid.uuid4().hex[:12]
    path = request.url.path
    method = request.method
    client_type = detect_client_type(request)
    ip_address = extract_client_ip(request)
    user_agent = request.headers.get("User-Agent")
    init_uid, init_role, init_sess = _extract_initial_jwt_context(request)
    request_ts = datetime.utcnow()

    ctx_tokens = set_request_context(
        request_id=request_id,
        user_id=init_uid,
        user_role=init_role,
        session_uuid=init_sess,
        client_type=client_type,
    )
    should_persist = method.upper() != "OPTIONS" and path.startswith("/api/")

    def _emit_telemetry(status_code: int, duration_ms: float, exc: BaseException | None = None) -> None:
        if not should_persist and status_code < 400:
            return
        ctx = get_request_context()
        eff_uid = ctx.get("user_id")
        eff_role = ctx.get("user_role")
        eff_sess = ctx.get("session_uuid")
        resp_ts = datetime.utcnow()

        telemetry_service.record_request(
            request_id=request_id,
            http_method=method,
            endpoint=path,
            status_code=status_code,
            duration_ms=duration_ms,
            request_timestamp=request_ts,
            response_timestamp=resp_ts,
            user_id=eff_uid,
            session_uuid=eff_sess,
            client_type=client_type,
            ip_address=ip_address,
            user_agent=user_agent,
            exc=exc,
        )

        if status_code >= 400 or exc is not None:
            err_cat = classify_error_category(status_code, exc=exc) or "server_error"
            if exc is not None:
                err_msg = redact_text(f"{type(exc).__name__}: {exc}", 450)
                detail_sum = redact_text(traceback.format_exc(), 1500)
            else:
                err_msg = getattr(request.state, "_vcamp_error_msg", None) or f"HTTP {status_code} on {method} {path}"
                detail_sum = None
            telemetry_service.record_error(
                request_id=request_id,
                module_name=resolve_module_name(path),
                endpoint=path,
                http_method=method,
                http_status=status_code,
                error_category=err_cat,
                error_message=err_msg,
                detail_summary=detail_sum,
                user_id=eff_uid,
                client_type=client_type,
            )

        act_info = classify_route_activity(method, path, status_code, eff_uid, eff_role)
        if act_info is not None:
            act_type, act_cat, act_status, act_summary = act_info
            telemetry_service.record_activity(
                activity_type=act_type,
                activity_category=act_cat,
                module_name=resolve_module_name(path),
                action_status=act_status,
                user_id=eff_uid,
                user_role=eff_role,
                source_app=client_type,
                request_id=request_id,
                session_uuid=eff_sess,
                summary=act_summary,
                critical=(status_code in (401, 403, 500)),
            )

    try:
        # Enforce request body size bounds (allow larger payloads only on dedicated file upload endpoints)
        content_len_hdr = request.headers.get("Content-Length")
        if content_len_hdr and content_len_hdr.isdigit():
            max_allowed = (
                settings.MAX_UPLOAD_SIZE_BYTES
                if "/upload" in path
                else settings.MAX_REQUEST_BODY_BYTES
            )
            if int(content_len_hdr) > max_allowed:
                request.state._vcamp_error_msg = "Request payload exceeds configured size limit"
                _emit_telemetry(413, 0.2)
                return JSONResponse(
                    status_code=413,
                    content={"detail": "Request payload exceeds configured size limit", "request_id": request_id},
                    headers={"X-Request-ID": request_id},
                )

        rl_decision = await rate_limiter.check_request(request)
        if rl_decision is not None and not rl_decision.allowed:
            api_metrics_service.begin_request()
            api_metrics_service.end_request(
                method=method,
                path=path,
                status_code=429,
                duration_ms=0.5,
                request_id=request_id,
            )
            request.state._vcamp_error_msg = f"Rate limit exceeded for {rl_decision.category}"
            _emit_telemetry(429, 0.5)
            return JSONResponse(
                status_code=429,
                content={
                    "detail": f"Rate limit exceeded for {rl_decision.category}; retry in {rl_decision.retry_after}s.",
                    "category": rl_decision.category,
                    "retry_after": rl_decision.retry_after,
                    "request_id": request_id,
                },
                headers={
                    "Retry-After": str(rl_decision.retry_after),
                    "X-RateLimit-Limit": str(rl_decision.limit),
                    "X-RateLimit-Remaining": "0",
                    "X-Request-ID": request_id,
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
            _emit_telemetry(500, elapsed_ms, exc=exc)
            logger.exception("Unhandled error request_id=%s path=%s: %s", request_id, path, exc)
            return JSONResponse(
                status_code=500,
                content={"detail": "Internal server error", "request_id": request_id},
                headers={"X-Request-ID": request_id},
            )
        elapsed_ms = round((time.monotonic() - start) * 1000.0, 2)
        api_metrics_service.end_request(
            method=method,
            path=path,
            status_code=response.status_code,
            duration_ms=elapsed_ms,
            request_id=request_id,
        )
        _emit_telemetry(response.status_code, elapsed_ms)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Response-Time-Ms"] = str(elapsed_ms)
        response.headers["X-Worker-PID"] = str(os.getpid())
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if _is_prod:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if rl_decision is not None:
            response.headers["X-RateLimit-Limit"] = str(rl_decision.limit)
            response.headers["X-RateLimit-Remaining"] = str(rl_decision.remaining)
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
    finally:
        reset_request_context(ctx_tokens)


@app.get("/health")
def health_liveness():
    return {"status": "ok", "service": settings.PROJECT_NAME, "version": settings.VERSION}


@app.get("/health/ready")
def health_readiness():
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable")
    finally:
        db.close()
    return {
        "status": "ready",
        "database": "connected",
        "db_dialect": "sqlite" if settings.DATABASE_URL.startswith("sqlite") else "postgresql",
    }


@app.get("/health/ai")
async def health_custom_ai():
    return await check_custom_ai_health()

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
app.include_router(ai_platform.router, prefix=settings.API_V1_STR)
app.include_router(logs.router, prefix=settings.API_V1_STR)
app.include_router(sessions.router, prefix=settings.API_V1_STR)

app.mount("/uploads", StaticFiles(directory=settings.UPLOAD_DIR), name="uploads")


@app.get("/")
def root():
    return {
        "name": settings.PROJECT_NAME,
        "version": settings.VERSION,
        "status": "running",
        "docs": "/api/docs",
    }
