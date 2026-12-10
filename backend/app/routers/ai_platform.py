"""Universal AI Model Management & Execution Platform API Router (Phase 8)."""
from __future__ import annotations

import asyncio
import base64
import json
import math
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..auth.dependencies import get_current_employee, require_admin
from ..config import settings
from ..database import SessionLocal, get_db
from ..models.ai_platform import (
    AIModel,
    AIPlatformSetting,
    AIPlaygroundTestCase,
    ModelDownloadJob,
    ModelInferenceRecord,
    ModelRuntimeSession,
)
from ..models.user import AuditLog, Employee
from ..schemas.ai_platform import (
    AISettingsUpdateRequest,
    InferenceCompareRequest,
    InferenceRequest,
    LocalModelImportRequest,
    ModelConfigurationUpdate,
    ModelDownloadRequest,
    ModelLoadRequest,
    ModelRegisterRequest,
    ModelUpdateRequest,
    PlaygroundTestCaseCreate,
)
from ..services.ai.ai_config import mask_secret
from ..services.ai_platform import (
    SUPPORTED_TASKS,
    detect_hardware_capabilities,
    download_manager,
    hf_discovery_service,
    inference_engine,
    model_registry_service,
    model_runtime_manager,
    resource_monitor_service,
    serialize_download_job,
    serialize_model,
    storage_manager,
)
from ..services.ai_platform.hf_discovery_service import resolve_hf_token
from ..services.ai_platform.storage_manager import encrypt_secret

router = APIRouter(prefix="/ai", tags=["Universal AI Model Platform"])


def _handle_service_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ValueError):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    if isinstance(exc, (LookupError, FileNotFoundError)):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, MemoryError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, TimeoutError):
        return HTTPException(status_code=504, detail=str(exc))
    if isinstance(exc, ConnectionError):
        return HTTPException(status_code=503, detail=str(exc))
    if isinstance(exc, OSError):
        return HTTPException(status_code=507 if "space" in str(exc).lower() else 400, detail=str(exc))
    if isinstance(exc, RuntimeError):
        return HTTPException(status_code=409, detail=str(exc))
    return HTTPException(status_code=500, detail=f"{type(exc).__name__}: {str(exc)[:240]}")


# ==============================================================================
# HEALTH & OVERVIEW
# ==============================================================================


@router.get("/health")
def ai_platform_health(db: Session = Depends(get_db)):
    hw = detect_hardware_capabilities(fast_probe=True)
    installed_count = (
        db.query(AIModel)
        .filter(AIModel.status.in_(["Installed", "Loading", "Loaded", "Running", "Unloading"]))
        .count()
    )
    loaded_handles = model_runtime_manager.list_loaded_handles()
    active_downloads = (
        db.query(ModelDownloadJob)
        .filter(ModelDownloadJob.status.in_(["Queued", "Downloading", "Verifying"]))
        .count()
    )
    return {
        "status": "healthy" if hw["torch_available"] and hw["transformers_available"] else "degraded",
        "torch_available": hw["torch_available"],
        "torch_error": hw["torch_error"],
        "transformers_available": hw["transformers_available"],
        "supported_devices": hw["supported_devices"],
        "available_engines": hw["available_engines"],
        "supported_tasks": sorted(SUPPORTED_TASKS),
        "installed_models": installed_count,
        "loaded_models": len(loaded_handles),
        "active_downloads": active_downloads,
    }


@router.get("/overview")
def get_ai_overview(
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    total_registered = db.query(AIModel).count()
    installed_models = (
        db.query(AIModel)
        .filter(AIModel.status.in_(["Installed", "Loading", "Loaded", "Running", "Unloading"]))
        .count()
    )
    failed_models = db.query(AIModel).filter(AIModel.status == "Failed").count()
    recent_failures = (
        db.query(ModelInferenceRecord)
        .filter(ModelInferenceRecord.status != "success")
        .order_by(ModelInferenceRecord.created_at.desc())
        .limit(10)
        .all()
    )
    recent_dl_failures = (
        db.query(ModelDownloadJob)
        .filter(ModelDownloadJob.status == "Failed")
        .order_by(ModelDownloadJob.created_at.desc())
        .limit(5)
        .all()
    )
    resources = resource_monitor_service.collect_live_metrics(db)
    connectivity = hf_discovery_service.check_connectivity(db=db)
    return {
        "counts": {
            "total_registered": total_registered,
            "installed_models": installed_models,
            "loaded_models": resources["runtime"]["loaded_models_count"],
            "active_downloads": resources["downloads"]["active_count"],
            "failed_models": failed_models,
            "inference_count_24h": resources["runtime"]["inference_count_24h"],
            "inference_failures_24h": resources["runtime"]["inference_failures_24h"],
        },
        "connectivity": connectivity,
        "resources": resources,
        "recent_failures": [
            {
                "type": "inference",
                "id": r.request_id,
                "repo_id": r.repo_id,
                "task": r.task,
                "error": r.error_message,
                "timestamp": r.created_at.isoformat(),
            }
            for r in recent_failures
        ]
        + [
            {
                "type": "download",
                "id": j.job_uuid,
                "repo_id": j.repo_id,
                "task": "download",
                "error": j.error_message,
                "timestamp": j.created_at.isoformat(),
            }
            for j in recent_dl_failures
        ],
    }


@router.get("/connectivity")
def get_hf_connectivity(
    refresh: bool = False,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    return hf_discovery_service.check_connectivity(db=db, force=refresh)


# ==============================================================================
# PHASE 1: HUGGING FACE MODEL DISCOVERY
# ==============================================================================


@router.get("/models/search")
async def search_huggingface_models(
    q: Optional[str] = Query(default=None, max_length=150),
    task: Optional[str] = Query(default=None, max_length=80),
    library: Optional[str] = Query(default=None, max_length=60),
    framework: Optional[str] = Query(default=None, max_length=60),
    tags: Optional[str] = Query(default=None, max_length=250),
    sort: str = Query(default="downloads", pattern="^(downloads|likes|lastModified|trendingScore)$"),
    limit: int = Query(default=20, ge=1, le=50),
    page: int = Query(default=1, ge=1, le=20),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else None
    try:
        return await asyncio.to_thread(
            hf_discovery_service.search_models,
            query=q,
            task=task,
            library=library,
            framework=framework,
            tags=tag_list,
            sort=sort,
            limit=limit,
            page=page,
            db=db,
        )
    except Exception as exc:
        raise _handle_service_error(exc)


@router.get("/models/hub/{owner}/{repo_name}")
async def inspect_huggingface_model(
    owner: str,
    repo_name: str,
    revision: str = Query(default="main", max_length=120),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    try:
        return await asyncio.to_thread(
            hf_discovery_service.get_model_details,
            f"{owner}/{repo_name}",
            revision=revision,
            db=db,
            fetch_card=True,
        )
    except Exception as exc:
        raise _handle_service_error(exc)


# ==============================================================================
# PHASE 2: UNIVERSAL MODEL REGISTRY
# ==============================================================================


@router.get("/models/installed")
def list_installed_models(
    task: Optional[str] = None,
    loaded_only: bool = False,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    del current_employee
    items = model_registry_service.list_models(db, task_filter=task, installed_only=True)
    if loaded_only:
        items = [m for m in items if m.get("runtime") is not None]
    return {"items": items, "total": len(items)}


@router.get("/models")
def list_registered_models(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    task: Optional[str] = None,
    search: Optional[str] = None,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    items = model_registry_service.list_models(
        db,
        status_filter=status_filter,
        task_filter=task,
        search=search,
    )
    return {"items": items, "total": len(items)}


@router.post("/models/register", status_code=status.HTTP_201_CREATED)
async def register_model(
    payload: ModelRegisterRequest,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        model = await asyncio.to_thread(
            model_registry_service.register_from_huggingface,
            db,
            repo_id=payload.repo_id,
            revision=payload.revision,
            runtime_engine=payload.runtime_engine,
            sync_from_hub=payload.sync_from_hub,
            employee_id=current_employee.id,
        )
        return serialize_model(model)
    except Exception as exc:
        raise _handle_service_error(exc)


@router.post("/models/import-local", status_code=status.HTTP_201_CREATED)
def import_local_model(
    payload: LocalModelImportRequest,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        model = model_registry_service.import_local_model(
            db,
            local_path=payload.local_path,
            repo_id=payload.repo_id,
            name=payload.name,
            pipeline_task=payload.pipeline_task,
            runtime_engine=payload.runtime_engine,
            revision=payload.revision,
            copy_into_storage=payload.copy_into_storage,
            employee_id=current_employee.id,
        )
        return serialize_model(model)
    except Exception as exc:
        raise _handle_service_error(exc)


@router.get("/models/{model_id}")
def get_registered_model(
    model_id: int,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    try:
        model = model_registry_service.get_model_or_404(db, model_id)
        active_session = (
            db.query(ModelRuntimeSession)
            .filter(
                ModelRuntimeSession.model_id == model.id,
                ModelRuntimeSession.status.in_(["Loading", "Loaded", "Running", "Unloading"]),
            )
            .first()
        )
        data = serialize_model(model, active_session)
        data["runtime_live"] = model_runtime_manager.get_runtime_status(db, model.id)
        return data
    except Exception as exc:
        raise _handle_service_error(exc)


@router.patch("/models/{model_id}")
def update_registered_model(
    model_id: int,
    payload: ModelUpdateRequest,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        model = model_registry_service.update_model(
            db,
            model_id,
            name=payload.name,
            pipeline_task=payload.pipeline_task,
            supported_tasks=payload.supported_tasks,
            runtime_engine=payload.runtime_engine,
            active_version_id=payload.active_version_id,
            sync_from_hub=payload.sync_from_hub,
            employee_id=current_employee.id,
        )
        return serialize_model(model)
    except Exception as exc:
        raise _handle_service_error(exc)


@router.post("/models/{model_id}/archive")
def archive_registered_model(
    model_id: int,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        model = model_registry_service.archive_model(db, model_id, employee_id=current_employee.id)
        return serialize_model(model)
    except Exception as exc:
        raise _handle_service_error(exc)


@router.post("/models/{model_id}/restore")
def restore_registered_model(
    model_id: int,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        model = model_registry_service.restore_model(db, model_id, employee_id=current_employee.id)
        return serialize_model(model)
    except Exception as exc:
        raise _handle_service_error(exc)


@router.delete("/models/{model_id}")
def delete_registered_model(
    model_id: int,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        return model_registry_service.delete_model(db, model_id, employee_id=current_employee.id)
    except Exception as exc:
        raise _handle_service_error(exc)


# ==============================================================================
# PHASE 3: ASYNCHRONOUS MODEL DOWNLOAD ENGINE
# ==============================================================================


@router.post("/models/download", status_code=status.HTTP_202_ACCEPTED)
async def start_model_download(
    payload: ModelDownloadRequest,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        job = await asyncio.to_thread(
            download_manager.start_download,
            db,
            repo_id=payload.repo_id,
            revision=payload.revision,
            runtime_engine=payload.runtime_engine,
            employee_id=current_employee.id,
        )
        return serialize_download_job(job)
    except Exception as exc:
        raise _handle_service_error(exc)


@router.get("/downloads")
def list_download_jobs(
    limit: int = Query(default=50, ge=1, le=200),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    jobs = download_manager.list_jobs(db, limit=limit)
    return {"items": [serialize_download_job(j) for j in jobs], "total": len(jobs)}


@router.get("/downloads/{job_id}")
def get_download_job_status(
    job_id: str,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    try:
        job = download_manager.get_job(db, job_id)
        return serialize_download_job(job)
    except Exception as exc:
        raise _handle_service_error(exc)


@router.get("/downloads/{job_id}/stream")
async def stream_download_progress(
    job_id: str,
    current_employee: Employee = Depends(require_admin),
):
    del current_employee

    async def _event_stream():
        for _ in range(600):
            session = SessionLocal()
            try:
                job = download_manager.get_job(session, job_id)
                payload = serialize_download_job(job)
            except LookupError:
                yield f"event: error\ndata: {json.dumps({'detail': 'Download job not found'})}\n\n"
                return
            finally:
                session.close()

            yield f"data: {json.dumps(payload)}\n\n"
            if payload["status"] in ("Completed", "Failed", "Cancelled"):
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(_event_stream(), media_type="text/event-stream")


@router.post("/downloads/{job_id}/cancel")
def cancel_download_job(
    job_id: str,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        job = download_manager.cancel_download(db, job_id, employee_id=current_employee.id)
        return serialize_download_job(job)
    except Exception as exc:
        raise _handle_service_error(exc)


@router.post("/downloads/{job_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_download_job(
    job_id: str,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        job = await asyncio.to_thread(
            download_manager.retry_download,
            db,
            job_id,
            employee_id=current_employee.id,
        )
        return serialize_download_job(job)
    except Exception as exc:
        raise _handle_service_error(exc)


# ==============================================================================
# PHASE 4: MODEL RUNTIME, CONFIGURATION & LIFECYCLE
# ==============================================================================


@router.put("/models/{model_id}/config")
def update_model_configuration(
    model_id: int,
    payload: ModelConfigurationUpdate,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        cfg = model_runtime_manager.update_configuration(
            db,
            model_id,
            payload.model_dump(exclude_unset=True),
            employee_id=current_employee.id,
        )
        return {
            "model_id": cfg.model_id,
            "runtime_engine": cfg.runtime_engine,
            "device": cfg.device,
            "dtype": cfg.dtype,
            "batch_size": cfg.batch_size,
            "max_sequence_length": cfg.max_sequence_length,
            "max_new_tokens": cfg.max_new_tokens,
            "temperature": cfg.temperature,
            "top_p": cfg.top_p,
            "max_concurrency": cfg.max_concurrency,
        }
    except Exception as exc:
        raise _handle_service_error(exc)


@router.post("/models/{model_id}/load")
async def load_model_runtime(
    model_id: int,
    payload: Optional[ModelLoadRequest] = None,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    req = payload or ModelLoadRequest()
    try:
        return await asyncio.to_thread(
            model_runtime_manager.load_model,
            db,
            model_id,
            version_id=req.version_id,
            device=req.device,
            dtype=req.dtype,
            runtime_engine=req.runtime_engine,
            employee_id=current_employee.id,
        )
    except Exception as exc:
        raise _handle_service_error(exc)


@router.post("/models/{model_id}/unload")
async def unload_model_runtime(
    model_id: int,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        return await asyncio.to_thread(
            model_runtime_manager.unload_model,
            db,
            model_id,
            employee_id=current_employee.id,
        )
    except Exception as exc:
        raise _handle_service_error(exc)


@router.get("/models/{model_id}/status")
def get_model_runtime_status(
    model_id: int,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    try:
        return model_runtime_manager.get_runtime_status(db, model_id)
    except Exception as exc:
        raise _handle_service_error(exc)


# ==============================================================================
# PHASE 5 & 6: UNIVERSAL INFERENCE & PLAYGROUND
# ==============================================================================


@router.post("/inference")
async def run_universal_inference(
    payload: InferenceRequest,
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    try:
        return await asyncio.to_thread(
            inference_engine.execute,
            db,
            model_id=payload.model_id,
            repo_id=payload.repo_id,
            task=payload.task,
            inputs=payload.inputs,
            text=payload.text,
            texts=payload.texts,
            image_base64=payload.image_base64,
            audio_base64=payload.audio_base64,
            parameters=payload.parameters,
            caller_module=payload.caller_module,
            employee_id=current_employee.id,
            store_input=payload.store_input,
        )
    except Exception as exc:
        raise _handle_service_error(exc)


@router.post("/inference/upload")
async def run_media_inference(
    model_id: int = Form(...),
    task: str = Form(...),
    parameters_json: str = Form(default="{}"),
    file: UploadFile = File(...),
    current_employee: Employee = Depends(get_current_employee),
    db: Session = Depends(get_db),
):
    raw = await file.read(15 * 1024 * 1024 + 1)
    if len(raw) > 15 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Uploaded media file exceeds 15 MB limit.")
    b64 = base64.b64encode(raw).decode("ascii")
    try:
        params = json.loads(parameters_json or "{}")
    except json.JSONDecodeError:
        params = {}

    is_audio = task.strip().lower() == "automatic-speech-recognition"
    try:
        return await asyncio.to_thread(
            inference_engine.execute,
            db,
            model_id=model_id,
            task=task,
            image_base64=None if is_audio else b64,
            audio_base64=b64 if is_audio else None,
            parameters=params,
            caller_module="playground_upload",
            employee_id=current_employee.id,
            store_input=False,
        )
    except Exception as exc:
        raise _handle_service_error(exc)


@router.post("/inference/compare")
async def compare_models_inference(
    payload: InferenceCompareRequest,
    current_employee: Employee = Depends(require_admin),
):
    """Execute parallel inference across 2-4 compatible models with isolated DB sessions and partial-failure support."""
    unique_ids = list(dict.fromkeys(payload.model_ids))
    if len(unique_ids) < 2:
        raise HTTPException(status_code=400, detail="Select at least 2 distinct models for comparison.")

    def _run_one(mid: int) -> Dict[str, Any]:
        session = SessionLocal()
        try:
            res = inference_engine.execute(
                session,
                model_id=mid,
                task=payload.task,
                inputs=payload.inputs,
                text=payload.text,
                texts=payload.texts,
                image_base64=payload.image_base64,
                audio_base64=payload.audio_base64,
                parameters=payload.parameters,
                caller_module="playground_compare",
                employee_id=current_employee.id,
                store_input=payload.store_input,
            )
            return {"model_id": mid, "status": "success", "result": res, "error": None}
        except Exception as exc:
            return {"model_id": mid, "status": "failed", "result": None, "error": str(exc)}
        finally:
            session.close()

    t0 = time.monotonic()
    results = await asyncio.gather(*[asyncio.to_thread(_run_one, mid) for mid in unique_ids])
    total_wall_ms = round((time.monotonic() - t0) * 1000.0, 2)
    success_count = sum(1 for r in results if r["status"] == "success")
    return {
        "task": payload.task,
        "total_models": len(unique_ids),
        "success_count": success_count,
        "failed_count": len(unique_ids) - success_count,
        "wall_time_ms": total_wall_ms,
        "results": results,
    }


@router.get("/inference/history")
def get_inference_history(
    model_id: Optional[int] = None,
    task: Optional[str] = None,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    caller_module: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    q = db.query(ModelInferenceRecord)
    if model_id is not None:
        q = q.filter(ModelInferenceRecord.model_id == model_id)
    if task and task.lower() != "all":
        q = q.filter(ModelInferenceRecord.task == task)
    if status_filter and status_filter.lower() != "all":
        q = q.filter(ModelInferenceRecord.status == status_filter)
    if caller_module and caller_module.lower() != "all":
        q = q.filter(ModelInferenceRecord.caller_module == caller_module.strip())
    if date_from:
        try:
            dt_from = datetime.fromisoformat(date_from.replace("Z", "+00:00")).replace(tzinfo=None)
            q = q.filter(ModelInferenceRecord.created_at >= dt_from)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_from ISO format")
    if date_to:
        try:
            dt_to = datetime.fromisoformat(date_to.replace("Z", "+00:00")).replace(tzinfo=None)
            if len(date_to.strip()) <= 10:
                dt_to = dt_to + timedelta(days=1)
            q = q.filter(ModelInferenceRecord.created_at <= dt_to)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date_to ISO format")

    # Compute accurate analytics over the filtered dataset (never count failures as success)
    all_meta = q.with_entities(
        ModelInferenceRecord.status,
        ModelInferenceRecord.duration_ms,
        ModelInferenceRecord.repo_id,
    ).all()
    total = len(all_meta)
    success_rows = [r for r in all_meta if r[0] == "success"]
    failed_count = total - len(success_rows)
    success_lats = sorted(float(r[1]) for r in success_rows if r[1] is not None)
    avg_lat = round(sum(success_lats) / len(success_lats), 2) if success_lats else 0.0
    if success_lats:
        k = (len(success_lats) - 1) * 0.95
        f = math.floor(k)
        c = math.ceil(k)
        p95_val = success_lats[int(k)] if f == c else success_lats[f] * (c - k) + success_lats[c] * (k - f)
        p95_lat = round(p95_val, 2)
    else:
        p95_lat = 0.0
    per_model: Dict[str, Dict[str, Any]] = {}
    for st, dur, repo in all_meta:
        bucket = per_model.setdefault(repo, {"repo_id": repo, "total": 0, "success": 0, "failed": 0})
        bucket["total"] += 1
        if st == "success":
            bucket["success"] += 1
        else:
            bucket["failed"] += 1

    rows = (
        q.order_by(ModelInferenceRecord.created_at.desc(), ModelInferenceRecord.id.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    return {
        "total": total,
        "analytics": {
            "total": total,
            "success_count": len(success_rows),
            "failed_count": failed_count,
            "success_rate_pct": round((len(success_rows) / total) * 100.0, 2) if total else 0.0,
            "avg_latency_ms": avg_lat,
            "p95_latency_ms": p95_lat,
            "per_model_usage": sorted(per_model.values(), key=lambda x: x["total"], reverse=True),
        },
        "items": [
            {
                "id": r.id,
                "request_id": r.request_id,
                "model_id": r.model_id,
                "repo_id": r.repo_id,
                "revision": r.revision,
                "runtime_engine": r.runtime_engine,
                "device": r.device,
                "task": r.task,
                "caller_module": r.caller_module,
                "employee_id": r.employee_id,
                "status": r.status,
                "duration_ms": r.duration_ms,
                "batch_size": r.batch_size,
                "input_char_count": r.input_char_count,
                "input_sha256": r.input_sha256,
                "input_preview": r.input_preview,
                "output_summary": json.loads(r.output_summary_json) if r.output_summary_json else None,
                "confidence": r.confidence,
                "error_message": r.error_message,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


@router.get("/playground/test-cases")
def list_playground_test_cases(
    task: Optional[str] = None,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    q = db.query(AIPlaygroundTestCase)
    if task and task.lower() != "all":
        q = q.filter(AIPlaygroundTestCase.task == task)
    rows = q.order_by(AIPlaygroundTestCase.created_at.desc()).limit(100).all()
    return {
        "items": [
            {
                "id": t.id,
                "name": t.name,
                "model_id": t.model_id,
                "task": t.task,
                "input_payload": json.loads(t.input_payload_json or "{}"),
                "params": json.loads(t.params_json or "{}"),
                "expected_label": t.expected_label,
                "created_at": t.created_at.isoformat(),
            }
            for t in rows
        ]
    }


@router.post("/playground/test-cases", status_code=status.HTTP_201_CREATED)
def create_playground_test_case(
    payload: PlaygroundTestCaseCreate,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    tc = AIPlaygroundTestCase(
        name=payload.name.strip(),
        model_id=payload.model_id,
        task=payload.task.strip(),
        input_payload_json=json.dumps(payload.input_payload),
        params_json=json.dumps(payload.params),
        expected_label=payload.expected_label,
        created_by=current_employee.id,
    )
    db.add(tc)
    db.commit()
    db.refresh(tc)
    return {
        "id": tc.id,
        "name": tc.name,
        "model_id": tc.model_id,
        "task": tc.task,
        "input_payload": payload.input_payload,
        "params": payload.params,
        "expected_label": tc.expected_label,
        "created_at": tc.created_at.isoformat(),
    }


@router.delete("/playground/test-cases/{case_id}")
def delete_playground_test_case(
    case_id: int,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    tc = db.query(AIPlaygroundTestCase).filter(AIPlaygroundTestCase.id == case_id).first()
    if not tc:
        raise HTTPException(status_code=404, detail="Test case not found")
    db.delete(tc)
    db.commit()
    return {"deleted": True, "id": case_id}


# ==============================================================================
# PHASE 7: RESOURCE & PERFORMANCE MONITORING
# ==============================================================================


@router.get("/resources")
def get_ai_resources(
    snapshot: bool = False,
    include_history: bool = True,
    history_limit: int = Query(default=40, ge=1, le=200),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    live = resource_monitor_service.capture_snapshot(db, persist=snapshot)
    if include_history:
        live["history"] = resource_monitor_service.get_history(db, limit=history_limit)
    return live


@router.get("/resources/history")
def get_ai_resource_history(
    limit: int = Query(default=60, ge=1, le=500),
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    return {"items": resource_monitor_service.get_history(db, limit=limit)}


# ==============================================================================
# PHASE 11: SETTINGS & TOKEN MANAGEMENT (MASKED, ADMIN-ONLY)
# ==============================================================================


def _upsert_setting(db: Session, key: str, value: str, is_secret: bool, employee_id: int) -> None:
    row = db.query(AIPlatformSetting).filter(AIPlatformSetting.key == key).first()
    if row is None:
        row = AIPlatformSetting(key=key, value=value, is_secret=is_secret, updated_by=employee_id)
        db.add(row)
    else:
        row.value = value
        row.is_secret = is_secret
        row.updated_by = employee_id


@router.get("/settings")
def get_ai_platform_settings(
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    del current_employee
    token = resolve_hf_token(db)
    rows = {r.key: r.value for r in db.query(AIPlatformSetting).all()}
    storage = storage_manager.get_storage_stats(db=db)
    return {
        "hf_token_configured": bool(token),
        "hf_token_masked": mask_secret(token),
        "ai_storage_dir": storage["root_dir"],
        "storage_layout": storage,
        "max_loaded_models": int(float(rows.get("max_loaded_models", settings.AI_MAX_LOADED_MODELS))),
        "max_memory_ratio": float(rows.get("max_memory_ratio", settings.AI_MAX_MEMORY_RATIO)),
        "min_free_ram_mb": int(float(rows.get("min_free_ram_mb", settings.AI_MIN_FREE_RAM_MB))),
        "max_concurrent_downloads": int(float(rows.get("max_concurrent_downloads", settings.AI_MAX_CONCURRENT_DOWNLOADS))),
        "inference_timeout_sec": float(rows.get("inference_timeout_sec", settings.AI_INFERENCE_TIMEOUT_SEC)),
        "trust_remote_code_allowed": settings.AI_ALLOW_TRUST_REMOTE_CODE,
    }


@router.put("/settings")
def update_ai_platform_settings(
    payload: AISettingsUpdateRequest,
    current_employee: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
):
    changed_keys: List[str] = []
    if payload.clear_hf_token:
        db.query(AIPlatformSetting).filter(AIPlatformSetting.key == "hf_token").delete()
        changed_keys.append("hf_token(cleared)")
    elif payload.hf_token is not None and payload.hf_token.strip():
        _upsert_setting(db, "hf_token", encrypt_secret(payload.hf_token.strip()), True, current_employee.id)
        changed_keys.append("hf_token")

    if payload.ai_storage_dir is not None and payload.ai_storage_dir.strip():
        raw_dir = payload.ai_storage_dir.strip()
        resolved = Path(raw_dir).expanduser().resolve()
        lower = str(resolved).lower()
        if any(lower.startswith(bad) for bad in ("c:\\windows", "/etc", "/usr", "/bin", "/sbin")):
            raise HTTPException(status_code=400, detail="Forbidden storage path")
        storage_manager.ensure_layout(resolved)
        _upsert_setting(db, "ai_storage_dir", str(resolved), False, current_employee.id)
        changed_keys.append("ai_storage_dir")

    numeric_fields = {
        "max_loaded_models": payload.max_loaded_models,
        "max_memory_ratio": payload.max_memory_ratio,
        "min_free_ram_mb": payload.min_free_ram_mb,
        "max_concurrent_downloads": payload.max_concurrent_downloads,
        "inference_timeout_sec": payload.inference_timeout_sec,
    }
    for k, val in numeric_fields.items():
        if val is not None:
            _upsert_setting(db, k, str(val), False, current_employee.id)
            changed_keys.append(k)

    db.add(
        AuditLog(
            employee_id=current_employee.id,
            action="UPDATE_AI_PLATFORM_SETTINGS",
            resource="AI_PLATFORM_SETTINGS",
            details=json.dumps({"updated_keys": changed_keys}),
        )
    )
    db.commit()
    # Clear HF discovery cache on token updates
    hf_discovery_service._cache.invalidate("hf:")
    return get_ai_platform_settings(current_employee=current_employee, db=db)
