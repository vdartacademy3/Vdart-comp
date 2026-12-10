"""Pydantic schemas for the Universal AI Model Management & Execution Platform."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class HFConnectivityStatus(BaseModel):
    connected: bool
    api_available: bool
    authenticated: bool
    auth_username: Optional[str] = None
    token_configured: bool = False
    token_masked: str = "<unset>"
    network_error: Optional[str] = None
    last_synced_at: Optional[datetime] = None


class HFModelFileInfo(BaseModel):
    filename: str
    size_bytes: Optional[int] = None
    sha256: Optional[str] = None
    is_lfs: bool = False


class HFModelSummary(BaseModel):
    repo_id: str
    name: str
    publisher: Optional[str] = None
    pipeline_task: Optional[str] = None
    library_name: Optional[str] = None
    architecture: Optional[str] = None
    license: Optional[str] = None
    downloads: int = 0
    likes: int = 0
    tags: List[str] = Field(default_factory=list)
    gated: bool = False
    private: bool = False
    last_modified: Optional[str] = None
    supported_tasks: List[str] = Field(default_factory=list)
    already_registered: bool = False
    installed_status: Optional[str] = None


class HFSearchResponse(BaseModel):
    items: List[HFModelSummary]
    page: int
    limit: int
    total_returned: int
    cached: bool = False
    connectivity: HFConnectivityStatus


class HFModelDetailResponse(BaseModel):
    repo_id: str
    name: str
    publisher: Optional[str] = None
    pipeline_task: Optional[str] = None
    supported_tasks: List[str] = Field(default_factory=list)
    library_name: Optional[str] = None
    architecture: Optional[str] = None
    license: Optional[str] = None
    downloads: int = 0
    likes: int = 0
    tags: List[str] = Field(default_factory=list)
    gated: bool = False
    private: bool = False
    revision: str = "main"
    commit_hash: Optional[str] = None
    last_modified: Optional[str] = None
    model_card: Optional[str] = None
    intended_use: Optional[str] = None
    requirements: Dict[str, Any] = Field(default_factory=dict)
    files: List[HFModelFileInfo] = Field(default_factory=list)
    total_size_bytes: int = 0
    repository_url: str
    requires_trust_remote_code_warning: bool = False
    registered_model_id: Optional[int] = None
    registered_status: Optional[str] = None


class ModelRegisterRequest(BaseModel):
    repo_id: str = Field(..., min_length=3, max_length=255)
    revision: str = Field(default="main", min_length=1, max_length=120)
    runtime_engine: Optional[str] = Field(default=None, max_length=60)
    sync_from_hub: bool = True


class LocalModelImportRequest(BaseModel):
    local_path: str = Field(..., min_length=1, max_length=700)
    repo_id: Optional[str] = Field(default=None, max_length=255)
    name: Optional[str] = Field(default=None, max_length=255)
    pipeline_task: Optional[str] = Field(default=None, max_length=80)
    runtime_engine: str = Field(default="transformers", max_length=60)
    revision: str = Field(default="local-v1", max_length=120)
    copy_into_storage: bool = False


class ModelUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    pipeline_task: Optional[str] = Field(default=None, max_length=80)
    supported_tasks: Optional[List[str]] = None
    runtime_engine: Optional[str] = Field(default=None, max_length=60)
    active_version_id: Optional[int] = None
    sync_from_hub: bool = False


class ModelDownloadRequest(BaseModel):
    repo_id: str = Field(..., min_length=3, max_length=255)
    revision: str = Field(default="main", min_length=1, max_length=120)
    runtime_engine: Optional[str] = Field(default=None, max_length=60)


class ModelConfigurationUpdate(BaseModel):
    runtime_engine: Optional[str] = Field(default=None, max_length=60)
    device: Optional[str] = Field(default=None, max_length=40)
    dtype: Optional[str] = Field(default=None, max_length=30)
    batch_size: Optional[int] = Field(default=None, ge=1, le=64)
    max_sequence_length: Optional[int] = Field(default=None, ge=16, le=32768)
    max_new_tokens: Optional[int] = Field(default=None, ge=1, le=4096)
    temperature: Optional[float] = Field(default=None, ge=0.0, le=2.0)
    top_p: Optional[float] = Field(default=None, ge=0.05, le=1.0)
    max_concurrency: Optional[int] = Field(default=None, ge=1, le=16)


class ModelLoadRequest(BaseModel):
    version_id: Optional[int] = None
    device: Optional[str] = None
    dtype: Optional[str] = None
    runtime_engine: Optional[str] = None


class InferenceRequest(BaseModel):
    model_id: Optional[int] = None
    repo_id: Optional[str] = None
    task: Optional[str] = Field(default=None, max_length=80)
    inputs: Any = None
    text: Optional[str] = None
    texts: Optional[List[str]] = None
    image_base64: Optional[str] = None
    audio_base64: Optional[str] = None
    parameters: Dict[str, Any] = Field(default_factory=dict)
    caller_module: str = Field(default="api", max_length=80)
    store_input: bool = False


class InferenceCompareRequest(BaseModel):
    model_ids: List[int] = Field(..., min_length=2, max_length=4)
    task: str = Field(..., min_length=1, max_length=80)
    inputs: Any = None
    text: Optional[str] = None
    texts: Optional[List[str]] = None
    image_base64: Optional[str] = None
    audio_base64: Optional[str] = None
    parameters: Dict[str, Any] = Field(default_factory=dict)
    store_input: bool = False


class PlaygroundTestCaseCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    model_id: Optional[int] = None
    task: str = Field(..., min_length=1, max_length=80)
    input_payload: Dict[str, Any]
    params: Dict[str, Any] = Field(default_factory=dict)
    expected_label: Optional[str] = Field(default=None, max_length=120)


class AISettingsUpdateRequest(BaseModel):
    hf_token: Optional[str] = None
    clear_hf_token: bool = False
    ai_storage_dir: Optional[str] = None
    max_loaded_models: Optional[int] = Field(default=None, ge=1, le=16)
    max_memory_ratio: Optional[float] = Field(default=None, ge=0.3, le=0.95)
    min_free_ram_mb: Optional[int] = Field(default=None, ge=256, le=16384)
    max_concurrent_downloads: Optional[int] = Field(default=None, ge=1, le=8)
    inference_timeout_sec: Optional[float] = Field(default=None, ge=5.0, le=300.0)
