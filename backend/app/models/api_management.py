from datetime import datetime
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from ..database import Base


class APIRateLimitRuleModel(Base):
    """Persistent, dynamically configurable API rate-limit rule across all dimensions."""

    __tablename__ = "api_rate_limit_rules"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_key", name="uq_api_rl_rule_scope"),
        Index("ix_api_rl_scope_enabled", "scope_type", "is_enabled"),
    )

    id = Column(Integer, primary_key=True, index=True)
    # global | tier | role | endpoint | ip | user
    scope_type = Column(String(32), nullable=False, index=True)
    scope_key = Column(String(160), nullable=False, index=True)
    max_requests = Column(Integer, nullable=False, default=300)
    window_seconds = Column(Integer, nullable=False, default=60)
    rps_limit = Column(Integer, nullable=True)  # Optional per-second burst limit
    description = Column(Text, nullable=True)
    is_enabled = Column(Boolean, nullable=False, default=True)
    updated_by = Column(Integer, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class APIRateLimitBucket(Base):
    """Shared cross-instance sliding-window counter state stored in DB."""

    __tablename__ = "api_rate_limit_buckets"
    __table_args__ = (
        Index("ix_api_rl_bucket_updated", "updated_at"),
    )

    bucket_key = Column(String(220), primary_key=True)
    window_seconds = Column(Integer, nullable=False, default=60)
    window_start = Column(Integer, nullable=False, default=0)
    current_count = Column(Integer, nullable=False, default=0)
    prev_count = Column(Integer, nullable=False, default=0)
    updated_at = Column(Float, nullable=False, default=0.0)


class APIRateLimitEvent(Base):
    """Audit log of every HTTP 429 rate-limit enforcement event."""

    __tablename__ = "api_rate_limit_events"
    __table_args__ = (
        Index("ix_api_rl_evt_created_scope", "created_at", "scope_type"),
    )

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(String(64), nullable=True, index=True)
    scope_type = Column(String(32), nullable=False, index=True)
    scope_key = Column(String(180), nullable=False, index=True)
    tier = Column(String(40), nullable=False, default="default")
    method = Column(String(12), nullable=False)
    endpoint = Column(String(220), nullable=False, index=True)
    client_ip = Column(String(64), nullable=True, index=True)
    employee_id = Column(Integer, nullable=True, index=True)
    role = Column(String(32), nullable=True)
    limit_value = Column(Integer, nullable=False)
    window_seconds = Column(Integer, nullable=False, default=60)
    retry_after_seconds = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class APIRequestLog(Base):
    """Indexed API request & performance telemetry log with retention cleanup."""

    __tablename__ = "api_request_logs"
    __table_args__ = (
        Index("ix_api_req_log_created_status", "created_at", "status_code"),
        Index("ix_api_req_log_ep_created", "endpoint", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(String(64), nullable=False, index=True)
    method = Column(String(12), nullable=False)
    endpoint = Column(String(220), nullable=False, index=True)
    status_code = Column(Integer, nullable=False, index=True)
    duration_ms = Column(Float, nullable=False)
    client_ip = Column(String(64), nullable=True)
    employee_id = Column(Integer, nullable=True, index=True)
    role = Column(String(32), nullable=True)
    tier = Column(String(40), nullable=False, default="default")
    rate_limited = Column(Boolean, nullable=False, default=False)
    error_code = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class APIIdempotencyRecord(Base):
    """Stores idempotent mutating API responses by actor+method+path and Idempotency-Key."""

    __tablename__ = "api_idempotency_records"
    __table_args__ = (
        UniqueConstraint("scope_hash", "idempotency_key", name="uq_api_idem_scope_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    idempotency_key = Column(String(128), nullable=False, index=True)
    scope_hash = Column(String(64), nullable=False, index=True)
    request_hash = Column(String(64), nullable=False)
    status_code = Column(Integer, nullable=False)
    content_type = Column(String(80), nullable=False, default="application/json")
    response_body = Column(Text, nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
