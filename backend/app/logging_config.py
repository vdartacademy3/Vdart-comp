import contextvars
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
import re
from typing import Any, Dict, Optional
import uuid

from .config import settings

# Mutable per-request dict stored in ContextVar so updates made inside FastAPI sync threadpool
# routes and dependencies remain visible to the outer async HTTP middleware and background helpers.
_request_ctx_var: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    "vcamp_request_ctx", default=None
)

_SENSITIVE_PATTERNS = [
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\-_\.=]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(gsk_[A-Za-z0-9]{8,})", re.IGNORECASE), "[REDACTED_API_KEY]"),
    (re.compile(r"(hf_[A-Za-z0-9]{8,})", re.IGNORECASE), "[REDACTED_HF_TOKEN]"),
    (re.compile(r"(sk-[A-Za-z0-9\-_]{8,})", re.IGNORECASE), "[REDACTED_API_KEY]"),
    (re.compile(r"(enc:v1:[A-Za-z0-9\-_=]+)", re.IGNORECASE), "[REDACTED_SECRET]"),
    (
        re.compile(
            r"""(["'](?:password|current_password|new_password|hashed_password|api_key|hf_token|token|access_token|refresh_token|secret|authorization)["']\s*:\s*["'])[^"']*(["'])""",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]\2",
    ),
    (
        re.compile(
            r"((?:password|current_password|new_password|api_key|hf_token|access_token|secret)\s*=\s*)([^\s,&]+)",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
]

_SENSITIVE_KEYS = {
    "password",
    "current_password",
    "new_password",
    "hashed_password",
    "token",
    "access_token",
    "refresh_token",
    "api_key",
    "hf_token",
    "secret",
    "jwt_secret",
    "authorization",
    "cookie",
    "set-cookie",
    "prompt",
    "prompts",
    "message_text",
    "raw_input",
    "conversation_text",
}


def redact_text(value: Optional[str], max_len: int = 500) -> str:
    text = str(value or "")
    for pattern, replacement in _SENSITIVE_PATTERNS:
        text = pattern.sub(replacement, text)
    if len(text) > max_len:
        return text[: max_len - 3] + "..."
    return text


def sanitize_metadata(data: Any, depth: int = 0) -> Any:
    """Recursively mask sensitive fields and bound string lengths before persisting metadata."""
    if depth > 4:
        return "[TRUNCATED]"
    if isinstance(data, dict):
        cleaned: Dict[str, Any] = {}
        for idx, (k, v) in enumerate(data.items()):
            if idx >= 30:
                cleaned["_truncated_keys"] = len(data) - 30
                break
            key_str = str(k)
            if key_str.lower() in _SENSITIVE_KEYS:
                cleaned[key_str] = "[REDACTED]"
            else:
                cleaned[key_str] = sanitize_metadata(v, depth + 1)
        return cleaned
    if isinstance(data, (list, tuple)):
        return [sanitize_metadata(item, depth + 1) for item in list(data)[:20]]
    if isinstance(data, str):
        return redact_text(data, max_len=240)
    if isinstance(data, (int, float, bool)) or data is None:
        return data
    return redact_text(str(data), max_len=160)


def set_request_context(
    *,
    request_id: Optional[str],
    user_id: Optional[int] = None,
    user_role: Optional[str] = None,
    session_uuid: Optional[str] = None,
    client_type: Optional[str] = None,
) -> contextvars.Token:
    ctx_dict: Dict[str, Any] = {
        "request_id": request_id,
        "user_id": user_id,
        "user_role": user_role,
        "session_uuid": session_uuid,
        "client_type": client_type,
    }
    return _request_ctx_var.set(ctx_dict)


def update_request_user_context(
    *,
    user_id: Optional[int],
    user_role: Optional[str] = None,
    session_uuid: Optional[str] = None,
) -> None:
    ctx = _request_ctx_var.get()
    if ctx is None:
        return
    if user_id is not None:
        ctx["user_id"] = user_id
    if user_role is not None:
        ctx["user_role"] = user_role
    if session_uuid is not None:
        ctx["session_uuid"] = session_uuid


def reset_request_context(token: contextvars.Token) -> None:
    try:
        _request_ctx_var.reset(token)
    except Exception:
        pass


def get_request_context() -> Dict[str, Any]:
    ctx = _request_ctx_var.get()
    if ctx is None:
        return {
            "request_id": None,
            "user_id": None,
            "user_role": None,
            "session_uuid": None,
            "client_type": None,
        }
    return dict(ctx)


class RedactingFormatter(logging.Formatter):
    """Formats human-readable log records while redacting tokens, passwords, and API keys."""

    def format(self, record: logging.LogRecord) -> str:
        msg = super().format(record)
        return redact_text(msg, max_len=4000)


class StructuredJsonFormatter(logging.Formatter):
    """Formats log records as sanitized single-line JSON with active request correlation IDs."""

    def format(self, record: logging.LogRecord) -> str:
        ctx = get_request_context()
        payload: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage(), max_len=2000),
            "request_id": getattr(record, "request_id", None) or ctx.get("request_id"),
            "user_id": getattr(record, "user_id", None) if getattr(record, "user_id", None) is not None else ctx.get("user_id"),
            "user_role": getattr(record, "user_role", None) or ctx.get("user_role"),
            "session_uuid": getattr(record, "session_uuid", None) or ctx.get("session_uuid"),
            "client_type": getattr(record, "client_type", None) or ctx.get("client_type"),
        }
        event_data = getattr(record, "event_data", None)
        if isinstance(event_data, dict):
            payload["event"] = sanitize_metadata(event_data)
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info), max_len=1500)
        return json.dumps(payload, default=str)


def configure_logging() -> logging.Logger:
    log = logging.getLogger("vcamp")
    if log.handlers:
        return log

    log.setLevel(logging.INFO)
    fmt = RedactingFormatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")

    console = logging.StreamHandler()
    console.setFormatter(fmt)
    log.addHandler(console)

    log_file = settings.LOG_DIR / "vcamp_backend.log"
    file_handler = RotatingFileHandler(
        log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    log.addHandler(file_handler)

    if settings.LOG_JSON_ENABLED:
        json_file = settings.LOG_DIR / "vcamp_structured.jsonl"
        json_handler = RotatingFileHandler(
            json_file, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        json_handler.setFormatter(StructuredJsonFormatter())
        log.addHandler(json_handler)

    return log


logger = configure_logging()
