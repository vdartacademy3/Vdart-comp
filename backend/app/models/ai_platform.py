"""SQLAlchemy models for the Universal AI Model Management & Execution Platform."""
from datetime import datetime
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from ..database import Base


class AIModel(Base):
    __tablename__ = "ai_models"
    __table_args__ = (
        UniqueConstraint("provider", "repo_id", name="uq_ai_models_provider_repo"),
        Index("ix_ai_models_status_task", "status", "pipeline_task"),
    )

    id = Column(Integer, primary_key=True, index=True)
    repo_id = Column(String(255), nullable=False, index=True)
    provider = Column(String(40), nullable=False, default="huggingface", index=True)
    name = Column(String(255), nullable=False)
    publisher = Column(String(150), nullable=True)
    architecture = Column(String(150), nullable=True)
    pipeline_task = Column(String(80), nullable=True, index=True)
    supported_tasks_json = Column(Text, nullable=False, default="[]")
    library_name = Column(String(80), nullable=True)
    runtime_engine = Column(String(60), nullable=False, default="transformers")
    license = Column(String(120), nullable=True)
    tags_json = Column(Text, nullable=False, default="[]")
    downloads_count = Column(BigInteger, nullable=False, default=0)
    likes_count = Column(Integer, nullable=False, default=0)
    is_gated = Column(Boolean, nullable=False, default=False)
    is_private = Column(Boolean, nullable=False, default=False)
    source_type = Column(String(30), nullable=False, default="huggingface")  # huggingface | local_import
    status = Column(String(30), nullable=False, default="Discovered", index=True)
    active_version_id = Column(Integer, nullable=True)
    active_revision = Column(String(120), nullable=True)
    local_path = Column(String(700), nullable=True)
    total_size_bytes = Column(BigInteger, nullable=False, default=0)
    requires_trust_remote_code = Column(Boolean, nullable=False, default=False)
    dependencies_json = Column(Text, nullable=False, default="{}")
    metadata_json = Column(Text, nullable=False, default="{}")
    model_card_summary = Column(Text, nullable=True)
    last_error = Column(Text, nullable=True)
    last_synced_at = Column(DateTime, nullable=True)
    created_by = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    versions = relationship(
        "AIModelVersion",
        back_populates="model",
        cascade="all, delete-orphan",
        order_by="AIModelVersion.created_at.desc()",
    )
    download_jobs = relationship(
        "ModelDownloadJob",
        back_populates="model",
        cascade="all, delete-orphan",
    )
    configuration = relationship(
        "ModelConfiguration",
        back_populates="model",
        uselist=False,
        cascade="all, delete-orphan",
    )
    runtime_sessions = relationship(
        "ModelRuntimeSession",
        back_populates="model",
        cascade="all, delete-orphan",
    )
    inference_records = relationship(
        "ModelInferenceRecord",
        back_populates="model",
        cascade="all, delete-orphan",
    )


class AIModelVersion(Base):
    __tablename__ = "ai_model_versions"
    __table_args__ = (
        UniqueConstraint("model_id", "revision", name="uq_ai_model_versions_model_rev"),
    )

    id = Column(Integer, primary_key=True, index=True)
    model_id = Column(Integer, ForeignKey("ai_models.id", ondelete="CASCADE"), nullable=False, index=True)
    version_label = Column(String(120), nullable=False)
    revision = Column(String(120), nullable=False)
    commit_hash = Column(String(120), nullable=True)
    local_path = Column(String(700), nullable=True)
    size_bytes = Column(BigInteger, nullable=False, default=0)
    file_manifest_json = Column(Text, nullable=False, default="[]")
    checksum_sha256 = Column(String(128), nullable=True)
    verified = Column(Boolean, nullable=False, default=False)
    status = Column(String(30), nullable=False, default="Installed")
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    model = relationship("AIModel", back_populates="versions")


class ModelDownloadJob(Base):
    __tablename__ = "model_download_jobs"
    __table_args__ = (
        Index("ix_dl_jobs_status_created", "status", "created_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    job_uuid = Column(String(64), unique=True, nullable=False, index=True)
    model_id = Column(Integer, ForeignKey("ai_models.id", ondelete="CASCADE"), nullable=False, index=True)
    repo_id = Column(String(255), nullable=False, index=True)
    revision = Column(String(120), nullable=False, default="main")
    commit_hash = Column(String(120), nullable=True)
    status = Column(String(30), nullable=False, default="Queued", index=True)
    total_files = Column(Integer, nullable=False, default=0)
    completed_files = Column(Integer, nullable=False, default=0)
    total_bytes = Column(BigInteger, nullable=False, default=0)
    downloaded_bytes = Column(BigInteger, nullable=False, default=0)
    progress_pct = Column(Float, nullable=False, default=0.0)
    current_file = Column(String(300), nullable=True)
    target_dir = Column(String(700), nullable=True)
    error_message = Column(Text, nullable=True)
    retry_count = Column(Integer, nullable=False, default=0)
    cancel_requested = Column(Boolean, nullable=False, default=False)
    started_at = Column(DateTime, nullable=True)
    completed_at = Column(DateTime, nullable=True)
    duration_seconds = Column(Float, nullable=True)
    created_by = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    model = relationship("AIModel", back_populates="download_jobs")


class ModelConfiguration(Base):
    __tablename__ = "model_configurations"

    id = Column(Integer, primary_key=True, index=True)
    model_id = Column(Integer, ForeignKey("ai_models.id", ondelete="CASCADE"), unique=True, nullable=False, index=True)
    runtime_engine = Column(String(60), nullable=False, default="transformers")
    device = Column(String(40), nullable=False, default="auto")
    dtype = Column(String(30), nullable=False, default="auto")
    batch_size = Column(Integer, nullable=False, default=1)
    max_sequence_length = Column(Integer, nullable=False, default=512)
    max_new_tokens = Column(Integer, nullable=False, default=128)
    temperature = Column(Float, nullable=False, default=0.7)
    top_p = Column(Float, nullable=False, default=0.95)
    max_concurrency = Column(Integer, nullable=False, default=2)
    extra_params_json = Column(Text, nullable=False, default="{}")
    updated_by = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    model = relationship("AIModel", back_populates="configuration")


class ModelRuntimeSession(Base):
    __tablename__ = "model_runtime_sessions"
    __table_args__ = (
        Index("ix_rt_sess_model_status", "model_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    session_uuid = Column(String(64), unique=True, nullable=False, index=True)
    model_id = Column(Integer, ForeignKey("ai_models.id", ondelete="CASCADE"), nullable=False, index=True)
    version_id = Column(Integer, ForeignKey("ai_model_versions.id", ondelete="SET NULL"), nullable=True)
    revision = Column(String(120), nullable=True)
    runtime_engine = Column(String(60), nullable=False)
    device = Column(String(40), nullable=False)
    dtype = Column(String(30), nullable=False)
    status = Column(String(30), nullable=False, default="Loading", index=True)
    load_duration_ms = Column(Float, nullable=True)
    estimated_ram_mb = Column(Float, nullable=True)
    estimated_vram_mb = Column(Float, nullable=True)
    active_requests = Column(Integer, nullable=False, default=0)
    inference_count = Column(Integer, nullable=False, default=0)
    failure_count = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)
    loaded_at = Column(DateTime, default=datetime.utcnow, nullable=False)
    unloaded_at = Column(DateTime, nullable=True)
    loaded_by = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True)

    model = relationship("AIModel", back_populates="runtime_sessions")


class ModelInferenceRecord(Base):
    __tablename__ = "model_inference_records"
    __table_args__ = (
        Index("ix_inf_rec_model_created", "model_id", "created_at"),
        Index("ix_inf_rec_task_status", "task", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(String(64), unique=True, nullable=False, index=True)
    model_id = Column(Integer, ForeignKey("ai_models.id", ondelete="CASCADE"), nullable=False, index=True)
    repo_id = Column(String(255), nullable=False)
    revision = Column(String(120), nullable=True)
    runtime_engine = Column(String(60), nullable=False)
    device = Column(String(40), nullable=False)
    task = Column(String(80), nullable=False, index=True)
    caller_module = Column(String(80), nullable=False, default="playground")
    employee_id = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(24), nullable=False, default="success", index=True)
    duration_ms = Column(Float, nullable=False)
    batch_size = Column(Integer, nullable=False, default=1)
    input_char_count = Column(Integer, nullable=False, default=0)
    input_sha256 = Column(String(64), nullable=True)
    input_preview = Column(Text, nullable=True)
    output_summary_json = Column(Text, nullable=True)
    confidence = Column(Float, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)

    model = relationship("AIModel", back_populates="inference_records")


class ModelResourceSnapshot(Base):
    __tablename__ = "model_resource_snapshots"

    id = Column(Integer, primary_key=True, index=True)
    cpu_percent = Column(Float, nullable=False)
    ram_total_mb = Column(Float, nullable=False)
    ram_used_mb = Column(Float, nullable=False)
    ram_available_mb = Column(Float, nullable=False)
    ram_percent = Column(Float, nullable=False)
    gpu_available = Column(Boolean, nullable=False, default=False)
    gpu_name = Column(String(150), nullable=True)
    gpu_utilization_pct = Column(Float, nullable=True)
    vram_total_mb = Column(Float, nullable=True)
    vram_used_mb = Column(Float, nullable=True)
    disk_total_gb = Column(Float, nullable=False)
    disk_free_gb = Column(Float, nullable=False)
    model_storage_mb = Column(Float, nullable=False, default=0.0)
    loaded_models_count = Column(Integer, nullable=False, default=0)
    active_downloads_count = Column(Integer, nullable=False, default=0)
    active_inferences_count = Column(Integer, nullable=False, default=0)
    captured_at = Column(DateTime, default=datetime.utcnow, nullable=False, index=True)


class AIPlatformSetting(Base):
    __tablename__ = "ai_platform_settings"

    key = Column(String(100), primary_key=True)
    value = Column(Text, nullable=False)
    is_secret = Column(Boolean, nullable=False, default=False)
    updated_by = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)


class AIPlaygroundTestCase(Base):
    __tablename__ = "ai_playground_test_cases"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(150), nullable=False)
    model_id = Column(Integer, ForeignKey("ai_models.id", ondelete="SET NULL"), nullable=True, index=True)
    task = Column(String(80), nullable=False, index=True)
    input_payload_json = Column(Text, nullable=False)
    params_json = Column(Text, nullable=False, default="{}")
    expected_label = Column(String(120), nullable=True)
    created_by = Column(Integer, ForeignKey("employees.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)
