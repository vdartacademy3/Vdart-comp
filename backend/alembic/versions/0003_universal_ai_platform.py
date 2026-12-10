"""Universal AI Model Management & Execution Platform schema."""
from alembic import op
import sqlalchemy as sa

revision = "0003_universal_ai_platform"
down_revision = "0002_enterprise_rbac_telemetry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_models",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("repo_id", sa.String(length=255), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False, server_default="huggingface"),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("publisher", sa.String(length=150), nullable=True),
        sa.Column("architecture", sa.String(length=150), nullable=True),
        sa.Column("pipeline_task", sa.String(length=80), nullable=True),
        sa.Column("supported_tasks_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("library_name", sa.String(length=80), nullable=True),
        sa.Column("runtime_engine", sa.String(length=60), nullable=False, server_default="transformers"),
        sa.Column("license", sa.String(length=120), nullable=True),
        sa.Column("tags_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("downloads_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("likes_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_gated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_private", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("source_type", sa.String(length=30), nullable=False, server_default="huggingface"),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="Discovered"),
        sa.Column("active_version_id", sa.Integer(), nullable=True),
        sa.Column("active_revision", sa.String(length=120), nullable=True),
        sa.Column("local_path", sa.String(length=700), nullable=True),
        sa.Column("total_size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("requires_trust_remote_code", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("dependencies_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("metadata_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("model_card_summary", sa.Text(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("last_synced_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["employees.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "repo_id", name="uq_ai_models_provider_repo"),
    )
    op.create_index("ix_ai_models_repo_id", "ai_models", ["repo_id"])
    op.create_index("ix_ai_models_provider", "ai_models", ["provider"])
    op.create_index("ix_ai_models_pipeline_task", "ai_models", ["pipeline_task"])
    op.create_index("ix_ai_models_status", "ai_models", ["status"])
    op.create_index("ix_ai_models_status_task", "ai_models", ["status", "pipeline_task"])

    op.create_table(
        "ai_model_versions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("model_id", sa.Integer(), nullable=False),
        sa.Column("version_label", sa.String(length=120), nullable=False),
        sa.Column("revision", sa.String(length=120), nullable=False),
        sa.Column("commit_hash", sa.String(length=120), nullable=True),
        sa.Column("local_path", sa.String(length=700), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("file_manifest_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("checksum_sha256", sa.String(length=128), nullable=True),
        sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="Installed"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["model_id"], ["ai_models.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("model_id", "revision", name="uq_ai_model_versions_model_rev"),
    )
    op.create_index("ix_ai_model_versions_model_id", "ai_model_versions", ["model_id"])

    op.create_table(
        "model_download_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_uuid", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.Integer(), nullable=False),
        sa.Column("repo_id", sa.String(length=255), nullable=False),
        sa.Column("revision", sa.String(length=120), nullable=False, server_default="main"),
        sa.Column("commit_hash", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="Queued"),
        sa.Column("total_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completed_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("downloaded_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("progress_pct", sa.Float(), nullable=False, server_default="0"),
        sa.Column("current_file", sa.String(length=300), nullable=True),
        sa.Column("target_dir", sa.String(length=700), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["employees.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["model_id"], ["ai_models.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_download_jobs_job_uuid", "model_download_jobs", ["job_uuid"], unique=True)
    op.create_index("ix_model_download_jobs_model_id", "model_download_jobs", ["model_id"])
    op.create_index("ix_model_download_jobs_repo_id", "model_download_jobs", ["repo_id"])
    op.create_index("ix_model_download_jobs_status", "model_download_jobs", ["status"])
    op.create_index("ix_dl_jobs_status_created", "model_download_jobs", ["status", "created_at"])

    op.create_table(
        "model_configurations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("model_id", sa.Integer(), nullable=False),
        sa.Column("runtime_engine", sa.String(length=60), nullable=False, server_default="transformers"),
        sa.Column("device", sa.String(length=40), nullable=False, server_default="auto"),
        sa.Column("dtype", sa.String(length=30), nullable=False, server_default="auto"),
        sa.Column("batch_size", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("max_sequence_length", sa.Integer(), nullable=False, server_default="512"),
        sa.Column("max_new_tokens", sa.Integer(), nullable=False, server_default="128"),
        sa.Column("temperature", sa.Float(), nullable=False, server_default="0.7"),
        sa.Column("top_p", sa.Float(), nullable=False, server_default="0.95"),
        sa.Column("max_concurrency", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("extra_params_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["model_id"], ["ai_models.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["employees.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("model_id"),
    )

    op.create_table(
        "model_runtime_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("session_uuid", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.Integer(), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=True),
        sa.Column("revision", sa.String(length=120), nullable=True),
        sa.Column("runtime_engine", sa.String(length=60), nullable=False),
        sa.Column("device", sa.String(length=40), nullable=False),
        sa.Column("dtype", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="Loading"),
        sa.Column("load_duration_ms", sa.Float(), nullable=True),
        sa.Column("estimated_ram_mb", sa.Float(), nullable=True),
        sa.Column("estimated_vram_mb", sa.Float(), nullable=True),
        sa.Column("active_requests", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("inference_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("loaded_at", sa.DateTime(), nullable=False),
        sa.Column("unloaded_at", sa.DateTime(), nullable=True),
        sa.Column("loaded_by", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["loaded_by"], ["employees.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["model_id"], ["ai_models.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_id"], ["ai_model_versions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_runtime_sessions_session_uuid", "model_runtime_sessions", ["session_uuid"], unique=True)
    op.create_index("ix_model_runtime_sessions_model_id", "model_runtime_sessions", ["model_id"])
    op.create_index("ix_model_runtime_sessions_status", "model_runtime_sessions", ["status"])
    op.create_index("ix_rt_sess_model_status", "model_runtime_sessions", ["model_id", "status"])

    op.create_table(
        "model_inference_records",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.Integer(), nullable=False),
        sa.Column("repo_id", sa.String(length=255), nullable=False),
        sa.Column("revision", sa.String(length=120), nullable=True),
        sa.Column("runtime_engine", sa.String(length=60), nullable=False),
        sa.Column("device", sa.String(length=40), nullable=False),
        sa.Column("task", sa.String(length=80), nullable=False),
        sa.Column("caller_module", sa.String(length=80), nullable=False, server_default="playground"),
        sa.Column("employee_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="success"),
        sa.Column("duration_ms", sa.Float(), nullable=False),
        sa.Column("batch_size", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("input_char_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("input_sha256", sa.String(length=64), nullable=True),
        sa.Column("input_preview", sa.Text(), nullable=True),
        sa.Column("output_summary_json", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["employee_id"], ["employees.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["model_id"], ["ai_models.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_inference_records_request_id", "model_inference_records", ["request_id"], unique=True)
    op.create_index("ix_model_inference_records_model_id", "model_inference_records", ["model_id"])
    op.create_index("ix_model_inference_records_task", "model_inference_records", ["task"])
    op.create_index("ix_model_inference_records_status", "model_inference_records", ["status"])
    op.create_index("ix_model_inference_records_created_at", "model_inference_records", ["created_at"])
    op.create_index("ix_inf_rec_model_created", "model_inference_records", ["model_id", "created_at"])
    op.create_index("ix_inf_rec_task_status", "model_inference_records", ["task", "status"])

    op.create_table(
        "model_resource_snapshots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("cpu_percent", sa.Float(), nullable=False),
        sa.Column("ram_total_mb", sa.Float(), nullable=False),
        sa.Column("ram_used_mb", sa.Float(), nullable=False),
        sa.Column("ram_available_mb", sa.Float(), nullable=False),
        sa.Column("ram_percent", sa.Float(), nullable=False),
        sa.Column("gpu_available", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("gpu_name", sa.String(length=150), nullable=True),
        sa.Column("gpu_utilization_pct", sa.Float(), nullable=True),
        sa.Column("vram_total_mb", sa.Float(), nullable=True),
        sa.Column("vram_used_mb", sa.Float(), nullable=True),
        sa.Column("disk_total_gb", sa.Float(), nullable=False),
        sa.Column("disk_free_gb", sa.Float(), nullable=False),
        sa.Column("model_storage_mb", sa.Float(), nullable=False, server_default="0"),
        sa.Column("loaded_models_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("active_downloads_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("active_inferences_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("captured_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_model_resource_snapshots_captured_at", "model_resource_snapshots", ["captured_at"])

    op.create_table(
        "ai_platform_settings",
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("is_secret", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["updated_by"], ["employees.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("key"),
    )

    op.create_table(
        "ai_playground_test_cases",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("model_id", sa.Integer(), nullable=True),
        sa.Column("task", sa.String(length=80), nullable=False),
        sa.Column("input_payload_json", sa.Text(), nullable=False),
        sa.Column("params_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("expected_label", sa.String(length=120), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["employees.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["model_id"], ["ai_models.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_playground_test_cases_model_id", "ai_playground_test_cases", ["model_id"])
    op.create_index("ix_ai_playground_test_cases_task", "ai_playground_test_cases", ["task"])


def downgrade() -> None:
    op.drop_table("ai_playground_test_cases")
    op.drop_table("ai_platform_settings")
    op.drop_table("model_resource_snapshots")
    op.drop_table("model_inference_records")
    op.drop_table("model_runtime_sessions")
    op.drop_table("model_configurations")
    op.drop_table("model_download_jobs")
    op.drop_table("ai_model_versions")
    op.drop_table("ai_models")
