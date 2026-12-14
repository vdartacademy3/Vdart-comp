import enum
from datetime import date, datetime
from sqlalchemy import Column, Integer, String, Boolean, Date, DateTime, Enum, ForeignKey, Text
from sqlalchemy.orm import relationship
from ..database import Base

class EmployeeRole(str, enum.Enum):
    SUPER_ADMIN = "SUPER_ADMIN"
    ADMIN = "ADMIN"
    HR = "HR"
    EMPLOYEE = "EMPLOYEE"

class Employee(Base):
    __tablename__ = "employees"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    username = Column(String(100), unique=True, index=True, nullable=False)
    full_name = Column(String(255), nullable=False)
    hashed_password = Column(String(255), nullable=False)
    role = Column(Enum(EmployeeRole), default=EmployeeRole.EMPLOYEE, nullable=False)
    employee_code = Column(String(64), unique=True, index=True, nullable=True)
    department = Column(String(100), default="Engineering")
    designation = Column(String(120), nullable=True, index=True)
    team = Column(String(120), nullable=True)
    project = Column(String(150), nullable=True)
    employment_status = Column(String(40), nullable=False, default="Active", index=True)
    joining_date = Column(Date, nullable=True, index=True)
    phone = Column(String(32), nullable=True)
    department_id = Column(Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True, index=True)
    team_id = Column(Integer, ForeignKey("teams.id", ondelete="SET NULL"), nullable=True, index=True)
    manager_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    attendance_status = Column(String(40), nullable=True, default="Active")
    last_activity = Column(DateTime, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Relationships
    sessions = relationship("EmployeeSession", back_populates="employee", cascade="all, delete-orphan")
    login_activities = relationship("LoginActivityLog", back_populates="employee", cascade="all, delete-orphan")
    companion_profile = relationship("CompanionProfile", back_populates="employee", uselist=False, cascade="all, delete-orphan")
    companion_models = relationship("CompanionModelAsset", back_populates="employee", cascade="all, delete-orphan")
    conversations = relationship("Conversation", back_populates="employee", cascade="all, delete-orphan")
    sentiment_predictions = relationship("SentimentPrediction", back_populates="employee", cascade="all, delete-orphan")
    reminders = relationship("Reminder", back_populates="employee", cascade="all, delete-orphan")
    memories = relationship("UserMemory", back_populates="employee", cascade="all, delete-orphan")
    audit_logs = relationship("AuditLog", back_populates="employee")

class EmployeeSession(Base):
    __tablename__ = "employee_sessions"

    id = Column(Integer, primary_key=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    session_uuid = Column(String(64), unique=True, index=True, nullable=True)
    token = Column(String(500), unique=True, index=True, nullable=False)
    device_info = Column(String(255), default="Windows Desktop Companion")
    ip_address = Column(String(64), nullable=True)
    user_agent = Column(String(500), nullable=True)
    is_revoked = Column(Boolean, default=False, index=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    last_seen_at = Column(DateTime, nullable=True)
    logout_at = Column(DateTime, nullable=True)
    logout_reason = Column(String(64), nullable=True)

    employee = relationship("Employee", back_populates="sessions")

class LoginActivityLog(Base):
    """
    Structured application-level login/logout & session lifecycle telemetry.
    Note: Records application authentication events only — NOT network packet capture (PCAP).
    """
    __tablename__ = "login_activity_logs"

    id = Column(Integer, primary_key=True, index=True)
    session_uuid = Column(String(64), index=True, nullable=True)
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    employee_code = Column(String(64), nullable=True, index=True)
    email = Column(String(255), nullable=True, index=True)
    username = Column(String(100), nullable=True)
    role = Column(String(32), nullable=True, index=True)
    # LOGIN_SUCCESS | LOGIN_FAILED | LOGOUT | REGISTER | SESSION_REVOKED | PASSWORD_RESET
    event_type = Column(String(40), nullable=False, index=True)
    status = Column(String(24), nullable=False, default="success", index=True)
    failure_reason = Column(String(255), nullable=True)
    ip_address = Column(String(64), default="127.0.0.1", index=True)
    user_agent = Column(String(500), nullable=True)
    device_info = Column(String(255), nullable=True)
    auth_method = Column(String(40), nullable=False, default="password_jwt")
    login_timestamp = Column(DateTime, nullable=True, index=True)
    logout_timestamp = Column(DateTime, nullable=True, index=True)
    duration_seconds = Column(Integer, nullable=True)
    metadata_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    employee = relationship("Employee", back_populates="login_activities")

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    action = Column(String(100), nullable=False)
    resource = Column(String(100), nullable=False)
    ip_address = Column(String(45), default="127.0.0.1")
    details = Column(Text, nullable=True)  # JSON formatted metadata
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)

    employee = relationship("Employee", back_populates="audit_logs")
