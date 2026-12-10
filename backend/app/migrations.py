from sqlalchemy import text
from sqlalchemy.engine import Engine
from .logging_config import logger


def _existing_columns(conn, table_name: str) -> set[str]:
    rows = conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
    return {row[1] for row in rows}


def _add_column_if_missing(conn, table: str, col: str, ddl_type: str) -> None:
    cols = _existing_columns(conn, table)
    if cols and col not in cols:
        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl_type}"))
        logger.info("Migration added column %s.%s", table, col)


def run_migrations(engine: Engine) -> None:
    """Idempotent non-destructive schema migration & index runner for SQLite and PostgreSQL."""
    is_sqlite = str(engine.url).startswith("sqlite")
    if not is_sqlite:
        with engine.begin() as conn:
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_conv_emp_updated ON conversations (employee_id, updated_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_msg_conv_created ON messages (conversation_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_sent_emp_created ON sentiment_predictions (employee_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_emp_sess_emp_revoked_exp ON employee_sessions (employee_id, is_revoked, expires_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_req_log_reqid_created ON api_request_logs (request_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_req_log_user_created ON api_request_logs (user_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_act_log_user_created ON employee_activity_logs (user_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_err_log_cat_status_created ON system_error_logs (error_category, status, created_at)"))
            conn.execute(text("UPDATE companion_profiles SET ai_provider = 'custom' WHERE lower(coalesce(ai_provider, '')) = 'groq'"))
            conn.execute(text("UPDATE companion_profiles SET ai_model = 'gemma3:1b' WHERE lower(coalesce(ai_model, '')) LIKE 'llama%' OR lower(coalesce(ai_model, '')) LIKE 'qwen%'"))
        return

    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
        )

        applied = {
            row[0]
            for row in conn.execute(text("SELECT version FROM schema_migrations")).fetchall()
        }

        if 1 not in applied:
            # v1: Companion consent, character selection, AI provider config
            _add_column_if_missing(conn, "companion_profiles", "selected_character_id", "VARCHAR(80) DEFAULT 'sheru_bhai'")
            _add_column_if_missing(conn, "companion_profiles", "character_settings_json", "TEXT")
            _add_column_if_missing(conn, "companion_profiles", "ai_provider", "VARCHAR(40) DEFAULT 'groq'")
            _add_column_if_missing(conn, "companion_profiles", "ai_model", "VARCHAR(120) DEFAULT 'llama-3.3-70b-versatile'")
            _add_column_if_missing(conn, "companion_profiles", "consent_sentiment", "BOOLEAN DEFAULT 1")
            _add_column_if_missing(conn, "companion_profiles", "consent_memory", "BOOLEAN DEFAULT 1")
            _add_column_if_missing(conn, "companion_profiles", "consent_questions", "BOOLEAN DEFAULT 1")
            _add_column_if_missing(conn, "companion_profiles", "retention_days", "INTEGER DEFAULT 90")
            _add_column_if_missing(conn, "companion_profiles", "quiet_hours_enabled", "BOOLEAN DEFAULT 1")
            _add_column_if_missing(conn, "companion_profiles", "quiet_hours_start", "VARCHAR(10) DEFAULT '22:00'")
            _add_column_if_missing(conn, "companion_profiles", "quiet_hours_end", "VARCHAR(10) DEFAULT '08:00'")
            _add_column_if_missing(conn, "companion_profiles", "consent_updated_at", "DATETIME")

            # v1: Sentiment context, session tracking, feedback & soft delete
            _add_column_if_missing(conn, "sentiment_predictions", "session_id", "VARCHAR(100)")
            _add_column_if_missing(conn, "sentiment_predictions", "context_category", "VARCHAR(50) DEFAULT 'general'")
            _add_column_if_missing(conn, "sentiment_predictions", "user_feedback", "VARCHAR(100)")
            _add_column_if_missing(conn, "sentiment_predictions", "is_deleted", "BOOLEAN DEFAULT 0")

            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (1, 'consent_character_sentiment_v3')"
                )
            )
            logger.info("Applied database migration v1: consent_character_sentiment_v3")

        if 2 not in applied:
            # v2: Employee ID, team, project, attendance, last activity & category question metadata
            _add_column_if_missing(conn, "employees", "employee_code", "VARCHAR(64)")
            _add_column_if_missing(conn, "employees", "team", "VARCHAR(120)")
            _add_column_if_missing(conn, "employees", "project", "VARCHAR(150)")
            _add_column_if_missing(conn, "employees", "attendance_status", "VARCHAR(40) DEFAULT 'Active'")
            _add_column_if_missing(conn, "employees", "last_activity", "DATETIME")
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_employees_employee_code ON employees (employee_code)"
                )
            )

            _add_column_if_missing(conn, "question_interactions", "category_id", "INTEGER")
            _add_column_if_missing(conn, "question_interactions", "question_reference_id", "INTEGER")
            _add_column_if_missing(conn, "question_interactions", "generated_question", "TEXT")
            _add_column_if_missing(conn, "question_interactions", "generation_source", "VARCHAR(40) DEFAULT 'ai'")
            _add_column_if_missing(conn, "question_interactions", "generation_confidence", "FLOAT")
            _add_column_if_missing(conn, "question_interactions", "response_status", "VARCHAR(30)")

            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (2, 'hr_employee_id_and_question_bank_v4')"
                )
            )
            logger.info("Applied database migration v2: hr_employee_id_and_question_bank_v4")

        if 3 not in applied:
            # v3: AI question intent, keywords, priority, creator attribution, and generated interaction metadata
            _add_column_if_missing(conn, "question_categories", "created_by", "INTEGER")
            _add_column_if_missing(conn, "question_references", "intent", "TEXT")
            _add_column_if_missing(conn, "question_references", "keywords", "TEXT")
            _add_column_if_missing(conn, "question_references", "priority", "INTEGER DEFAULT 5")
            _add_column_if_missing(conn, "question_references", "created_by", "INTEGER")
            _add_column_if_missing(conn, "question_interactions", "generated_question_id", "INTEGER")
            _add_column_if_missing(conn, "question_interactions", "model_provider", "VARCHAR(40)")
            _add_column_if_missing(conn, "question_interactions", "model_name", "VARCHAR(120)")
            _add_column_if_missing(conn, "question_interactions", "followup_generated", "TEXT")

            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (3, 'ai_personalized_question_engine_v5')"
                )
            )
            logger.info("Applied database migration v3: ai_personalized_question_engine_v5")

        if 4 not in applied:
            # v4: Automatic Employee Attendance System tables & indexes verified
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (4, 'attendance_tracking_system_v6')"
                )
            )
            logger.info("Applied database migration v4: attendance_tracking_system_v6")

        if 5 not in applied:
            # v5: Server-side duration reconciliation, timezone, locked/estimated columns & AttendanceException
            _add_column_if_missing(conn, "team_schedules", "timezone", "VARCHAR(64) DEFAULT 'UTC'")
            _add_column_if_missing(conn, "attendance_sessions", "locked_seconds", "INTEGER DEFAULT 0")
            _add_column_if_missing(conn, "attendance_sessions", "is_estimated", "BOOLEAN DEFAULT 0")
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (5, 'weekly_attendance_exceptions_v7')"
                )
            )
            logger.info("Applied database migration v5: weekly_attendance_exceptions_v7")

        if 6 not in applied:
            # v6: Configurable weekly target percentage + attendance filter/pagination indexes
            _add_column_if_missing(conn, "team_schedules", "weekly_target_percentage", "INTEGER DEFAULT 80")
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_employees_team ON employees (team)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_employees_project ON employees (project)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_daily_att_emp_date ON daily_attendance (employee_id, attendance_date)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_att_sess_emp_date ON attendance_sessions (employee_id, attendance_date)"))
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (6, 'simplified_weekly_attendance_v8')"
                )
            )
            logger.info("Applied database migration v6: simplified_weekly_attendance_v8")

        if 7 not in applied:
            # v7: Overtime (OT) policy, record, approval indexes and DailyAttendance columns
            _add_column_if_missing(conn, "daily_attendance", "scheduled_minutes", "INTEGER DEFAULT 480")
            _add_column_if_missing(conn, "daily_attendance", "approved_overtime_minutes", "INTEGER DEFAULT 0")
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_ot_rec_emp_date_status ON overtime_records (employee_id, calculation_date, status)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_ot_rec_session_status ON overtime_records (attendance_session_id, status)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (7, 'overtime_management_production_v9')"
                )
            )
            logger.info("Applied database migration v7: overtime_management_production_v9")

        if 8 not in applied:
            # v8: HR role, structured login/logout session telemetry & 600-employee scaling indexes
            _add_column_if_missing(conn, "employee_sessions", "session_uuid", "VARCHAR(64)")
            _add_column_if_missing(conn, "employee_sessions", "ip_address", "VARCHAR(64)")
            _add_column_if_missing(conn, "employee_sessions", "user_agent", "VARCHAR(500)")
            _add_column_if_missing(conn, "employee_sessions", "last_seen_at", "DATETIME")
            _add_column_if_missing(conn, "employee_sessions", "logout_at", "DATETIME")
            _add_column_if_missing(conn, "employee_sessions", "logout_reason", "VARCHAR(64)")
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_emp_sess_uuid ON employee_sessions (session_uuid)"
                )
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_employees_role ON employees (role)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_employees_department ON employees (department)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_employees_att_status ON employees (attendance_status)"))
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_login_act_emp_time ON login_activity_logs (employee_id, created_at)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_login_act_event_time ON login_activity_logs (event_type, created_at)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (8, 'rbac_hr_session_activity_scale_v10')"
                )
            )
            logger.info("Applied database migration v8: rbac_hr_session_activity_scale_v10")

        if 9 not in applied:
            # v9: Migrate legacy groq profiles to custom gemma3:1b & add chat/sentiment scaling indexes
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_conv_emp_updated ON conversations (employee_id, updated_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_msg_conv_created ON messages (conversation_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_sent_emp_created ON sentiment_predictions (employee_id, created_at)"))
            conn.execute(text("UPDATE companion_profiles SET ai_provider = 'custom' WHERE lower(coalesce(ai_provider, '')) = 'groq'"))
            conn.execute(text("UPDATE companion_profiles SET ai_model = 'gemma3:1b' WHERE lower(coalesce(ai_model, '')) LIKE 'llama%' OR lower(coalesce(ai_model, '')) LIKE 'qwen%'"))
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (9, 'custom_ai_provider_migration_v10')"
                )
            )
            logger.info("Applied database migration v9: custom_ai_provider_migration_v10")

        if 10 not in applied:
            # v10: Universal AI Model Management & Execution Platform indexes
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_ai_models_status_task ON ai_models (status, pipeline_task)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_dl_jobs_status_created ON model_download_jobs (status, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_rt_sess_model_status ON model_runtime_sessions (model_id, status)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_inf_rec_model_created ON model_inference_records (model_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_inf_rec_task_status ON model_inference_records (task, status)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_emp_sess_emp_revoked_exp ON employee_sessions (employee_id, is_revoked, expires_at)"))
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (10, 'universal_ai_model_platform_v11')"
                )
            )
            logger.info("Applied database migration v10: universal_ai_model_platform_v11")

        if 11 not in applied:
            # v11: Centralized Packet Data, Request Logging, Activity Tracking & Session Indexes
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_emp_sess_emp_revoked_exp ON employee_sessions (employee_id, is_revoked, expires_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_req_log_reqid_created ON api_request_logs (request_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_req_log_user_created ON api_request_logs (user_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_req_log_module_status_created ON api_request_logs (module_name, status_code, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_act_log_user_created ON employee_activity_logs (user_id, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_act_log_type_created ON employee_activity_logs (activity_type, created_at)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_err_log_cat_status_created ON system_error_logs (error_category, status, created_at)"))
            conn.execute(
                text(
                    "INSERT INTO schema_migrations (version, name) VALUES (11, 'packet_logging_activity_sessions_v12')"
                )
            )
            logger.info("Applied database migration v11: packet_logging_activity_sessions_v12")
