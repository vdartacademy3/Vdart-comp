"""Hardware-aware Model Runtime & Lifecycle Manager (Phase 4)."""
from __future__ import annotations

import gc
import importlib.util
import json
import os
import platform
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
import psutil
from sqlalchemy.orm import Session

from ...config import settings
from ...logging_config import logger
from ...models.ai_platform import AIModel, AIPlatformSetting, ModelConfiguration, ModelRuntimeSession
from ...models.user import AuditLog
from .model_registry_service import model_registry_service
from .storage_manager import storage_manager


def _pkg_available(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _import_torch():
    import torch  # noqa: WPS433
    return torch


_STATIC_HW_LOCK = threading.Lock()
_STATIC_HW_CACHE: Optional[Dict[str, Any]] = None


def detect_hardware_capabilities(fast_probe: bool = False) -> Dict[str, Any]:
    global _STATIC_HW_CACHE
    vm = psutil.virtual_memory()
    with _STATIC_HW_LOCK:
        static = _STATIC_HW_CACHE

    if static is None:
        if fast_probe:
            # Non-blocking fast spec check (avoids 5-7s cold torch DLL import on /health)
            torch_spec = _pkg_available("torch")
            tf_spec = _pkg_available("transformers")
            engines = []
            if tf_spec and torch_spec:
                engines.append("transformers")
            if torch_spec:
                engines.append("pytorch")
            if _pkg_available("sentence_transformers") and torch_spec:
                engines.append("sentence-transformers")
            if _pkg_available("onnxruntime"):
                engines.append("onnxruntime")
            return {
                "os": platform.system(),
                "arch": platform.machine(),
                "cpu_cores_logical": psutil.cpu_count(logical=True) or os.cpu_count() or 1,
                "cpu_cores_physical": psutil.cpu_count(logical=False) or 1,
                "ram_total_mb": round(vm.total / (1024 * 1024), 2),
                "ram_available_mb": round(vm.available / (1024 * 1024), 2),
                "torch_available": torch_spec,
                "torch_error": None,
                "transformers_available": tf_spec,
                "cuda_available": False,
                "cuda_device_count": 0,
                "gpu_name": None,
                "vram_total_mb": None,
                "mps_available": False,
                "supported_devices": ["cpu"],
                "available_engines": engines,
                "asr_dependencies_installed": _pkg_available("torchaudio") or _pkg_available("librosa") or _pkg_available("soundfile"),
            }

        torch_ok = False
        torch_err = None
        cuda_ok = False
        cuda_count = 0
        gpu_name = None
        vram_total_mb = None
        mps_ok = False

        try:
            torch = _import_torch()
            torch_ok = True
            cuda_ok = bool(torch.cuda.is_available())
            if cuda_ok:
                cuda_count = int(torch.cuda.device_count())
                gpu_name = torch.cuda.get_device_name(0)
                props = torch.cuda.get_device_properties(0)
                vram_total_mb = round(props.total_memory / (1024 * 1024), 2)
            mps_backend = getattr(getattr(torch, "backends", None), "mps", None)
            mps_ok = bool(mps_backend and mps_backend.is_available())
        except Exception as exc:
            torch_err = f"{type(exc).__name__}: {str(exc)[:220]}"

        supported_devices = ["cpu"]
        if cuda_ok:
            supported_devices.append("cuda")
        if mps_ok:
            supported_devices.append("mps")

        available_engines = []
        if _pkg_available("transformers") and torch_ok:
            available_engines.append("transformers")
        if torch_ok:
            available_engines.append("pytorch")
        if _pkg_available("sentence_transformers") and torch_ok:
            available_engines.append("sentence-transformers")
        if _pkg_available("onnxruntime"):
            available_engines.append("onnxruntime")

        static = {
            "os": platform.system(),
            "arch": platform.machine(),
            "cpu_cores_logical": psutil.cpu_count(logical=True) or os.cpu_count() or 1,
            "cpu_cores_physical": psutil.cpu_count(logical=False) or 1,
            "ram_total_mb": round(vm.total / (1024 * 1024), 2),
            "torch_available": torch_ok,
            "torch_error": torch_err,
            "transformers_available": _pkg_available("transformers"),
            "cuda_available": cuda_ok,
            "cuda_device_count": cuda_count,
            "gpu_name": gpu_name,
            "vram_total_mb": vram_total_mb,
            "mps_available": mps_ok,
            "supported_devices": supported_devices,
            "available_engines": available_engines,
            "asr_dependencies_installed": _pkg_available("torchaudio") or _pkg_available("librosa") or _pkg_available("soundfile"),
        }
        with _STATIC_HW_LOCK:
            if torch_ok:
                _STATIC_HW_CACHE = static

    return {
        **static,
        "ram_available_mb": round(vm.available / (1024 * 1024), 2),
    }


@dataclass
class LoadedModelHandle:
    model_id: int
    repo_id: str
    revision: str
    version_id: Optional[int]
    session_uuid: str
    runtime_engine: str
    device: str
    dtype: str
    pipeline_task: str
    supported_tasks: List[str]
    model_obj: Any
    tokenizer_obj: Any
    processor_obj: Any
    config_obj: Any
    pipeline_cache: Dict[str, Any] = field(default_factory=dict)
    max_concurrency: int = 2
    batch_size: int = 1
    max_sequence_length: int = 512
    max_new_tokens: int = 128
    temperature: float = 0.7
    top_p: float = 0.95
    estimated_ram_mb: float = 0.0
    load_duration_ms: float = 0.0
    loaded_at: datetime = field(default_factory=datetime.utcnow)
    semaphore: threading.Semaphore = field(default_factory=lambda: threading.Semaphore(2))
    lock: threading.RLock = field(default_factory=threading.RLock)
    active_requests: int = 0
    unloading: bool = False
    inference_count: int = 0
    failure_count: int = 0
    latencies_ms: List[float] = field(default_factory=list)


class BaseRuntimeAdapter:
    name: str = "base"

    def load(
        self,
        *,
        local_path: Path,
        task: str,
        device: str,
        dtype: str,
        config: ModelConfiguration,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    def unload(self, handle: LoadedModelHandle) -> None:
        handle.pipeline_cache.clear()
        handle.model_obj = None
        handle.tokenizer_obj = None
        handle.processor_obj = None
        handle.config_obj = None


class TransformersRuntimeAdapter(BaseRuntimeAdapter):
    name: str = "transformers"

    def load(
        self,
        *,
        local_path: Path,
        task: str,
        device: str,
        dtype: str,
        config: ModelConfiguration,
    ) -> Dict[str, Any]:
        torch = _import_torch()
        from transformers import (
            AutoConfig,
            AutoImageProcessor,
            AutoModelForCausalLM,
            AutoModelForSeq2SeqLM,
            AutoModelForSequenceClassification,
            AutoModelForImageClassification,
            AutoModelForSpeechSeq2Seq,
            AutoModel,
            AutoProcessor,
            AutoTokenizer,
        )

        dtype_map = {
            "float32": torch.float32,
            "fp32": torch.float32,
            "float16": torch.float16,
            "fp16": torch.float16,
            "bfloat16": torch.bfloat16,
            "bf16": torch.bfloat16,
        }
        torch_dtype = dtype_map.get(dtype, torch.float32)

        # Strict security: NEVER enable trust_remote_code automatically
        hf_config = AutoConfig.from_pretrained(
            str(local_path),
            local_files_only=True,
            trust_remote_code=False,
        )

        tokenizer = None
        processor = None
        model_obj = None

        if task == "image-classification":
            try:
                processor = AutoImageProcessor.from_pretrained(
                    str(local_path),
                    local_files_only=True,
                    trust_remote_code=False,
                )
            except Exception:
                processor = AutoProcessor.from_pretrained(
                    str(local_path),
                    local_files_only=True,
                    trust_remote_code=False,
                )
            model_obj = AutoModelForImageClassification.from_pretrained(
                str(local_path),
                local_files_only=True,
                trust_remote_code=False,
                dtype=torch_dtype,
            )
        elif task == "automatic-speech-recognition":
            processor = AutoProcessor.from_pretrained(
                str(local_path),
                local_files_only=True,
                trust_remote_code=False,
            )
            try:
                model_obj = AutoModelForSpeechSeq2Seq.from_pretrained(
                    str(local_path),
                    local_files_only=True,
                    trust_remote_code=False,
                    dtype=torch_dtype,
                )
            except Exception:
                from transformers import AutoModelForCTC

                model_obj = AutoModelForCTC.from_pretrained(
                    str(local_path),
                    local_files_only=True,
                    trust_remote_code=False,
                    dtype=torch_dtype,
                )
        else:
            tokenizer = AutoTokenizer.from_pretrained(
                str(local_path),
                local_files_only=True,
                trust_remote_code=False,
            )
            if tokenizer.pad_token is None and tokenizer.eos_token is not None:
                tokenizer.pad_token = tokenizer.eos_token

            if task in ("text-classification", "sentiment-analysis"):
                model_obj = AutoModelForSequenceClassification.from_pretrained(
                    str(local_path),
                    local_files_only=True,
                    trust_remote_code=False,
                    dtype=torch_dtype,
                )
            elif task == "text-generation":
                model_obj = AutoModelForCausalLM.from_pretrained(
                    str(local_path),
                    local_files_only=True,
                    trust_remote_code=False,
                    dtype=torch_dtype,
                )
            elif task == "summarization":
                try:
                    model_obj = AutoModelForSeq2SeqLM.from_pretrained(
                        str(local_path),
                        local_files_only=True,
                        trust_remote_code=False,
                        dtype=torch_dtype,
                    )
                except Exception:
                    model_obj = AutoModelForCausalLM.from_pretrained(
                        str(local_path),
                        local_files_only=True,
                        trust_remote_code=False,
                        dtype=torch_dtype,
                    )
            else:
                model_obj = AutoModel.from_pretrained(
                    str(local_path),
                    local_files_only=True,
                    trust_remote_code=False,
                    dtype=torch_dtype,
                )

        model_obj.eval()
        if device != "cpu":
            model_obj.to(device)

        return {
            "model": model_obj,
            "tokenizer": tokenizer,
            "processor": processor,
            "config": hf_config,
        }


ENGINE_ADAPTERS: Dict[str, BaseRuntimeAdapter] = {
    "transformers": TransformersRuntimeAdapter(),
    "pytorch": TransformersRuntimeAdapter(),
}


class ModelRuntimeManager:
    """Thread-safe model runtime orchestrator enforcing memory limits & clean unloading."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._loaded: Dict[int, LoadedModelHandle] = {}

    def _get_limits(self, db: Session) -> Dict[str, float]:
        def _val(key: str, default: float) -> float:
            row = db.query(AIPlatformSetting).filter(AIPlatformSetting.key == key).first()
            if row:
                try:
                    return float(row.value)
                except ValueError:
                    pass
            return default

        return {
            "max_loaded_models": _val("max_loaded_models", float(settings.AI_MAX_LOADED_MODELS)),
            "max_memory_ratio": _val("max_memory_ratio", float(settings.AI_MAX_MEMORY_RATIO)),
            "min_free_ram_mb": _val("min_free_ram_mb", float(settings.AI_MIN_FREE_RAM_MB)),
        }

    def get_loaded_handle(self, model_id: int) -> Optional[LoadedModelHandle]:
        with self._lock:
            return self._loaded.get(model_id)

    def list_loaded_handles(self) -> List[LoadedModelHandle]:
        with self._lock:
            return list(self._loaded.values())

    def validate_runtime_config(
        self,
        *,
        device: str,
        dtype: str,
        runtime_engine: str,
        hw: Dict[str, Any],
    ) -> tuple[str, str, str]:
        engine = (runtime_engine or "transformers").strip().lower()
        if engine not in ENGINE_ADAPTERS:
            raise ValueError(
                f"Runtime engine '{engine}' is not currently enabled. Available adapters: {', '.join(ENGINE_ADAPTERS.keys())}"
            )
        if engine in ("transformers", "pytorch") and not hw.get("torch_available"):
            raise RuntimeError(
                f"PyTorch runtime unavailable on host: {hw.get('torch_error') or 'torch not installed'}"
            )

        req_dev = (device or "auto").strip().lower()
        if req_dev == "auto":
            resolved_dev = "cuda:0" if hw.get("cuda_available") else "cpu"
        elif req_dev.startswith("cuda"):
            if not hw.get("cuda_available"):
                raise ValueError("CUDA GPU execution requested, but no compatible CUDA GPU is available on this host.")
            resolved_dev = req_dev if ":" in req_dev else "cuda:0"
        elif req_dev == "mps":
            if not hw.get("mps_available"):
                raise ValueError("Apple MPS execution requested, but MPS is not available on this host.")
            resolved_dev = "mps"
        elif req_dev == "cpu":
            resolved_dev = "cpu"
        else:
            raise ValueError(f"Unsupported execution device '{device}'")

        req_dtype = (dtype or "auto").strip().lower()
        if req_dtype == "auto":
            resolved_dtype = "float16" if resolved_dev.startswith("cuda") else "float32"
        elif req_dtype in ("float32", "fp32"):
            resolved_dtype = "float32"
        elif req_dtype in ("float16", "fp16"):
            if resolved_dev == "cpu":
                # Avoid silent failures on CPU ops without FP16 kernel support
                raise ValueError("float16 is not supported for general CPU execution; select float32 or auto.")
            resolved_dtype = "float16"
        elif req_dtype in ("bfloat16", "bf16"):
            resolved_dtype = "bfloat16"
        else:
            raise ValueError(f"Unsupported data type '{dtype}'")

        return engine, resolved_dev, resolved_dtype

    def update_configuration(
        self,
        db: Session,
        model_id: int,
        updates: Dict[str, Any],
        employee_id: Optional[int] = None,
    ) -> ModelConfiguration:
        model = model_registry_service.get_model_or_404(db, model_id)
        cfg = model_registry_service.ensure_default_config(db, model)
        hw = detect_hardware_capabilities()

        next_engine = updates.get("runtime_engine") or cfg.runtime_engine
        next_device = updates.get("device") or cfg.device
        next_dtype = updates.get("dtype") or cfg.dtype
        self.validate_runtime_config(
            device=next_device,
            dtype=next_dtype,
            runtime_engine=next_engine,
            hw=hw,
        )

        for field_name in (
            "runtime_engine",
            "device",
            "dtype",
            "batch_size",
            "max_sequence_length",
            "max_new_tokens",
            "temperature",
            "top_p",
            "max_concurrency",
        ):
            if field_name in updates and updates[field_name] is not None:
                setattr(cfg, field_name, updates[field_name])

        cfg.updated_by = employee_id
        db.commit()
        db.refresh(cfg)

        # Apply live concurrency/generation tuning if currently loaded
        handle = self.get_loaded_handle(model_id)
        if handle is not None:
            handle.batch_size = cfg.batch_size
            handle.max_sequence_length = cfg.max_sequence_length
            handle.max_new_tokens = cfg.max_new_tokens
            handle.temperature = cfg.temperature
            handle.top_p = cfg.top_p
            if handle.max_concurrency != cfg.max_concurrency:
                handle.max_concurrency = cfg.max_concurrency
                handle.semaphore = threading.Semaphore(max(1, cfg.max_concurrency))

        return cfg

    def load_model(
        self,
        db: Session,
        model_id: int,
        *,
        version_id: Optional[int] = None,
        device: Optional[str] = None,
        dtype: Optional[str] = None,
        runtime_engine: Optional[str] = None,
        employee_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        model = model_registry_service.get_model_or_404(db, model_id)

        with self._lock:
            existing = self._loaded.get(model_id)
            if existing is not None and not existing.unloading:
                return self.get_runtime_status(db, model_id)

        if model.status == "Archived":
            raise RuntimeError("Cannot load an archived model. Restore it first.")
        if model.status in ("Queued", "Downloading", "Verifying"):
            raise RuntimeError("Cannot load model while download/verification is still in progress.")
        if not model.local_path:
            raise ValueError("Model has not been downloaded or imported locally yet.")

        local_path = Path(model.local_path).resolve()
        if not local_path.exists() or not local_path.is_dir():
            model.status = "Unavailable"
            model.last_error = f"Model directory missing on disk: {local_path}"
            db.commit()
            raise FileNotFoundError(model.last_error)

        if model.requires_trust_remote_code and not settings.AI_ALLOW_TRUST_REMOTE_CODE:
            raise PermissionError(
                "Model repository requires custom Python execution (trust_remote_code), which is disabled by security policy."
            )

        cfg = model_registry_service.ensure_default_config(db, model)
        hw = detect_hardware_capabilities()
        engine_name, resolved_device, resolved_dtype = self.validate_runtime_config(
            device=device or cfg.device,
            dtype=dtype or cfg.dtype,
            runtime_engine=runtime_engine or cfg.runtime_engine or model.runtime_engine,
            hw=hw,
        )

        # Resource & safety checks
        limits = self._get_limits(db)
        with self._lock:
            if len(self._loaded) >= int(limits["max_loaded_models"]):
                raise MemoryError(
                    f"Maximum loaded model limit ({int(limits['max_loaded_models'])}) reached. Unload an idle model first."
                )

        disk_mb = max(10.0, storage_manager.dir_size_bytes(local_path) / (1024 * 1024))
        estimated_ram_mb = round(disk_mb * (1.7 if resolved_dtype == "float32" else 1.2), 2)
        vm = psutil.virtual_memory()
        avail_mb = vm.available / (1024 * 1024)
        total_mb = vm.total / (1024 * 1024)
        projected_used_ratio = ((vm.used / (1024 * 1024)) + estimated_ram_mb) / max(1.0, total_mb)

        if (avail_mb - estimated_ram_mb) < limits["min_free_ram_mb"] or projected_used_ratio > limits["max_memory_ratio"]:
            raise MemoryError(
                f"Insufficient RAM to safely load '{model.repo_id}' "
                f"(estimated={estimated_ram_mb:.0f} MB, available={avail_mb:.0f} MB, "
                f"min_free_guard={limits['min_free_ram_mb']:.0f} MB)."
            )

        supported_tasks = json.loads(model.supported_tasks_json or "[]")
        primary_task = model.pipeline_task or (supported_tasks[0] if supported_tasks else "text-classification")

        session_uuid = uuid.uuid4().hex
        rt_session = ModelRuntimeSession(
            session_uuid=session_uuid,
            model_id=model.id,
            version_id=version_id or model.active_version_id,
            revision=model.active_revision,
            runtime_engine=engine_name,
            device=resolved_device,
            dtype=resolved_dtype,
            status="Loading",
            estimated_ram_mb=estimated_ram_mb,
            loaded_by=employee_id,
        )
        model.status = "Loading"
        model.last_error = None
        db.add(rt_session)
        db.commit()
        db.refresh(rt_session)

        adapter = ENGINE_ADAPTERS[engine_name]
        t0 = time.monotonic()
        try:
            loaded_bundle = adapter.load(
                local_path=local_path,
                task=primary_task,
                device=resolved_device,
                dtype=resolved_dtype,
                config=cfg,
            )
            load_ms = round((time.monotonic() - t0) * 1000.0, 2)

            handle = LoadedModelHandle(
                model_id=model.id,
                repo_id=model.repo_id,
                revision=model.active_revision or "main",
                version_id=rt_session.version_id,
                session_uuid=session_uuid,
                runtime_engine=engine_name,
                device=resolved_device,
                dtype=resolved_dtype,
                pipeline_task=primary_task,
                supported_tasks=supported_tasks or [primary_task],
                model_obj=loaded_bundle["model"],
                tokenizer_obj=loaded_bundle.get("tokenizer"),
                processor_obj=loaded_bundle.get("processor"),
                config_obj=loaded_bundle.get("config"),
                max_concurrency=max(1, cfg.max_concurrency),
                batch_size=max(1, cfg.batch_size),
                max_sequence_length=max(16, cfg.max_sequence_length),
                max_new_tokens=max(1, cfg.max_new_tokens),
                temperature=float(cfg.temperature),
                top_p=float(cfg.top_p),
                estimated_ram_mb=estimated_ram_mb,
                load_duration_ms=load_ms,
                semaphore=threading.Semaphore(max(1, cfg.max_concurrency)),
            )

            with self._lock:
                if model.id in self._loaded:
                    # Safety guard against parallel duplicate load race
                    adapter.unload(handle)
                    rt_session.status = "Unloaded"
                    rt_session.unloaded_at = datetime.utcnow()
                    db.commit()
                    return self.get_runtime_status(db, model.id)
                self._loaded[model.id] = handle

            rt_session.status = "Loaded"
            rt_session.load_duration_ms = load_ms
            model.status = "Loaded"
            model.last_error = None
            db.add(
                AuditLog(
                    employee_id=employee_id,
                    action="LOAD_AI_MODEL",
                    resource=f"AI_MODEL:{model.repo_id}",
                    details=json.dumps(
                        {
                            "session_uuid": session_uuid,
                            "device": resolved_device,
                            "dtype": resolved_dtype,
                            "load_duration_ms": load_ms,
                        }
                    ),
                )
            )
            db.commit()
            logger.info(
                "Loaded AI model %s on %s (%s) in %.1f ms",
                model.repo_id,
                resolved_device,
                resolved_dtype,
                load_ms,
            )
            return self.get_runtime_status(db, model.id)

        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {str(exc)[:400]}"
            logger.error("Failed loading AI model %s: %s", model.repo_id, err_msg)
            rt_session.status = "Failed"
            rt_session.error_message = err_msg
            rt_session.unloaded_at = datetime.utcnow()
            model.status = "Failed"
            model.last_error = err_msg
            db.commit()
            raise RuntimeError(err_msg) from exc

    def unload_model(
        self,
        db: Session,
        model_id: int,
        *,
        wait_timeout_sec: float = 15.0,
        employee_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        model = model_registry_service.get_model_or_404(db, model_id)
        with self._lock:
            handle = self._loaded.get(model_id)
            if handle is None:
                # Reconcile stale DB state if server restarted while marked Loaded
                if model.status in ("Loading", "Loaded", "Running", "Unloading"):
                    model.status = "Installed" if model.local_path and Path(model.local_path).exists() else "Discovered"
                db.query(ModelRuntimeSession).filter(
                    ModelRuntimeSession.model_id == model_id,
                    ModelRuntimeSession.status.in_(["Loading", "Loaded", "Running", "Unloading"]),
                ).update({"status": "Unloaded", "unloaded_at": datetime.utcnow()}, synchronize_session=False)
                db.commit()
                return self.get_runtime_status(db, model_id)
            handle.unloading = True

        model.status = "Unloading"
        db.commit()

        # Wait briefly for in-flight inference requests to drain
        deadline = time.monotonic() + wait_timeout_sec
        while time.monotonic() < deadline:
            with handle.lock:
                if handle.active_requests <= 0:
                    break
            time.sleep(0.05)

        adapter = ENGINE_ADAPTERS.get(handle.runtime_engine)
        if adapter:
            adapter.unload(handle)

        with self._lock:
            self._loaded.pop(model_id, None)

        gc.collect()
        try:
            torch = _import_torch()
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

        db.query(ModelRuntimeSession).filter(
            ModelRuntimeSession.session_uuid == handle.session_uuid
        ).update(
            {
                "status": "Unloaded",
                "active_requests": 0,
                "inference_count": handle.inference_count,
                "failure_count": handle.failure_count,
                "unloaded_at": datetime.utcnow(),
            },
            synchronize_session=False,
        )
        model.status = "Installed" if model.local_path and Path(model.local_path).exists() else "Unavailable"
        db.add(
            AuditLog(
                employee_id=employee_id,
                action="UNLOAD_AI_MODEL",
                resource=f"AI_MODEL:{model.repo_id}",
                details=json.dumps({"session_uuid": handle.session_uuid}),
            )
        )
        db.commit()
        logger.info("Unloaded AI model %s cleanly", model.repo_id)
        return self.get_runtime_status(db, model_id)

    def unload_all(self) -> None:
        with self._lock:
            ids = list(self._loaded.keys())
        if not ids:
            return
        from ...database import SessionLocal

        db = SessionLocal()
        try:
            for mid in ids:
                try:
                    self.unload_model(db, mid, wait_timeout_sec=3.0)
                except Exception as exc:
                    logger.warning("Cleanup unload warning for model id=%s: %s", mid, exc)
        finally:
            db.close()

    def get_runtime_status(self, db: Session, model_id: int) -> Dict[str, Any]:
        model = model_registry_service.get_model_or_404(db, model_id)
        handle = self.get_loaded_handle(model_id)
        if handle is not None:
            lats = sorted(handle.latencies_ms[-200:])
            avg_lat = round(sum(lats) / len(lats), 2) if lats else 0.0
            p95_lat = round(lats[min(len(lats) - 1, int(0.95 * (len(lats) - 1)))], 2) if lats else 0.0
            return {
                "model_id": model.id,
                "repo_id": model.repo_id,
                "loaded": True,
                "status": "Unloading" if handle.unloading else ("Running" if handle.active_requests > 0 else "Loaded"),
                "session_uuid": handle.session_uuid,
                "runtime_engine": handle.runtime_engine,
                "device": handle.device,
                "dtype": handle.dtype,
                "load_duration_ms": handle.load_duration_ms,
                "estimated_ram_mb": handle.estimated_ram_mb,
                "active_requests": handle.active_requests,
                "inference_count": handle.inference_count,
                "failure_count": handle.failure_count,
                "avg_latency_ms": avg_lat,
                "p95_latency_ms": p95_lat,
                "loaded_at": handle.loaded_at.isoformat(),
            }
        return {
            "model_id": model.id,
            "repo_id": model.repo_id,
            "loaded": False,
            "status": model.status,
            "session_uuid": None,
            "runtime_engine": model.runtime_engine,
            "device": None,
            "dtype": None,
            "load_duration_ms": None,
            "estimated_ram_mb": None,
            "active_requests": 0,
            "inference_count": 0,
            "failure_count": 0,
            "avg_latency_ms": 0.0,
            "p95_latency_ms": 0.0,
            "loaded_at": None,
        }


model_runtime_manager = ModelRuntimeManager()
