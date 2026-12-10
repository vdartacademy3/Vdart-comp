import os
import secrets
import sys
from pathlib import Path
from pydantic import BaseModel

BASE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def _load_dotenv() -> None:
    """Populate os.environ from .env in non-frozen source mode without overriding explicit env vars."""
    if getattr(sys, "frozen", False):
        return
    for candidate in (BASE_DIR / ".env", BASE_DIR.parent / ".env"):
        if not candidate.exists():
            continue
        try:
            for raw_line in candidate.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key:
                    os.environ.setdefault(key, val)
        except OSError:
            pass


_load_dotenv()


def _resolve_data_dir() -> Path:
    env_dir = os.getenv("VCAMP_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    is_frozen = bool(getattr(sys, "frozen", False))
    if os.name == "nt" and os.getenv("VCAMP_DESKTOP_PORTABLE", "") != "1":
        appdata = os.getenv("APPDATA")
        if appdata and (is_frozen or os.getenv("VCAMP_USE_LOCAL_DEV_DB", "1") != "1"):
            return Path(appdata) / "VDart Companion" / "data"
    return Path.home() / ".vcamp_data" if is_frozen else BASE_DIR


DATA_DIR = _resolve_data_dir()
DATA_DIR.mkdir(parents=True, exist_ok=True)


def _load_or_create_jwt_secret() -> str:
    env_secret = os.getenv("VCAMP_JWT_SECRET", "").strip()
    if env_secret:
        return env_secret
    secret_file = DATA_DIR / ".vcamp_jwt_secret"
    if secret_file.exists():
        stored = secret_file.read_text(encoding="utf-8").strip()
        if len(stored) >= 32:
            return stored
    generated = secrets.token_urlsafe(48)
    try:
        secret_file.write_text(generated, encoding="utf-8")
    except OSError:
        pass
    return generated


def _normalize_database_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://") and "+psycopg" not in url and "+asyncpg" not in url:
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def _resolve_cors_origins(env: str) -> list[str]:
    origins = [
        o.strip().rstrip("/")
        for o in os.getenv(
            "VCAMP_CORS_ORIGINS",
            "http://localhost:1420,http://127.0.0.1:1420,http://localhost:5173,http://127.0.0.1:5173,http://localhost:3000,app://vcamp,tauri://localhost,http://tauri.localhost,https://tauri.localhost"
            if env != "production"
            else "app://vcamp,tauri://localhost,https://tauri.localhost",
        ).split(",")
        if o.strip()
    ]
    frontend_url = os.getenv("FRONTEND_URL", "").strip().rstrip("/")
    if frontend_url and frontend_url not in origins:
        origins.append(frontend_url)
    return origins


class Settings(BaseModel):
    PROJECT_NAME: str = "VDart Companion (VCamp)"
    VERSION: str = "3.0.0"
    API_V1_STR: str = "/api"

    # Environment & Deployment Mode
    ENVIRONMENT: str = os.getenv("VCAMP_ENV", "development").strip().lower()
    DESKTOP_MODE: bool = (
        os.getenv("VCAMP_DESKTOP_MODE", "0") == "1"
        or os.getenv("VCAMP_ENV", "").strip().lower() == "desktop"
        or bool(getattr(sys, "frozen", False))
    )
    DEBUG: bool = os.getenv("VCAMP_DEBUG", "0") == "1"

    # Paths
    DATA_DIR: Path = DATA_DIR
    LOG_DIR: Path = DATA_DIR / "logs"
    BACKUP_DIR: Path = DATA_DIR / "backups"
    UPLOAD_DIR: Path = DATA_DIR / "uploads" / "companion_models"
    AI_STORAGE_DIR: Path = Path(
        os.getenv("VCAMP_AI_STORAGE_DIR", "").strip() or str(DATA_DIR / "ai_models")
    )
    MAX_UPLOAD_SIZE_BYTES: int = 50 * 1024 * 1024  # 50MB

    # Universal AI Model Platform Defaults & Resource Guardrails
    HF_TOKEN: str = os.getenv("HF_TOKEN", os.getenv("HUGGINGFACE_HUB_TOKEN", "")).strip()
    AI_MAX_MEMORY_RATIO: float = float(os.getenv("VCAMP_AI_MAX_MEMORY_RATIO", "0.95"))
    AI_MIN_FREE_RAM_MB: int = int(os.getenv("VCAMP_AI_MIN_FREE_RAM_MB", "256"))
    AI_MAX_LOADED_MODELS: int = int(os.getenv("VCAMP_AI_MAX_LOADED_MODELS", "3"))
    AI_MAX_CONCURRENT_DOWNLOADS: int = int(os.getenv("VCAMP_AI_MAX_CONCURRENT_DOWNLOADS", "2"))
    AI_MAX_INFERENCE_CONCURRENCY: int = int(os.getenv("VCAMP_AI_MAX_INFERENCE_CONCURRENCY", "4"))
    AI_INFERENCE_TIMEOUT_SEC: float = float(os.getenv("VCAMP_AI_INFERENCE_TIMEOUT_SEC", "60"))
    AI_ALLOW_TRUST_REMOTE_CODE: bool = os.getenv("VCAMP_AI_ALLOW_TRUST_REMOTE_CODE", "0") == "1"

    # Security & JWT (never hardcoded in source)
    JWT_SECRET_KEY: str = os.getenv("JWT_SECRET", "").strip() or _load_or_create_jwt_secret()
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("VCAMP_SESSION_EXPIRE_MINUTES", str(60 * 24)))

    # Session Management, Packet Data Logging & Retention Policies
    SESSION_MAX_CONCURRENT_PER_USER: int = int(os.getenv("VCAMP_SESSION_MAX_CONCURRENT", "10"))
    SESSION_ACTIVITY_UPDATE_INTERVAL_SEC: int = int(os.getenv("VCAMP_SESSION_ACTIVITY_INTERVAL_SEC", "60"))
    LOG_QUEUE_ENABLED: bool = os.getenv("VCAMP_LOG_QUEUE_ENABLED", "1") != "0"
    LOG_JSON_ENABLED: bool = os.getenv("VCAMP_LOG_JSON_ENABLED", "1") != "0"
    LOG_RETENTION_DAYS: int = int(os.getenv("VCAMP_LOG_RETENTION_DAYS", "90"))
    ERROR_LOG_RETENTION_DAYS: int = int(os.getenv("VCAMP_ERROR_LOG_RETENTION_DAYS", "180"))
    SESSION_RETENTION_DAYS: int = int(os.getenv("VCAMP_SESSION_RETENTION_DAYS", "90"))
    LOG_QUEUE_MAX_SIZE: int = int(os.getenv("VCAMP_LOG_QUEUE_MAX_SIZE", "10000"))

    # Database (PostgreSQL required in production; SQLite permitted only in development/tests)
    DATABASE_URL: str = _normalize_database_url(
        os.getenv(
            "DATABASE_URL",
            f"sqlite:///{(DATA_DIR / 'vcamp_enterprise.db').as_posix()}",
        )
    )

    # Custom AI Model Server Configuration (never hardcode keys)
    AI_PROVIDER: str = (
        "offline"
        if os.getenv("AI_PROVIDER", os.getenv("VCAMP_AI_PROVIDER", "custom")).strip().lower() == "offline"
        else "custom"
    )
    CUSTOM_AI_BASE_URL: str = os.getenv("CUSTOM_AI_BASE_URL", "http://54.253.20.59:8000").strip().rstrip("/")
    CUSTOM_AI_API_KEY: str = os.getenv("CUSTOM_AI_API_KEY", "").strip()
    CUSTOM_AI_MODEL: str = os.getenv("CUSTOM_AI_MODEL", "gemma3:1b").strip()
    CUSTOM_AI_CONNECT_TIMEOUT: float = float(os.getenv("CUSTOM_AI_CONNECT_TIMEOUT", "10"))
    CUSTOM_AI_TIMEOUT: float = float(os.getenv("CUSTOM_AI_TIMEOUT", "60"))
    CUSTOM_AI_MAX_RETRIES: int = int(os.getenv("CUSTOM_AI_MAX_RETRIES", "2"))
    CUSTOM_AI_MAX_CONCURRENCY: int = int(os.getenv("CUSTOM_AI_MAX_CONCURRENCY", "6"))
    CUSTOM_AI_PER_USER_CONCURRENCY: int = int(os.getenv("CUSTOM_AI_PER_USER_CONCURRENCY", "2"))
    # Legacy optional STT model label retained strictly for diagnostics
    STT_MODE: str = os.getenv("VCAMP_STT_MODE", "web_speech").strip().lower()

    # Distributed Rate Limiting & Request Protection
    REDIS_URL: str = os.getenv("REDIS_URL", "").strip()
    RATE_LIMIT_ENABLED: bool = os.getenv("VCAMP_RATE_LIMIT_ENABLED", "1") != "0"
    RATE_LIMIT_WINDOW_SECONDS: int = int(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "60"))
    RATE_LIMIT_LOGIN: int = int(os.getenv("RATE_LIMIT_LOGIN", "5"))
    RATE_LIMIT_REGISTER: int = int(os.getenv("RATE_LIMIT_REGISTER", "5"))
    RATE_LIMIT_AI_CHAT: int = int(os.getenv("RATE_LIMIT_AI_CHAT", "20"))
    RATE_LIMIT_SENTIMENT: int = int(os.getenv("RATE_LIMIT_SENTIMENT", "15"))
    RATE_LIMIT_QUESTIONS: int = int(os.getenv("RATE_LIMIT_QUESTIONS", "10"))
    RATE_LIMIT_AUDIO: int = int(os.getenv("RATE_LIMIT_AUDIO", "10"))
    RATE_LIMIT_UPLOADS: int = int(os.getenv("RATE_LIMIT_UPLOADS", "10"))
    RATE_LIMIT_GENERAL: int = int(os.getenv("RATE_LIMIT_GENERAL", "60"))
    MAX_REQUEST_BODY_BYTES: int = int(os.getenv("VCAMP_MAX_REQUEST_BODY_BYTES", str(2 * 1024 * 1024)))

    # Sentiment & Privacy Guardrails
    SENTIMENT_CONFIDENCE_THRESHOLD: float = 0.55
    SENTIMENT_MODEL_VERSION: str = "vcamp-multilingual-v3.0"
    HR_MIN_AGGREGATION_THRESHOLD: int = int(os.getenv("VCAMP_HR_MIN_GROUP_SIZE", "3"))

    # Demo / Default Role Seeding (enabled by default in development; override via VCAMP_ENABLE_DEMO_ACCOUNTS=0|1)
    ENABLE_DEMO_ACCOUNTS: bool = (
        os.getenv(
            "VCAMP_ENABLE_DEMO_ACCOUNTS",
            "0" if os.getenv("VCAMP_ENV", "development").strip().lower() == "production" else "1",
        )
        == "1"
    )

    # Explicit CORS Origins (env-configurable, no wildcard when credentials are enabled)
    CORS_ORIGINS: list[str] = _resolve_cors_origins(
        os.getenv("VCAMP_ENV", "development").strip().lower()
    )


settings = Settings()
if settings.ENVIRONMENT == "production" and not settings.DESKTOP_MODE:
    if settings.DATABASE_URL.startswith("sqlite"):
        raise RuntimeError(
            "PostgreSQL DATABASE_URL is required when VCAMP_ENV=production. SQLite is not allowed in production."
        )
    if len(settings.JWT_SECRET_KEY) < 32 or "CHANGE_ME" in settings.JWT_SECRET_KEY:
        raise RuntimeError(
            "Production requires a strong VCAMP_JWT_SECRET / JWT_SECRET (>= 32 characters)."
        )
settings.LOG_DIR.mkdir(parents=True, exist_ok=True)
settings.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
