"""Universal AI Model Management & Execution Platform services."""

from .download_manager import download_manager, serialize_download_job
from .hf_discovery_service import hf_discovery_service
from .inference_engine import SUPPORTED_TASKS, inference_engine
from .model_registry_service import model_registry_service, serialize_model
from .resource_monitor import resource_monitor_service
from .runtime_manager import detect_hardware_capabilities, model_runtime_manager
from .storage_manager import storage_manager
from .universal_ai_service import UniversalAIService, universal_ai_service

__all__ = [
    "SUPPORTED_TASKS",
    "UniversalAIService",
    "detect_hardware_capabilities",
    "download_manager",
    "hf_discovery_service",
    "inference_engine",
    "model_registry_service",
    "model_runtime_manager",
    "resource_monitor_service",
    "serialize_download_job",
    "serialize_model",
    "storage_manager",
    "universal_ai_service",
]
