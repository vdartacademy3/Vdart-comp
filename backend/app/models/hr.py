from datetime import date, datetime
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import relationship
from ..database import Base


class Department(Base):
    """Organizational department entity."""

    __tablename__ = "departments"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), unique=True, index=True, nullable=False)
    code = Column(String(32), unique=True, nullable=True, index=True)
    description = Column(Text, nullable=True)
    head_employee_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Team(Base):
    """Segregated team entity linked to department, manager, and schedule."""

    __tablename__ = "teams"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), unique=True, index=True, nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id", ondelete="SET NULL"), nullable=True, index=True)
    manager_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    schedule_id = Column(Integer, ForeignKey("team_schedules.id", ondelete="SET NULL"), nullable=True)
    description = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    department = relationship("Department")
    manager = relationship("Employee", foreign_keys=[manager_id])


class AttendanceCorrectionRequest(Base):
    """Employee-submitted attendance correction requests reviewed by HR."""

    __tablename__ = "attendance_correction_requests"
    __table_args__ = (
        Index("ix_att_corr_status_date", "status", "attendance_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    daily_attendance_id = Column(Integer, ForeignKey("daily_attendance.id", ondelete="SET NULL"), nullable=True)
    attendance_date = Column(Date, nullable=False, index=True)
    requested_status = Column(String(32), nullable=False)
    requested_check_in = Column(DateTime, nullable=True)
    requested_check_out = Column(DateTime, nullable=True)
    requested_working_minutes = Column(Integer, nullable=True)
    timezone_name = Column(String(64), nullable=False, default="UTC")
    reason = Column(Text, nullable=False)
    # pending | approved | rejected
    status = Column(String(24), nullable=False, default="pending", index=True)
    reviewed_by = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True)
    review_notes = Column(Text, nullable=True)
    reviewed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)

    employee = relationship("Employee", foreign_keys=[employee_id])
    reviewer = relationship("Employee", foreign_keys=[reviewed_by])


class WellbeingCheckin(Base):
    """Voluntary employee wellbeing check-ins and optional feedback (non-diagnostic)."""

    __tablename__ = "wellbeing_checkins"
    __table_args__ = (
        Index("ix_wellbeing_checkin_date_dept_team", "checkin_date", "department", "team"),
    )

    id = Column(Integer, primary_key=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True)
    department = Column(String(100), nullable=True, index=True)
    team = Column(String(120), nullable=True, index=True)
    mood_score = Column(Integer, nullable=False)       # 1..5
    workload_level = Column(Integer, nullable=False)   # 1..5 (1=light, 5=overloaded)
    stress_level = Column(Integer, nullable=False)     # 1..5 (1=calm, 5=high pressure)
    energy_level = Column(Integer, nullable=False)     # 1..5
    optional_feedback = Column(Text, nullable=True)
    wants_hr_followup = Column(Boolean, nullable=False, default=False)
    is_anonymous = Column(Boolean, nullable=False, default=False)
    checkin_date = Column(Date, nullable=False, default=date.today, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class WellbeingFollowup(Base):
    """Confidential HR follow-up tracking for wellbeing check-ins and support outreach."""

    __tablename__ = "wellbeing_followups"

    id = Column(Integer, primary_key=True, index=True)
    checkin_id = Column(Integer, ForeignKey("wellbeing_checkins.id", ondelete="SET NULL"), nullable=True, index=True)
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    hr_actor_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    followup_type = Column(String(60), nullable=False, default="1:1 Check-in")
    # pending | in_progress | resolved
    status = Column(String(30), nullable=False, default="pending", index=True)
    action_notes = Column(Text, nullable=False)
    confidential_flag = Column(Boolean, nullable=False, default=True)
    scheduled_at = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class HRActivityLog(Base):
    """Dedicated immutable audit trail for sensitive HR modifications."""

    __tablename__ = "hr_activity_logs"
    __table_args__ = (
        Index("ix_hr_activity_action_time", "action", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    actor_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    target_employee_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    action = Column(String(80), nullable=False, index=True)
    entity_type = Column(String(50), nullable=False, index=True)
    entity_id = Column(String(64), nullable=True)
    previous_value = Column(Text, nullable=True)
    new_value = Column(Text, nullable=True)
    details = Column(Text, nullable=True)
    ip_address = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
