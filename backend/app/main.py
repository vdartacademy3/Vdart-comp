import asyncio
from datetime import datetime, timedelta
import hashlib
import ipaddress
import os
import re
import threading
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import settings
from .database import engine, Base, SessionLocal
from .logging_config import logger
from .migrations import run_migrations
from .models.api_management import APIIdempotencyRecord
from .models.user import Employee, EmployeeRole
from .auth.security import decode_access_token, hash_password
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
    t_init = time.perf_counter()
    init_db()
    api_metrics_service.sync_rules_from_db(SessionLocal, force=True)
    init_ms = (time.perf_counter() - t_init) * 1000.0
    api_metrics_service.record_startup_timing(init_db_ms=init_ms)
    logger.info("VCamp Backend initialized (data_dir=%s, init_db_ms=%.1f)", settings.DATA_DIR, init_ms)
    yield
    api_metrics_service.flush_logs_to_db(force=True)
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


def _std_error_payload(
    *,
    detail,
    error_code: str,
    status_code: int,
    request: Request,
) -> dict:
    req_id = getattr(getattr(request, "state", None), "request_id", None) or uuid.uuid4().hex[:12]
    return {
        "detail": detail,
        "error_code": error_code,
        "status_code": status_code,
        "request_id": req_id,
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }


@app.exception_handler(StarletteHTTPException)
async def custom_http_exception_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content=_std_error_payload(
            detail=exc.detail,
            error_code=f"HTTP_{exc.status_code}",
            status_code=exc.status_code,
            request=request,
        ),
        headers=getattr(exc, "headers", None) or {},
    )


@app.exception_handler(RequestValidationError)
async def custom_validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content=_std_error_payload(
            detail=exc.errors(),
            error_code="VALIDATION_ERROR",
            status_code=422,
            request=request,
        ),
    )


@app.exception_handler(SQLAlchemyError)
async def custom_db_exception_handler(request: Request, exc: SQLAlchemyError):
    logger.exception("Database error on %s %s: %s", request.method, request.url.path, exc)
    return JSONResponse(
        status_code=503,
        content=_std_error_payload(
            detail="Database service temporarily unavailable",
            error_code="DATABASE_ERROR",
            status_code=503,
            request=request,
        ),
    )


def _extract_identity_and_ip(request: Request) -> tuple[str, int | None, str | None]:
    direct_ip = request.client.host[:64] if (request.client and request.client.host) else "unknown"
    client_ip = direct_ip
    if os.getenv("VCAMP_TRUST_PROXY_HEADERS", "0") == "1":
        trusted_proxies = {
            p.strip()
            for p in os.getenv("VCAMP_TRUSTED_PROXY_IPS", "127.0.0.1,::1").split(",")
            if p.strip()
        }
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff and direct_ip in trusted_proxies:
            candidate = xff.split(",")[0].strip()[:64]
            try:
                client_ip = str(ipaddress.ip_address(candidate))
            except ValueError:
                client_ip = direct_ip
    auth_hdr = request.headers.get("authorization", "")
    emp_id: int | None = None
    role: str | None = None
    if auth_hdr.startswith("Bearer ") and len(auth_hdr) > 16:
        claims = decode_access_token(auth_hdr[7:].strip())
        if claims:
            try:
                emp_id = int(claims.get("sub")) if claims.get("sub") is not None else None
            except (TypeError, ValueError):
                emp_id = None
            raw_role = claims.get("role")
            role = str(raw_role) if raw_role else None
    return client_ip, emp_id, role


@app.middleware("http")
async def security_and_request_logging_middleware(request: Request, call_next):
    raw_request_id = request.headers.get("X-Request-ID") or ""
    sanitized_rid = re.sub(r"[^A-Za-z0-9._-]", "", raw_request_id)[:64]
    request_id = sanitized_rid or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    path = request.url.path
    method = request.method.upper()

    client_ip, actor_emp_id, actor_role = _extract_identity_and_ip(request)
    rl_headers: dict[str, str] = {}
    raw_idem_key = request.headers.get("Idempotency-Key")
    if raw_idem_key is not None and (
        len(raw_idem_key) > 128 or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_idem_key)
    ):
        return JSONResponse(
            status_code=400,
            content=_std_error_payload(
                detail="Malformed Idempotency-Key header.",
                error_code="INVALID_HEADER",
                status_code=400,
                request=request,
            ),
            headers={"X-Request-ID": request_id},
        )
    idem_key = (raw_idem_key or "").strip()[:128]
    idem_scope_hash: str | None = None
    idem_req_hash: str | None = None

    if path.startswith("/api/") and method != "OPTIONS":
        max_bytes = (
            settings.MAX_UPLOAD_SIZE_BYTES
            if "/upload" in path
            else api_metrics_service.max_request_body_bytes
        )
        content_len_hdr = request.headers.get("content-length")
        if content_len_hdr:
            try:
                if int(content_len_hdr) > max_bytes:
                    return JSONResponse(
                        status_code=413,
                        content=_std_error_payload(
                            detail=f"Request payload exceeds maximum limit of {max_bytes} bytes.",
                            error_code="PAYLOAD_TOO_LARGE",
                            status_code=413,
                            request=request,
                        ),
                        headers={"X-Request-ID": request_id},
                    )
            except ValueError:
                pass

        api_metrics_service.sync_rules_from_db(SessionLocal)
        allowed, rl_headers, violation = api_metrics_service.evaluate_request_limits(
            method=method,
            path=path,
            client_ip=client_ip,
            employee_id=actor_emp_id,
            role=actor_role,
        )
        if not allowed and violation is not None:
            api_metrics_service.begin_request()
            api_metrics_service.end_request(
                method=method,
                path=path,
                status_code=429,
                duration_ms=0.5,
                request_id=request_id,
            )
            api_metrics_service.record_rate_limit_event(
                request_id=request_id,
                scope_type=violation["scope_type"],
                scope_key=violation["scope_key"],
                tier=violation["tier"],
                method=method,
                path=path,
                client_ip=client_ip,
                employee_id=actor_emp_id,
                role=actor_role,
                limit_value=violation["limit_value"],
                window_seconds=violation["window_seconds"],
                retry_after_seconds=violation["retry_after_seconds"],
            )
            api_metrics_service.enqueue_request_log(
                request_id=request_id,
                method=method,
                path=path,
                status_code=429,
                duration_ms=0.5,
                client_ip=client_ip,
                employee_id=actor_emp_id,
                role=actor_role,
                rate_limited=True,
                error_code="RATE_LIMIT_EXCEEDED",
            )
            return JSONResponse(
                status_code=429,
                content={
                    "detail": "Rate limit exceeded; please retry shortly.",
                    "error_code": "RATE_LIMIT_EXCEEDED",
                    "status_code": 429,
                    "scope": violation["scope_type"],
                    "tier": violation["tier"],
                    "limit": violation["limit_value"],
                    "window_seconds": violation["window_seconds"],
                    "retry_after_seconds": violation["retry_after_seconds"],
                    "request_id": request_id,
                    "timestamp": datetime.utcnow().isoformat() + "Z",
                },
                headers={"X-Request-ID": request_id, **rl_headers},
            )

        if method in ("POST", "PUT", "PATCH") and "/upload" not in path:
            body_bytes = await request.body()
            if len(body_bytes) > max_bytes:
                return JSONResponse(
                    status_code=413,
                    content=_std_error_payload(
                        detail=f"Request payload exceeds maximum limit of {max_bytes} bytes.",
                        error_code="PAYLOAD_TOO_LARGE",
                        status_code=413,
                        request=request,
                    ),
                    headers={"X-Request-ID": request_id, **rl_headers},
                )
            if idem_key:
                actor_scope = f"u:{actor_emp_id}" if actor_emp_id is not None else f"ip:{client_ip}"
                idem_scope_hash = hashlib.sha256(f"{actor_scope}:{method}:{path}".encode("utf-8")).hexdigest()
                idem_req_hash = hashlib.sha256(body_bytes).hexdigest()
                db = SessionLocal()
                try:
                    rec = (
                        db.query(APIIdempotencyRecord)
                        .filter(
                            APIIdempotencyRecord.scope_hash == idem_scope_hash,
                            APIIdempotencyRecord.idempotency_key == idem_key,
                            APIIdempotencyRecord.expires_at > datetime.utcnow(),
                        )
                        .first()
                    )
                    if rec is not None:
                        if rec.request_hash != idem_req_hash:
                            return JSONResponse(
                                status_code=409,
                                content=_std_error_payload(
                                    detail="Idempotency-Key was already used with a different request payload.",
                                    error_code="IDEMPOTENCY_KEY_CONFLICT",
                                    status_code=409,
                                    request=request,
                                ),
                                headers={"X-Request-ID": request_id, **rl_headers},
                            )
                        return Response(
                            content=rec.response_body,
                            status_code=rec.status_code,
                            media_type=rec.content_type or "application/json",
                            headers={
                                "X-Request-ID": request_id,
                                "X-Idempotency-Key": idem_key,
                                "X-Idempotency-Replayed": "true",
                                **rl_headers,
                            },
                        )
                finally:
                    db.close()

    start = time.monotonic()
    api_metrics_service.begin_request()
    try:
        response = await asyncio.wait_for(
            call_next(request),
            timeout=max(0.2, float(api_metrics_service.request_timeout_seconds)),
        )
    except asyncio.TimeoutError:
        elapsed_ms = round((time.monotonic() - start) * 1000.0, 2)
        api_metrics_service.end_request(
            method=method,
            path=path,
            status_code=504,
            duration_ms=elapsed_ms,
            request_id=request_id,
        )
        if path.startswith("/api/"):
            api_metrics_service.enqueue_request_log(
                request_id=request_id,
                method=method,
                path=path,
                status_code=504,
                duration_ms=elapsed_ms,
                client_ip=client_ip,
                employee_id=actor_emp_id,
                role=actor_role,
                error_code="REQUEST_TIMEOUT",
            )
        logger.warning("Request timeout request_id=%s method=%s path=%s elapsed_ms=%s", request_id, method, path, elapsed_ms)
        return JSONResponse(
            status_code=504,
            content=_std_error_payload(
                detail="Request processing exceeded configured timeout limit.",
                error_code="REQUEST_TIMEOUT",
                status_code=504,
                request=request,
            ),
            headers={"X-Request-ID": request_id, **rl_headers},
        )
    except asyncio.CancelledError:
        elapsed_ms = round((time.monotonic() - start) * 1000.0, 2)
        api_metrics_service.end_request(
            method=method,
            path=path,
            status_code=499,
            duration_ms=elapsed_ms,
            request_id=request_id,
        )
        if path.startswith("/api/"):
            api_metrics_service.enqueue_request_log(
                request_id=request_id,
                method=method,
                path=path,
                status_code=499,
                duration_ms=elapsed_ms,
                client_ip=client_ip,
                employee_id=actor_emp_id,
                role=actor_role,
                error_code="CLIENT_CANCELLED",
            )
        logger.info("Client disconnected/cancelled request_id=%s method=%s path=%s", request_id, method, path)
        raise
    except Exception as exc:
        if isinstance(exc, RuntimeError) and str(exc) == "No response returned.":
            elapsed_ms = round((time.monotonic() - start) * 1000.0, 2)
            api_metrics_service.end_request(
                method=method,
                path=path,
                status_code=499,
                duration_ms=elapsed_ms,
                request_id=request_id,
            )
            if path.startswith("/api/"):
                api_metrics_service.enqueue_request_log(
                    request_id=request_id,
                    method=method,
                    path=path,
                    status_code=499,
                    duration_ms=elapsed_ms,
                    client_ip=client_ip,
                    employee_id=actor_emp_id,
                    role=actor_role,
                    error_code="CLIENT_CANCELLED",
                )
            logger.info("Client disconnected/no response request_id=%s method=%s path=%s", request_id, method, path)
            return Response(status_code=499, headers={"X-Request-ID": request_id, **rl_headers})
        elapsed_ms = round((time.monotonic() - start) * 1000.0, 2)
        api_metrics_service.end_request(
            method=method,
            path=path,
            status_code=500,
            duration_ms=elapsed_ms,
            request_id=request_id,
        )
        if path.startswith("/api/"):
            api_metrics_service.enqueue_request_log(
                request_id=request_id,
                method=method,
                path=path,
                status_code=500,
                duration_ms=elapsed_ms,
                client_ip=client_ip,
                employee_id=actor_emp_id,
                role=actor_role,
                error_code="INTERNAL_ERROR",
            )
        logger.exception("Unhandled error request_id=%s path=%s: %s", request_id, path, exc)
        return JSONResponse(
            status_code=500,
            content=_std_error_payload(
                detail="Internal server error",
                error_code="INTERNAL_ERROR",
                status_code=500,
                request=request,
            ),
            headers={"X-Request-ID": request_id, **rl_headers},
        )

    if idem_key and idem_scope_hash and idem_req_hash and response.status_code < 500:
        resp_body = b""
        async for chunk in response.body_iterator:
            resp_body += chunk
        if len(resp_body) <= 512 * 1024:
            db = SessionLocal()
            try:
                ttl_hrs = max(1, int(settings.IDEMPOTENCY_TTL_HOURS))
                db.add(
                    APIIdempotencyRecord(
                        idempotency_key=idem_key,
                        scope_hash=idem_scope_hash,
                        request_hash=idem_req_hash,
                        status_code=response.status_code,
                        content_type=response.media_type or "application/json",
                        response_body=resp_body.decode("utf-8", errors="replace"),
                        expires_at=datetime.utcnow() + timedelta(hours=ttl_hrs),
                    )
                )
                db.commit()
            except IntegrityError:
                db.rollback()
            except Exception:
                db.rollback()
            finally:
                db.close()
        new_resp = Response(
            content=resp_body,
            status_code=response.status_code,
            headers=dict(response.headers),
            media_type=response.media_type,
        )
        new_resp.headers["X-Idempotency-Key"] = idem_key
        new_resp.headers["X-Idempotency-Replayed"] = "false"
        response = new_resp

    elapsed_ms = round((time.monotonic() - start) * 1000.0, 2)
    api_metrics_service.end_request(
        method=method,
        path=path,
        status_code=response.status_code,
        duration_ms=elapsed_ms,
        request_id=request_id,
    )
    if path.startswith("/api/") and method != "OPTIONS":
        api_metrics_service.enqueue_request_log(
            request_id=request_id,
            method=method,
            path=path,
            status_code=response.status_code,
            duration_ms=elapsed_ms,
            client_ip=client_ip,
            employee_id=actor_emp_id,
            role=actor_role,
            error_code=f"HTTP_{response.status_code}" if response.status_code >= 400 else None,
        )
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Response-Time-Ms"] = str(elapsed_ms)
    response.headers["X-Worker-PID"] = str(os.getpid())
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    for hk, hv in rl_headers.items():
        response.headers[hk] = hv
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


# Register CORSMiddleware LAST so it sits outermost in Starlette's stack and attaches
# CORS headers even to middleware-generated 413/429/500/504 JSON responses.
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
    allow_headers=["Authorization", "Content-Type", "X-Request-ID", "Idempotency-Key"],
    expose_headers=[
        "X-Request-ID",
        "X-Response-Time-Ms",
        "X-RateLimit-Limit",
        "X-RateLimit-Remaining",
        "X-RateLimit-Reset",
        "X-RateLimit-Scope",
        "X-RateLimit-Algorithm",
        "Retry-After",
        "X-Idempotency-Key",
        "X-Idempotency-Replayed",
    ],
)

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
