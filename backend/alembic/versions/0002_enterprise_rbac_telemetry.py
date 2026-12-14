"""Enterprise RBAC (HR role), structured login/logout activity logs & 600-employee scaling indexes."""
from alembic import op
import sqlalchemy as sa

revision = "0002_enterprise_rbac_telemetry"
down_revision = "0001_initial_production_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TYPE employeerole ADD VALUE IF NOT EXISTS 'HR'")

    op.add_column("employee_sessions", sa.Column("session_uuid", sa.String(length=64), nullable=True))
    op.add_column("employee_sessions", sa.Column("ip_address", sa.String(length=64), nullable=True))
    op.add_column("employee_sessions", sa.Column("user_agent", sa.String(length=500), nullable=True))
    op.add_column("employee_sessions", sa.Column("last_seen_at", sa.DateTime(), nullable=True))
    op.add_column("employee_sessions", sa.Column("logout_at", sa.DateTime(), nullable=True))
    op.add_column("employee_sessions", sa.Column("logout_reason", sa.String(length=64), nullable=True))
    op.create_index("ix_employee_sessions_session_uuid", "employee_sessions", ["session_uuid"], unique=True)

    op.create_table(
        "login_activity_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_uuid", sa.String(length=64), nullable=True),
        sa.Column("employee_id", sa.Integer(), nullable=True),
        sa.Column("employee_code", sa.String(length=64), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("username", sa.String(length=100), nullable=True),
        sa.Column("role", sa.String(length=32), nullable=True),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("failure_reason", sa.String(length=255), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("user_agent", sa.String(length=500), nullable=True),
        sa.Column("device_info", sa.String(length=255), nullable=True),
        sa.Column("auth_method", sa.String(length=40), nullable=False),
        sa.Column("login_timestamp", sa.DateTime(), nullable=True),
        sa.Column("logout_timestamp", sa.DateTime(), nullable=True),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("metadata_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["employee_id"], ["employees.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_login_activity_logs_session_uuid", "login_activity_logs", ["session_uuid"])
    op.create_index("ix_login_activity_logs_employee_id", "login_activity_logs", ["employee_id"])
    op.create_index("ix_login_activity_logs_event_type", "login_activity_logs", ["event_type"])
    op.create_index("ix_login_activity_logs_created_at", "login_activity_logs", ["created_at"])

    op.create_index("ix_employees_role", "employees", ["role"])
    op.create_index("ix_employees_department", "employees", ["department"])
    op.create_index("ix_employees_attendance_status", "employees", ["attendance_status"])


def downgrade() -> None:
    op.drop_index("ix_employees_attendance_status", table_name="employees")
    op.drop_index("ix_employees_department", table_name="employees")
    op.drop_index("ix_employees_role", table_name="employees")
    op.drop_index("ix_login_activity_logs_created_at", table_name="login_activity_logs")
    op.drop_index("ix_login_activity_logs_event_type", table_name="login_activity_logs")
    op.drop_index("ix_login_activity_logs_employee_id", table_name="login_activity_logs")
    op.drop_index("ix_login_activity_logs_session_uuid", table_name="login_activity_logs")
    op.drop_table("login_activity_logs")
    op.drop_index("ix_employee_sessions_session_uuid", table_name="employee_sessions")
    op.drop_column("employee_sessions", "logout_reason")
    op.drop_column("employee_sessions", "logout_at")
    op.drop_column("employee_sessions", "last_seen_at")
    op.drop_column("employee_sessions", "user_agent")
    op.drop_column("employee_sessions", "ip_address")
    op.drop_column("employee_sessions", "session_uuid")
