"""Real Hardware, Runtime, and Download Resource Monitoring Service (Phase 7)."""
from __future__ import annotations

import math
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
import psutil
from sqlalchemy import func
from sqlalchemy.orm import Session

from ...database import SessionLocal
from ...logging_config import logger
from ...models.ai_platform import (
    AIModel,
    ModelDownloadJob,
    ModelInferenceRecord,
    ModelResourceSnapshot,
)
from .runtime_manager import detect_hardware_capabilities, model_runtime_manager
from .storage_manager import storage_manager


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(float(s[int(k)]), 2)
    return round(float(s[f] * (c - k) + s[c] * (k - f)), 2)


_HAS_NVIDIA_SMI = bool(shutil.which("nvidia-smi"))


def _probe_nvidia_smi() -> Optional[Dict[str, Any]]:
    """Query real GPU metrics via nvidia-smi if present; never fabricate GPU stats."""
    if not _HAS_NVIDIA_SMI:
        return None
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,memory.total,memory.used",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        first_line = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first_line.split(",")]
        if len(parts) < 4:
            return None
        return {
            "gpu_available": True,
            "gpu_name": parts[0],
            "gpu_utilization_pct": float(parts[1]),
            "vram_total_mb": float(parts[2]),
            "vram_used_mb": float(parts[3]),
        }
    except Exception:
        return None


class ResourceMonitorService:
    """Collects and persists real CPU, RAM, GPU (when supported), disk, and runtime telemetry."""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start_background_sampler(self, interval_sec: float = 30.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.wait(interval_sec):
                db = SessionLocal()
                try:
                    self.capture_snapshot(db, persist=True)
                except Exception as exc:
                    logger.debug("Resource snapshot sampler warning: %s", exc)
                finally:
                    db.close()

        self._thread = threading.Thread(target=_loop, name="vcamp-ai-resource-sampler", daemon=True)
        self._thread.start()

    def stop_background_sampler(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def collect_live_metrics(self, db: Session) -> Dict[str, Any]:
        hw = detect_hardware_capabilities()
        cpu_pct = float(psutil.cpu_percent(interval=None))
        vm = psutil.virtual_memory()
        storage = storage_manager.get_storage_stats(db=db)

        gpu_info: Dict[str, Any] = {
            "gpu_available": bool(hw.get("cuda_available")),
            "gpu_name": hw.get("gpu_name"),
            "gpu_utilization_pct": None,
            "vram_total_mb": hw.get("vram_total_mb"),
            "vram_used_mb": None,
            "status_note": "No NVIDIA CUDA GPU detected; CPU execution active." if not hw.get("cuda_available") else "CUDA GPU detected",
        }
        smi = _probe_nvidia_smi()
        if smi:
            gpu_info.update(smi)
            gpu_info["status_note"] = "NVIDIA GPU metrics active via nvidia-smi"
        elif hw.get("cuda_available"):
            try:
                import torch

                gpu_info["vram_used_mb"] = round(torch.cuda.memory_allocated(0) / (1024 * 1024), 2)
            except Exception:
                pass

        loaded_handles = model_runtime_manager.list_loaded_handles()
        active_inferences = sum(h.active_requests for h in loaded_handles)

        active_dl_jobs = (
            db.query(ModelDownloadJob)
            .filter(ModelDownloadJob.status.in_(["Queued", "Downloading", "Verifying"]))
            .all()
        )
        failed_dl_count = db.query(func.count(ModelDownloadJob.id)).filter(ModelDownloadJob.status == "Failed").scalar() or 0
        total_dl_count = db.query(func.count(ModelDownloadJob.id)).scalar() or 0

        since_24h = datetime.utcnow() - timedelta(hours=24)
        inf_rows = (
            db.query(ModelInferenceRecord.duration_ms, ModelInferenceRecord.status)
            .filter(ModelInferenceRecord.created_at >= since_24h)
            .all()
        )
        all_lats = [float(r[0]) for r in inf_rows if r[0] is not None]
        inf_failures = sum(1 for r in inf_rows if r[1] != "success")

        runtime_models = [
            {
                "model_id": h.model_id,
                "repo_id": h.repo_id,
                "device": h.device,
                "dtype": h.dtype,
                "runtime_engine": h.runtime_engine,
                "load_duration_ms": h.load_duration_ms,
                "estimated_ram_mb": h.estimated_ram_mb,
                "active_requests": h.active_requests,
                "inference_count": h.inference_count,
                "failure_count": h.failure_count,
                "avg_latency_ms": round(sum(h.latencies_ms) / len(h.latencies_ms), 2) if h.latencies_ms else 0.0,
                "p95_latency_ms": _percentile(h.latencies_ms, 95),
            }
            for h in loaded_handles
        ]

        return {
            "timestamp": datetime.utcnow().isoformat(),
            "hardware": {
                "os": hw["os"],
                "arch": hw["arch"],
                "cpu_cores_logical": hw["cpu_cores_logical"],
                "cpu_cores_physical": hw["cpu_cores_physical"],
                "cpu_percent": round(cpu_pct, 1),
                "ram_total_mb": round(vm.total / (1024 * 1024), 2),
                "ram_used_mb": round(vm.used / (1024 * 1024), 2),
                "ram_available_mb": round(vm.available / (1024 * 1024), 2),
                "ram_percent": round(float(vm.percent), 1),
                "gpu": gpu_info,
                "supported_devices": hw["supported_devices"],
                "available_engines": hw["available_engines"],
                "torch_available": hw["torch_available"],
                "torch_error": hw["torch_error"],
                "transformers_available": hw["transformers_available"],
                "asr_dependencies_installed": hw["asr_dependencies_installed"],
            },
            "storage": storage,
            "runtime": {
                "loaded_models_count": len(loaded_handles),
                "active_inference_requests": active_inferences,
                "inference_count_24h": len(inf_rows),
                "inference_failures_24h": inf_failures,
                "avg_inference_latency_ms": round(sum(all_lats) / len(all_lats), 2) if all_lats else 0.0,
                "p95_inference_latency_ms": _percentile(all_lats, 95),
                "loaded_models": runtime_models,
            },
            "downloads": {
                "active_count": len(active_dl_jobs),
                "failed_count": int(failed_dl_count),
                "total_jobs": int(total_dl_count),
                "active_jobs": [
                    {
                        "job_uuid": j.job_uuid,
                        "repo_id": j.repo_id,
                        "status": j.status,
                        "progress_pct": round(float(j.progress_pct or 0.0), 2),
                        "current_file": j.current_file,
                    }
                    for j in active_dl_jobs
                ],
            },
        }

    def capture_snapshot(self, db: Session, persist: bool = True) -> Dict[str, Any]:
        metrics = self.collect_live_metrics(db)
        if persist:
            hw = metrics["hardware"]
            gpu = hw["gpu"]
            st = metrics["storage"]
            rt = metrics["runtime"]
            dl = metrics["downloads"]
            snap = ModelResourceSnapshot(
                cpu_percent=hw["cpu_percent"],
                ram_total_mb=hw["ram_total_mb"],
                ram_used_mb=hw["ram_used_mb"],
                ram_available_mb=hw["ram_available_mb"],
                ram_percent=hw["ram_percent"],
                gpu_available=bool(gpu["gpu_available"]),
                gpu_name=gpu.get("gpu_name"),
                gpu_utilization_pct=gpu.get("gpu_utilization_pct"),
                vram_total_mb=gpu.get("vram_total_mb"),
                vram_used_mb=gpu.get("vram_used_mb"),
                disk_total_gb=st["disk_total_gb"],
                disk_free_gb=st["disk_free_gb"],
                model_storage_mb=st["total_model_storage_mb"],
                loaded_models_count=rt["loaded_models_count"],
                active_downloads_count=dl["active_count"],
                active_inferences_count=rt["active_inference_requests"],
            )
            db.add(snap)
            db.commit()
        return metrics

    def get_history(self, db: Session, limit: int = 60) -> List[Dict[str, Any]]:
        rows = (
            db.query(ModelResourceSnapshot)
            .order_by(ModelResourceSnapshot.captured_at.desc(), ModelResourceSnapshot.id.desc())
            .limit(max(1, min(limit, 500)))
            .all()
        )
        return [
            {
                "id": r.id,
                "cpu_percent": r.cpu_percent,
                "ram_used_mb": r.ram_used_mb,
                "ram_available_mb": r.ram_available_mb,
                "ram_percent": r.ram_percent,
                "gpu_available": r.gpu_available,
                "gpu_utilization_pct": r.gpu_utilization_pct,
                "vram_used_mb": r.vram_used_mb,
                "disk_free_gb": r.disk_free_gb,
                "model_storage_mb": r.model_storage_mb,
                "loaded_models_count": r.loaded_models_count,
                "active_downloads_count": r.active_downloads_count,
                "active_inferences_count": r.active_inferences_count,
                "captured_at": r.captured_at.isoformat(),
            }
            for r in reversed(rows)
        ]


resource_monitor_service = ResourceMonitorService()
