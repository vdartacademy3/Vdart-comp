"""
Centralized Telemetry, Packet Metadata Logging, Employee Activity Tracking,
System Error Persistence & Retention Service.

Writes asynchronously through a bounded background batch writer so API responses
stay non-blocking while critical audit/error records are safely persisted.
"""
from datetime import datetime, timedelta
import json
import queue
import threading
from typing import Any, Dict, List, Optional, Tuple
import uuid
from fastapi import Request
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..config import settings
from ..database import SessionLocal
from ..logging_config import get_request_context, logger, redact_text, sanitize_metadata
from ..models.telemetry import APIRequestLog, EmployeeActivityLog, SystemErrorLog
from ..models.user import EmployeeSession

_SKIP_AUTO_ACTIVITY_PREFIXES = (
    "/health",
    "/api/system/health",
    "/api/system/performance",
    "/api/system/cluster-status",
    "/api/logs/",
    "/api/ai/health",
    "/api/ai/resources",
    "/api/ai/downloads/",
)


def detect_client_type(request: Request) -> str:
    explicit = (request.headers.get("X-VCamp-Client") or "").strip().lower()
    if explicit in ("desktop", "dashboard", "api"):
        return explicit
    origin = (request.headers.get("Origin") or "").strip().lower()
    ua = (request.headers.get("User-Agent") or "").strip().lower()
    if (
        "app://vcamp" in origin
        or "tauri://" in origin
        or ":1420" in origin
        or "electron" in ua
        or bool(request.headers.get("X-VCamp-Device"))
    ):
        return "desktop"
    if origin or "mozilla/" in ua or "chrome/" in ua or "edg/" in ua or "safari/" in ua:
        return "dashboard"
    return "api"


def resolve_module_name(path: str) -> str:
    norm = (path or "/").strip().lower()
    if norm.startswith("/api/auth"):
        return "auth"
    if norm.startswith("/api/sessions"):
        return "sessions"
    if norm.startswith("/api/logs"):
        return "logs"
    if norm.startswith("/api/ai"):
        return "ai_console"
    if norm.startswith("/api/attendance"):
        return "attendance"
    if norm.startswith("/api/employees"):
        return "employees"
    if norm.startswith("/api/hr"):
        return "hr"
    if norm.startswith("/api/companion"):
        return "companion"
    if norm.startswith("/api/conversations"):
        return "conversations"
    if norm.startswith("/api/sentiment"):
        return "sentiment"
    if norm.startswith("/api/questions"):
        return "questions"
    if norm.startswith("/api/reminders"):
        return "reminders"
    if norm.startswith("/api/evaluation"):
        return "evaluation"
    if norm.startswith("/api/system"):
        return "system"
    return "core"


def classify_processing_status(status_code: int) -> str:
    if status_code == 429:
        return "rate_limited"
    if 200 <= status_code < 400:
        return "success"
    if 400 <= status_code < 500:
        return "client_error"
    return "server_error"


def classify_error_category(status_code: int, exc: Optional[BaseException] = None) -> Optional[str]:
    if status_code < 400 and exc is None:
        return None
    if exc is not None:
        exc_name = type(exc).__name__.lower()
        exc_mod = (getattr(type(exc), "__module__", "") or "").lower()
        if "sqlalchemy" in exc_mod or "sqlite" in exc_mod or "psycopg" in exc_mod or "sqlalchemy" in exc_name or "sqlite" in exc_name:
            return "database_error"
        if any(k in exc_mod for k in ("torch", "transformers", "onnx")) or any(k in exc_name for k in ("torch", "transform", "onnx", "cuda")):
            return "ai_runtime_error"
        return "unhandled_exception"
    if status_code == 401:
        return "authentication_error"
    if status_code == 403:
        return "authorization_error"
    if status_code == 404:
        return "not_found"
    if status_code in (400, 422):
        return "validation_error"
    if status_code == 413:
        return "payload_too_large"
    if status_code == 429:
        return "rate_limit_exceeded"
    if 400 <= status_code < 500:
        return "client_error"
    return "server_error"


def classify_route_activity(
    method: str, path: str, status_code: int, user_id: Optional[int], user_role: Optional[str]
) -> Optional[Tuple[str, str, str, str]]:
    """
    Map an HTTP operation into (activity_type, activity_category, action_status, summary),
    or None if handled by explicit service hooks or excluded to avoid high-frequency polling noise.
    """
    norm = (path or "/").rstrip("/") or "/"
    upper_method = method.upper()

    # Always record authorization/authentication denials across all endpoints
    if status_code == 401 and norm != "/api/auth/login":
        return ("FAILED_AUTHENTICATION", "security", "failed", f"Unauthorized {upper_method} {norm}")
    if status_code == 403 and norm != "/api/auth/login":
        return ("PERMISSION_DENIED", "security", "denied", f"Access denied on {upper_method} {norm}")

    # Dedicated auth & session routers write explicit, richer events with reason/duration
    if norm in ("/api/auth/login", "/api/auth/logout", "/api/auth/register", "/api/auth/reset-password"):
        return None
    if norm.startswith("/api/sessions") and norm.endswith("/revoke"):
        return None
    if any(norm.startswith(prefix.rstrip("/")) for prefix in _SKIP_AUTO_ACTIVITY_PREFIXES):
        return None

    module = resolve_module_name(norm)
    action_status = "denied" if status_code == 403 else ("success" if status_code < 400 else "failed")

    if norm.startswith("/api/ai/"):
        if norm.endswith("/load"):
            return ("MODEL_LOAD", "ai_console", action_status, f"AI model load ({norm})")
        if norm.endswith("/unload"):
            return ("MODEL_UNLOAD", "ai_console", action_status, f"AI model unload ({norm})")
        if norm.startswith("/api/ai/inference"):
            return ("MODEL_INFERENCE", "ai_console", action_status, f"AI inference execution ({norm})")
        if "/download" in norm:
            return ("MODEL_DOWNLOAD", "ai_console", action_status, f"AI model download operation ({norm})")
        if upper_method != "GET":
            return ("AI_CONSOLE_OPERATION", "ai_console", action_status, f"AI Console {upper_method} {norm}")
        return ("AI_CONSOLE_VIEW", "ai_console", action_status, f"AI Console read {norm}")

    if norm.startswith("/api/attendance"):
        if upper_method != "GET":
            return ("ATTENDANCE_OPERATION", "attendance", action_status, f"Attendance {upper_method} {norm}")
        if "/hr/" in norm:
            return ("HR_DASHBOARD_ACCESS", "dashboard", action_status, f"HR attendance view {norm}")
        return None

    if norm.startswith("/api/employees") or norm.startswith("/api/companion"):
        if upper_method in ("PUT", "PATCH", "POST") and norm != "/api/employees":
            return ("PROFILE_UPDATE", "profile", action_status, f"Profile/companion update {norm}")
        if user_role in ("ADMIN", "SUPER_ADMIN", "HR") and upper_method != "GET":
            return ("ADMIN_OPERATION", "admin", action_status, f"Employee management {upper_method} {norm}")
        return None

    if norm.startswith("/api/hr") or norm.startswith("/api/system"):
        if upper_method != "GET":
            return ("ADMIN_OPERATION", "admin", action_status, f"Admin/HR {upper_method} {norm}")
        return ("DASHBOARD_ACCESS", "dashboard", action_status, f"Admin/HR dashboard view {norm}")

    if norm.startswith("/api/conversations") and upper_method == "POST":
        return ("COMPANION_CONVERSATION", "companion", action_status, f"Companion message exchange ({norm})")

    if upper_method != "GET" and user_id is not None:
        return (f"{module.upper()}_OPERATION", module, action_status, f"{upper_method} {norm}")

    return None


class TelemetryPersistenceService:
    """
    Thread-safe queued persistence engine for API request logs, employee activity,
    and system error logs with micro-batching and guaranteed critical fallback.
    """

    def __init__(self) -> None:
        self._queue: queue.Queue = queue.Queue(maxsize=max(500, settings.LOG_QUEUE_MAX_SIZE))
        self._stop_event = threading.Event()
        self._flush_event = threading.Event()
        self._worker_lock = threading.Lock()
        self._worker: Optional[threading.Thread] = None
        self._pending_lock = threading.Lock()
        self._flushed_cond = threading.Condition(self._pending_lock)
        self._in_flight_batches = 0

    def start(self) -> None:
        with self._worker_lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._stop_event.clear()
            self._worker = threading.Thread(
                target=self._run_loop,
                name="vcamp-telemetry-writer",
                daemon=True,
            )
            self._worker.start()

    def stop(self, timeout: float = 3.0) -> None:
        self.flush(timeout=timeout)
        self._stop_event.set()
        self._flush_event.set()
        with self._worker_lock:
            worker = self._worker
            self._worker = None
        if worker and worker.is_alive():
            worker.join(timeout=timeout)

    def _ensure_started(self) -> None:
        if settings.LOG_QUEUE_ENABLED and (self._worker is None or not self._worker.is_alive()):
            self.start()

    def enqueue_or_write(self, record_obj: Any, *, critical: bool = False) -> None:
        if not settings.LOG_QUEUE_ENABLED:
            self._write_batch([record_obj])
            return
        self._ensure_started()
        try:
            self._queue.put_nowait(record_obj)
            if critical:
                self._flush_event.set()
        except queue.Full:
            # Never silently discard critical audit or error events
            if critical:
                self._write_batch([record_obj])
            else:
                logger.warning("Telemetry queue full; writing batch synchronously for backpressure relief")
                self._write_batch([record_obj])

    def flush(self, timeout: float = 2.0) -> None:
        if not settings.LOG_QUEUE_ENABLED:
            return
        if self._worker is None or not self._worker.is_alive():
            items = self._drain_now(limit=5000)
            if items:
                self._write_batch(items)
            return
        deadline = threading.Event()
        import time

        end = time.monotonic() + timeout
        self._flush_event.set()
        with self._flushed_cond:
            while (not self._queue.empty() or self._in_flight_batches > 0) and time.monotonic() < end:
                self._flush_event.set()
                self._flushed_cond.wait(timeout=0.05)

    def _drain_now(self, limit: int = 100) -> List[Any]:
        items: List[Any] = []
        while len(items) < limit:
            try:
                items.append(self._queue.get_nowait())
            except queue.Empty:
                break
        return items

    def _run_loop(self) -> None:
        while not self._stop_event.is_set() or not self._queue.empty():
            self._flush_event.wait(timeout=0.15)
            self._flush_event.clear()
            while True:
                with self._flushed_cond:
                    batch = self._drain_now(limit=100)
                    if not batch:
                        self._flushed_cond.notify_all()
                        break
                    self._in_flight_batches += 1
                try:
                    self._write_batch(batch)
                finally:
                    for _ in batch:
                        try:
                            self._queue.task_done()
                        except ValueError:
                            pass
                    with self._flushed_cond:
                        self._in_flight_batches = max(0, self._in_flight_batches - 1)
                        if self._queue.empty() and self._in_flight_batches == 0:
                            self._flushed_cond.notify_all()

    @staticmethod
    def _write_batch(records: List[Any]) -> None:
        if not records:
            return
        db = SessionLocal()
        try:
            db.add_all(records)
            db.commit()
        except Exception as exc:
            db.rollback()
            logger.warning("Telemetry batch write failed (%s): %s", type(exc).__name__, redact_text(str(exc), 240))
            # Retry critical error/activity items one-by-one so one bad row doesn't drop others
            for item in records:
                single_db = SessionLocal()
                try:
                    single_db.add(item)
                    single_db.commit()
                except Exception:
                    single_db.rollback()
                finally:
                    single_db.close()
        finally:
            db.close()

    def record_request(
        self,
        *,
        request_id: str,
        http_method: str,
        endpoint: str,
        status_code: int,
        duration_ms: float,
        request_timestamp: datetime,
        response_timestamp: datetime,
        user_id: Optional[int] = None,
        session_uuid: Optional[str] = None,
        client_type: str = "api",
        ip_address: str = "127.0.0.1",
        user_agent: Optional[str] = None,
        exc: Optional[BaseException] = None,
    ) -> None:
        module_name = resolve_module_name(endpoint)
        processing_status = classify_processing_status(status_code)
        error_category = classify_error_category(status_code, exc=exc)
        safe_ua = redact_text(user_agent, max_len=290) if user_agent else None

        row = APIRequestLog(
            request_id=request_id[:64],
            user_id=user_id,
            session_uuid=session_uuid[:64] if session_uuid else None,
            http_method=http_method[:12],
            endpoint=endpoint[:255],
            module_name=module_name,
            status_code=status_code,
            processing_status=processing_status,
            error_category=error_category,
            client_type=client_type[:24],
            ip_address=(ip_address or "127.0.0.1")[:64],
            user_agent=safe_ua,
            request_timestamp=request_timestamp,
            response_timestamp=response_timestamp,
            duration_ms=round(float(duration_ms), 2),
            created_at=response_timestamp,
        )
        self.enqueue_or_write(row, critical=status_code >= 500)

    def record_activity(
        self,
        *,
        activity_type: str,
        module_name: str,
        action_status: str = "success",
        activity_category: str = "general",
        user_id: Optional[int] = None,
        user_role: Optional[str] = None,
        source_app: Optional[str] = None,
        request_id: Optional[str] = None,
        session_uuid: Optional[str] = None,
        summary: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        critical: bool = False,
    ) -> str:
        ctx = get_request_context()
        act_uuid = uuid.uuid4().hex
        safe_meta = json.dumps(sanitize_metadata(metadata)) if metadata else None
        row = EmployeeActivityLog(
            activity_uuid=act_uuid,
            user_id=user_id if user_id is not None else ctx.get("user_id"),
            user_role=(user_role or ctx.get("user_role") or None),
            activity_type=activity_type[:64],
            activity_category=activity_category[:32],
            module_name=module_name[:64],
            source_app=(source_app or ctx.get("client_type") or "api")[:24],
            action_status=action_status[:24],
            request_id=(request_id or ctx.get("request_id") or None),
            session_uuid=(session_uuid or ctx.get("session_uuid") or None),
            summary=redact_text(summary, max_len=250) if summary else None,
            metadata_json=safe_meta,
            created_at=datetime.utcnow(),
        )
        self.enqueue_or_write(row, critical=critical or action_status in ("denied", "failed"))
        return act_uuid

    def record_error(
        self,
        *,
        request_id: Optional[str],
        module_name: str,
        endpoint: Optional[str],
        http_method: Optional[str],
        http_status: int,
        error_category: str,
        error_message: str,
        detail_summary: Optional[str] = None,
        user_id: Optional[int] = None,
        client_type: str = "api",
    ) -> str:
        err_uuid = uuid.uuid4().hex
        row = SystemErrorLog(
            error_uuid=err_uuid,
            request_id=request_id[:64] if request_id else None,
            user_id=user_id,
            module_name=module_name[:64],
            endpoint=endpoint[:255] if endpoint else None,
            http_method=http_method[:12] if http_method else None,
            http_status=int(http_status),
            error_category=error_category[:64],
            error_message=redact_text(error_message, max_len=490),
            detail_summary=redact_text(detail_summary, max_len=1800) if detail_summary else None,
            client_type=client_type[:24],
            status="open",
            created_at=datetime.utcnow(),
        )
        self.enqueue_or_write(row, critical=True)
        return err_uuid

    def purge_expired_logs(
        self,
        db: Session,
        *,
        request_days: Optional[int] = None,
        activity_days: Optional[int] = None,
        error_days: Optional[int] = None,
        session_days: Optional[int] = None,
        include_open_errors: bool = False,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        now = datetime.utcnow()
        req_cut = now - timedelta(days=max(1, request_days if request_days is not None else settings.LOG_RETENTION_DAYS))
        act_cut = now - timedelta(days=max(1, activity_days if activity_days is not None else settings.LOG_RETENTION_DAYS))
        err_cut = now - timedelta(days=max(1, error_days if error_days is not None else settings.ERROR_LOG_RETENTION_DAYS))
        sess_cut = now - timedelta(days=max(1, session_days if session_days is not None else settings.SESSION_RETENTION_DAYS))

        req_q = db.query(APIRequestLog).filter(APIRequestLog.created_at < req_cut)
        act_q = db.query(EmployeeActivityLog).filter(EmployeeActivityLog.created_at < act_cut)
        err_q = db.query(SystemErrorLog).filter(SystemErrorLog.created_at < err_cut)
        if not include_open_errors:
            err_q = err_q.filter(SystemErrorLog.status != "open")
        sess_q = db.query(EmployeeSession).filter(
            EmployeeSession.created_at < sess_cut,
            (EmployeeSession.is_revoked == True) | (EmployeeSession.expires_at < now),
        )

        if dry_run:
            return {
                "dry_run": True,
                "would_delete": {
                    "api_request_logs": int(req_q.count()),
                    "employee_activity_logs": int(act_q.count()),
                    "system_error_logs": int(err_q.count()),
                    "expired_sessions": int(sess_q.count()),
                },
                "cutoffs": {
                    "requests_before": req_cut.isoformat(),
                    "activities_before": act_cut.isoformat(),
                    "errors_before": err_cut.isoformat(),
                    "sessions_before": sess_cut.isoformat(),
                },
            }

        deleted_req = req_q.delete(synchronize_session=False)
        deleted_act = act_q.delete(synchronize_session=False)
        deleted_err = err_q.delete(synchronize_session=False)
        deleted_sess = sess_q.delete(synchronize_session=False)
        db.commit()

        return {
            "dry_run": False,
            "deleted": {
                "api_request_logs": int(deleted_req or 0),
                "employee_activity_logs": int(deleted_act or 0),
                "system_error_logs": int(deleted_err or 0),
                "expired_sessions": int(deleted_sess or 0),
            },
            "cutoffs": {
                "requests_before": req_cut.isoformat(),
                "activities_before": act_cut.isoformat(),
                "errors_before": err_cut.isoformat(),
                "sessions_before": sess_cut.isoformat(),
            },
        }


telemetry_service = TelemetryPersistenceService()
