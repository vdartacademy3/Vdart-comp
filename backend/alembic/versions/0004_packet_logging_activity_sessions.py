"""Centralized Packet Request Logging, Employee Activity Tracking & System Error Logs."""
from alembic import op
import sqlalchemy as sa

revision = "0004_packet_logging_activity_sessions"
down_revision = "0003_universal_ai_platform"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "api_request_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("session_uuid", sa.String(length=64), nullable=True),
        sa.Column("http_method", sa.String(length=12), nullable=False),
        sa.Column("endpoint", sa.String(length=255), nullable=False),
        sa.Column("module_name", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column("status_code", sa.Integer(), nullable=False),
        sa.Column("processing_status", sa.String(length=24), nullable=False, server_default="success"),
        sa.Column("error_category", sa.String(length=64), nullable=True),
        sa.Column("client_type", sa.String(length=24), nullable=False, server_default="api"),
        sa.Column("ip_address", sa.String(length=64), nullable=False, server_default="127.0.0.1"),
        sa.Column("user_agent", sa.String(length=300), nullable=True),
        sa.Column("request_timestamp", sa.DateTime(), nullable=False),
        sa.Column("response_timestamp", sa.DateTime(), nullable=False),
        sa.Column("duration_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["employees.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_api_request_logs_request_id", "api_request_logs", ["request_id"])
    op.create_index("ix_api_request_logs_user_id", "api_request_logs", ["user_id"])
    op.create_index("ix_api_request_logs_module_name", "api_request_logs", ["module_name"])
    op.create_index("ix_api_request_logs_status_code", "api_request_logs", ["status_code"])
    op.create_index("ix_api_request_logs_created_at", "api_request_logs", ["created_at"])
    op.create_index("ix_req_log_reqid_created", "api_request_logs", ["request_id", "created_at"])
    op.create_index("ix_req_log_user_created", "api_request_logs", ["user_id", "created_at"])
    op.create_index("ix_req_log_module_status_created", "api_request_logs", ["module_name", "status_code", "created_at"])
    op.create_index("ix_req_log_proc_status_created", "api_request_logs", ["processing_status", "created_at"])

    op.create_table(
        "employee_activity_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("activity_uuid", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("user_role", sa.String(length=32), nullable=True),
        sa.Column("activity_type", sa.String(length=64), nullable=False),
        sa.Column("activity_category", sa.String(length=32), nullable=False, server_default="general"),
        sa.Column("module_name", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column("source_app", sa.String(length=24), nullable=False, server_default="api"),
        sa.Column("action_status", sa.String(length=24), nullable=False, server_default="success"),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("session_uuid", sa.String(length=64), nullable=True),
        sa.Column("summary", sa.String(length=255), nullable=True),
        sa.Column("metadata_json", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["employees.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("activity_uuid"),
    )
    op.create_index("ix_employee_activity_logs_activity_uuid", "employee_activity_logs", ["activity_uuid"], unique=True)
    op.create_index("ix_employee_activity_logs_user_id", "employee_activity_logs", ["user_id"])
    op.create_index("ix_employee_activity_logs_activity_type", "employee_activity_logs", ["activity_type"])
    op.create_index("ix_employee_activity_logs_module_name", "employee_activity_logs", ["module_name"])
    op.create_index("ix_employee_activity_logs_request_id", "employee_activity_logs", ["request_id"])
    op.create_index("ix_employee_activity_logs_created_at", "employee_activity_logs", ["created_at"])
    op.create_index("ix_act_log_user_created", "employee_activity_logs", ["user_id", "created_at"])
    op.create_index("ix_act_log_type_created", "employee_activity_logs", ["activity_type", "created_at"])
    op.create_index("ix_act_log_mod_status_created", "employee_activity_logs", ["module_name", "action_status", "created_at"])

    op.create_table(
        "system_error_logs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("error_uuid", sa.String(length=64), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=True),
        sa.Column("module_name", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column("endpoint", sa.String(length=255), nullable=True),
        sa.Column("http_method", sa.String(length=12), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=False, server_default="500"),
        sa.Column("error_category", sa.String(length=64), nullable=False, server_default="server_error"),
        sa.Column("error_message", sa.String(length=500), nullable=False),
        sa.Column("detail_summary", sa.Text(), nullable=True),
        sa.Column("client_type", sa.String(length=24), nullable=False, server_default="api"),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="open"),
        sa.Column("resolved_by", sa.Integer(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["resolved_by"], ["employees.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["user_id"], ["employees.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("error_uuid"),
    )
    op.create_index("ix_system_error_logs_error_uuid", "system_error_logs", ["error_uuid"], unique=True)
    op.create_index("ix_system_error_logs_request_id", "system_error_logs", ["request_id"])
    op.create_index("ix_system_error_logs_module_name", "system_error_logs", ["module_name"])
    op.create_index("ix_system_error_logs_error_category", "system_error_logs", ["error_category"])
    op.create_index("ix_system_error_logs_status", "system_error_logs", ["status"])
    op.create_index("ix_system_error_logs_created_at", "system_error_logs", ["created_at"])
    op.create_index("ix_err_log_cat_status_created", "system_error_logs", ["error_category", "status", "created_at"])
    op.create_index("ix_err_log_mod_created", "system_error_logs", ["module_name", "created_at"])

    op.create_index("ix_emp_sess_emp_revoked_exp", "employee_sessions", ["employee_id", "is_revoked", "expires_at"])


def downgrade() -> None:
    op.drop_index("ix_emp_sess_emp_revoked_exp", table_name="employee_sessions")
    op.drop_table("system_error_logs")
    op.drop_table("employee_activity_logs")
    op.drop_table("api_request_logs")
