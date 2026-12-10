"""
Centralized API Request Packet Metadata, Employee Activity Tracking, and System Error Log ORM Models.
Stores structured, sanitized telemetry without raw tokens, passwords, or private conversation payloads.
"""
from datetime import datetime
from sqlalchemy import Column, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import relationship

from ..database import Base


class APIRequestLog(Base):
    __tablename__ = "api_request_logs"
    __table_args__ = (
        Index("ix_req_log_reqid_created", "request_id", "created_at"),
        Index("ix_req_log_user_created", "user_id", "created_at"),
        Index("ix_req_log_module_status_created", "module_name", "status_code", "created_at"),
        Index("ix_req_log_proc_status_created", "processing_status", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(String(64), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    session_uuid = Column(String(64), nullable=True, index=True)
    http_method = Column(String(12), nullable=False, index=True)
    endpoint = Column(String(255), nullable=False, index=True)
    module_name = Column(String(64), nullable=False, default="system", index=True)
    status_code = Column(Integer, nullable=False, index=True)
    processing_status = Column(String(24), nullable=False, default="success", index=True)
    error_category = Column(String(64), nullable=True, index=True)
    client_type = Column(String(24), nullable=False, default="api", index=True)
    ip_address = Column(String(64), nullable=False, default="127.0.0.1")
    user_agent = Column(String(300), nullable=True)
    request_timestamp = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)
    response_timestamp = Column(DateTime, nullable=False, default=datetime.utcnow)
    duration_ms = Column(Float, nullable=False, default=0.0)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    user = relationship("Employee", foreign_keys=[user_id])


class EmployeeActivityLog(Base):
    __tablename__ = "employee_activity_logs"
    __table_args__ = (
        Index("ix_act_log_user_created", "user_id", "created_at"),
        Index("ix_act_log_type_created", "activity_type", "created_at"),
        Index("ix_act_log_mod_status_created", "module_name", "action_status", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    activity_uuid = Column(String(64), unique=True, nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    user_role = Column(String(32), nullable=True, index=True)
    activity_type = Column(String(64), nullable=False, index=True)
    activity_category = Column(String(32), nullable=False, default="general", index=True)
    module_name = Column(String(64), nullable=False, default="system", index=True)
    source_app = Column(String(24), nullable=False, default="api", index=True)
    action_status = Column(String(24), nullable=False, default="success", index=True)
    request_id = Column(String(64), nullable=True, index=True)
    session_uuid = Column(String(64), nullable=True, index=True)
    summary = Column(String(255), nullable=True)
    metadata_json = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    user = relationship("Employee", foreign_keys=[user_id])


class SystemErrorLog(Base):
    __tablename__ = "system_error_logs"
    __table_args__ = (
        Index("ix_err_log_cat_status_created", "error_category", "status", "created_at"),
        Index("ix_err_log_mod_created", "module_name", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    error_uuid = Column(String(64), unique=True, nullable=False, index=True)
    request_id = Column(String(64), nullable=True, index=True)
    user_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    module_name = Column(String(64), nullable=False, default="system", index=True)
    endpoint = Column(String(255), nullable=True, index=True)
    http_method = Column(String(12), nullable=True)
    http_status = Column(Integer, nullable=False, default=500, index=True)
    error_category = Column(String(64), nullable=False, default="server_error", index=True)
    error_message = Column(String(500), nullable=False)
    detail_summary = Column(Text, nullable=True)
    client_type = Column(String(24), nullable=False, default="api")
    status = Column(String(24), nullable=False, default="open", index=True)
    resolved_by = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow, index=True)

    user = relationship("Employee", foreign_keys=[user_id])
    resolver = relationship("Employee", foreign_keys=[resolved_by])
