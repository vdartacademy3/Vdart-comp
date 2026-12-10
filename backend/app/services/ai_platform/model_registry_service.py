"""Centralized Universal Model Registry Service (Phase 2)."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session, joinedload, selectinload

from ...logging_config import logger
from ...models.ai_platform import AIModel, AIModelVersion, ModelConfiguration, ModelRuntimeSession
from ...models.user import AuditLog
from .hf_discovery_service import hf_discovery_service, infer_supported_tasks
from .storage_manager import (
    storage_manager,
    validate_local_import_path,
    validate_repo_id,
    validate_revision,
)

MODEL_LIFECYCLE_STATUSES = {
    "Discovered",
    "Queued",
    "Downloading",
    "Verifying",
    "Installed",
    "Loading",
    "Loaded",
    "Running",
    "Unloading",
    "Archived",
    "Failed",
    "Unavailable",
}

WEIGHT_EXTENSIONS = {".safetensors", ".bin", ".pt", ".pth", ".onnx", ".gguf", ".msgpack"}


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def detect_dependencies(library_name: Optional[str], files: List[str], config_dict: Dict[str, Any]) -> Dict[str, Any]:
    runtime = "transformers"
    required_packages = ["torch", "transformers", "safetensors"]
    lib = (library_name or "").lower()
    if lib == "sentence-transformers" or any("sentence_bert" in f.lower() for f in files):
        runtime = "sentence-transformers"
    elif lib == "onnx" or (any(f.endswith(".onnx") for f in files) and not any(f.endswith(".safetensors") for f in files)):
        runtime = "onnxruntime"
        required_packages = ["onnxruntime", "transformers"]

    return {
        "recommended_runtime": runtime,
        "library_name": library_name or runtime,
        "required_packages": required_packages,
        "model_type": config_dict.get("model_type"),
        "architectures": config_dict.get("architectures") or [],
        "trust_remote_code_required": bool(config_dict.get("auto_map")),
    }


def serialize_model(model: AIModel, active_session: Optional[ModelRuntimeSession] = None) -> Dict[str, Any]:
    return {
        "id": model.id,
        "repo_id": model.repo_id,
        "provider": model.provider,
        "name": model.name,
        "publisher": model.publisher,
        "architecture": model.architecture,
        "pipeline_task": model.pipeline_task,
        "supported_tasks": json.loads(model.supported_tasks_json or "[]"),
        "library_name": model.library_name,
        "runtime_engine": model.runtime_engine,
        "license": model.license,
        "tags": json.loads(model.tags_json or "[]"),
        "downloads_count": model.downloads_count,
        "likes_count": model.likes_count,
        "is_gated": model.is_gated,
        "is_private": model.is_private,
        "source_type": model.source_type,
        "status": model.status,
        "active_version_id": model.active_version_id,
        "active_revision": model.active_revision,
        "local_path": model.local_path,
        "total_size_bytes": model.total_size_bytes,
        "total_size_mb": round((model.total_size_bytes or 0) / (1024 * 1024), 2),
        "requires_trust_remote_code": model.requires_trust_remote_code,
        "dependencies": json.loads(model.dependencies_json or "{}"),
        "metadata": json.loads(model.metadata_json or "{}"),
        "model_card_summary": model.model_card_summary,
        "last_error": model.last_error,
        "last_synced_at": model.last_synced_at.isoformat() if model.last_synced_at else None,
        "created_at": model.created_at.isoformat() if model.created_at else None,
        "updated_at": model.updated_at.isoformat() if model.updated_at else None,
        "versions": [
            {
                "id": v.id,
                "version_label": v.version_label,
                "revision": v.revision,
                "commit_hash": v.commit_hash,
                "local_path": v.local_path,
                "size_bytes": v.size_bytes,
                "checksum_sha256": v.checksum_sha256,
                "verified": v.verified,
                "status": v.status,
                "is_active": v.is_active,
                "created_at": v.created_at.isoformat() if v.created_at else None,
            }
            for v in (model.versions or [])
        ],
        "configuration": (
            {
                "runtime_engine": model.configuration.runtime_engine,
                "device": model.configuration.device,
                "dtype": model.configuration.dtype,
                "batch_size": model.configuration.batch_size,
                "max_sequence_length": model.configuration.max_sequence_length,
                "max_new_tokens": model.configuration.max_new_tokens,
                "temperature": model.configuration.temperature,
                "top_p": model.configuration.top_p,
                "max_concurrency": model.configuration.max_concurrency,
            }
            if model.configuration
            else None
        ),
        "runtime": (
            {
                "session_uuid": active_session.session_uuid,
                "status": active_session.status,
                "device": active_session.device,
                "dtype": active_session.dtype,
                "runtime_engine": active_session.runtime_engine,
                "load_duration_ms": active_session.load_duration_ms,
                "estimated_ram_mb": active_session.estimated_ram_mb,
                "active_requests": active_session.active_requests,
                "inference_count": active_session.inference_count,
                "failure_count": active_session.failure_count,
                "loaded_at": active_session.loaded_at.isoformat() if active_session.loaded_at else None,
            }
            if active_session
            else None
        ),
    }


class ModelRegistryService:
    """Manages registered AI models, versions, local imports, and configuration persistence."""

    def ensure_default_config(self, db: Session, model: AIModel) -> ModelConfiguration:
        cfg = db.query(ModelConfiguration).filter(ModelConfiguration.model_id == model.id).first()
        if cfg is None:
            cfg = ModelConfiguration(
                model_id=model.id,
                runtime_engine=model.runtime_engine or "transformers",
                device="auto",
                dtype="auto",
                batch_size=1,
                max_sequence_length=512,
                max_new_tokens=128,
                temperature=0.7,
                top_p=0.95,
                max_concurrency=2,
            )
            db.add(cfg)
            db.flush()
        return cfg

    def register_from_huggingface(
        self,
        db: Session,
        *,
        repo_id: str,
        revision: str = "main",
        runtime_engine: Optional[str] = None,
        sync_from_hub: bool = True,
        employee_id: Optional[int] = None,
    ) -> AIModel:
        clean_repo = validate_repo_id(repo_id)
        clean_rev = validate_revision(revision)

        existing = (
            db.query(AIModel)
            .filter(AIModel.provider == "huggingface", AIModel.repo_id == clean_repo)
            .first()
        )

        details: Dict[str, Any] = {}
        if sync_from_hub:
            details = hf_discovery_service.get_model_details(
                clean_repo,
                revision=clean_rev,
                db=db,
                fetch_card=True,
            )

        file_names = [f["filename"] for f in details.get("files", [])]
        deps = detect_dependencies(
            details.get("library_name"),
            file_names,
            details.get("requirements") or {},
        )
        chosen_runtime = (runtime_engine or deps.get("recommended_runtime") or "transformers").strip()

        if existing is not None:
            if details:
                existing.name = details.get("name") or existing.name
                existing.publisher = details.get("publisher") or existing.publisher
                existing.architecture = details.get("architecture") or existing.architecture
                existing.pipeline_task = details.get("pipeline_task") or existing.pipeline_task
                existing.supported_tasks_json = json.dumps(details.get("supported_tasks") or [])
                existing.library_name = details.get("library_name") or existing.library_name
                existing.license = details.get("license") or existing.license
                existing.tags_json = json.dumps(details.get("tags") or [])
                existing.downloads_count = details.get("downloads", existing.downloads_count)
                existing.likes_count = details.get("likes", existing.likes_count)
                existing.is_gated = bool(details.get("gated", existing.is_gated))
                existing.is_private = bool(details.get("private", existing.is_private))
                existing.requires_trust_remote_code = bool(details.get("requires_trust_remote_code_warning", False))
                existing.dependencies_json = json.dumps(deps)
                existing.metadata_json = json.dumps(details.get("requirements") or {})
                existing.model_card_summary = (details.get("intended_use") or details.get("model_card") or "")[:2000] or existing.model_card_summary
                existing.last_synced_at = datetime.utcnow()
            if runtime_engine:
                existing.runtime_engine = chosen_runtime
            self.ensure_default_config(db, existing)
            db.commit()
            db.refresh(existing)
            return existing

        short_name = details.get("name") or clean_repo.split("/", 1)[-1]
        model = AIModel(
            repo_id=clean_repo,
            provider="huggingface",
            name=short_name,
            publisher=details.get("publisher") or clean_repo.split("/", 1)[0],
            architecture=details.get("architecture"),
            pipeline_task=details.get("pipeline_task"),
            supported_tasks_json=json.dumps(details.get("supported_tasks") or []),
            library_name=details.get("library_name"),
            runtime_engine=chosen_runtime,
            license=details.get("license"),
            tags_json=json.dumps(details.get("tags") or []),
            downloads_count=int(details.get("downloads") or 0),
            likes_count=int(details.get("likes") or 0),
            is_gated=bool(details.get("gated", False)),
            is_private=bool(details.get("private", False)),
            source_type="huggingface",
            status="Discovered",
            active_revision=clean_rev,
            total_size_bytes=int(details.get("total_size_bytes") or 0),
            requires_trust_remote_code=bool(details.get("requires_trust_remote_code_warning", False)),
            dependencies_json=json.dumps(deps),
            metadata_json=json.dumps(details.get("requirements") or {}),
            model_card_summary=(details.get("intended_use") or details.get("model_card") or "")[:2000] or None,
            last_synced_at=datetime.utcnow() if details else None,
            created_by=employee_id,
        )
        db.add(model)
        db.flush()
        self.ensure_default_config(db, model)
        db.add(
            AuditLog(
                employee_id=employee_id,
                action="REGISTER_AI_MODEL",
                resource=f"AI_MODEL:{clean_repo}",
                details=json.dumps({"provider": "huggingface", "revision": clean_rev}),
            )
        )
        db.commit()
        db.refresh(model)
        return model

    def import_local_model(
        self,
        db: Session,
        *,
        local_path: str,
        repo_id: Optional[str] = None,
        name: Optional[str] = None,
        pipeline_task: Optional[str] = None,
        runtime_engine: str = "transformers",
        revision: str = "local-v1",
        copy_into_storage: bool = False,
        employee_id: Optional[int] = None,
    ) -> AIModel:
        src_dir = validate_local_import_path(local_path)
        clean_rev = validate_revision(revision)

        dir_slug = re.sub(r"[^A-Za-z0-9._-]", "-", src_dir.name).strip("-") or "custom-model"
        resolved_repo = validate_repo_id(repo_id or f"local/{dir_slug}")

        existing = db.query(AIModel).filter(AIModel.repo_id == resolved_repo).first()
        if existing and existing.status in ("Installed", "Loading", "Loaded", "Running"):
            raise ValueError(f"Model '{resolved_repo}' is already registered and installed.")

        # Inspect files & config.json
        config_data: Dict[str, Any] = {}
        config_file = src_dir / "config.json"
        if config_file.exists():
            try:
                config_data = json.loads(config_file.read_text(encoding="utf-8"))
            except Exception:
                config_data = {}

        all_files: List[Path] = [p for p in src_dir.rglob("*") if p.is_file()]
        if not all_files:
            raise ValueError("Local model directory contains no files")

        has_weights = any(p.suffix.lower() in WEIGHT_EXTENSIONS for p in all_files)
        if not has_weights and not config_file.exists():
            raise ValueError(
                "Directory does not appear to contain model weights (.safetensors/.bin/.pt/.onnx) or config.json"
            )

        final_dir = src_dir
        if copy_into_storage:
            dest_dir = storage_manager.safe_installed_model_dir(resolved_repo, clean_rev, db=db)
            total_sz = storage_manager.dir_size_bytes(src_dir)
            ok, free_bytes = storage_manager.check_disk_space(total_sz, db=db)
            if not ok:
                raise OSError(f"Insufficient disk space to copy model (free={free_bytes} bytes)")
            if dest_dir.exists():
                shutil.rmtree(dest_dir, ignore_errors=True)
            shutil.copytree(src_dir, dest_dir)
            final_dir = dest_dir

        manifest = []
        total_bytes = 0
        for fp in sorted(final_dir.rglob("*")):
            if not fp.is_file():
                continue
            rel = fp.relative_to(final_dir).as_posix()
            sz = fp.stat().st_size
            total_bytes += sz
            manifest.append({"filename": rel, "size_bytes": sz, "sha256": compute_file_sha256(fp)})

        digest = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode("utf-8")).hexdigest()
        archs = config_data.get("architectures") if isinstance(config_data.get("architectures"), list) else []
        inferred_tasks = infer_supported_tasks(pipeline_task, [], [str(a) for a in archs])
        if pipeline_task and pipeline_task not in inferred_tasks:
            inferred_tasks.insert(0, pipeline_task)
        deps = detect_dependencies(runtime_engine, [m["filename"] for m in manifest], config_data)

        if existing is None:
            model = AIModel(
                repo_id=resolved_repo,
                provider="local",
                name=(name or src_dir.name).strip(),
                publisher="local",
                architecture=str(archs[0]) if archs else config_data.get("model_type"),
                pipeline_task=pipeline_task or (inferred_tasks[0] if inferred_tasks else "text-classification"),
                supported_tasks_json=json.dumps(inferred_tasks or ["text-classification"]),
                library_name=runtime_engine,
                runtime_engine=runtime_engine,
                source_type="local_import",
                status="Installed",
                active_revision=clean_rev,
                local_path=str(final_dir),
                total_size_bytes=total_bytes,
                requires_trust_remote_code=bool(config_data.get("auto_map")),
                dependencies_json=json.dumps(deps),
                metadata_json=json.dumps(config_data),
                created_by=employee_id,
            )
            db.add(model)
            db.flush()
        else:
            model = existing
            model.local_path = str(final_dir)
            model.total_size_bytes = total_bytes
            model.status = "Installed"
            model.active_revision = clean_rev
            model.metadata_json = json.dumps(config_data)

        ver = (
            db.query(AIModelVersion)
            .filter(AIModelVersion.model_id == model.id, AIModelVersion.revision == clean_rev)
            .first()
        )
        if ver is None:
            ver = AIModelVersion(
                model_id=model.id,
                version_label=clean_rev,
                revision=clean_rev,
                commit_hash=digest[:16],
                local_path=str(final_dir),
                size_bytes=total_bytes,
                file_manifest_json=json.dumps(manifest),
                checksum_sha256=digest,
                verified=True,
                status="Installed",
                is_active=True,
            )
            db.add(ver)
            db.flush()
        else:
            ver.local_path = str(final_dir)
            ver.size_bytes = total_bytes
            ver.file_manifest_json = json.dumps(manifest)
            ver.checksum_sha256 = digest
            ver.verified = True
            ver.status = "Installed"
            ver.is_active = True

        model.active_version_id = ver.id
        self.ensure_default_config(db, model)
        db.add(
            AuditLog(
                employee_id=employee_id,
                action="IMPORT_LOCAL_AI_MODEL",
                resource=f"AI_MODEL:{resolved_repo}",
                details=json.dumps({"local_path": str(final_dir), "size_bytes": total_bytes}),
            )
        )
        db.commit()
        db.refresh(model)
        storage_manager.invalidate_cache()
        return model

    def list_models(
        self,
        db: Session,
        *,
        status_filter: Optional[str] = None,
        task_filter: Optional[str] = None,
        search: Optional[str] = None,
        installed_only: bool = False,
        include_archived: bool = True,
    ) -> List[Dict[str, Any]]:
        query = db.query(AIModel).options(
            selectinload(AIModel.versions),
            joinedload(AIModel.configuration),
        )
        if not include_archived:
            query = query.filter(AIModel.status != "Archived")
        if installed_only:
            query = query.filter(
                AIModel.status.in_(["Installed", "Loading", "Loaded", "Running", "Unloading"])
            )
        if status_filter and status_filter.lower() != "all":
            query = query.filter(AIModel.status == status_filter)
        if task_filter and task_filter.lower() != "all":
            query = query.filter(
                (AIModel.pipeline_task == task_filter)
                | (AIModel.supported_tasks_json.ilike(f"%{task_filter}%"))
            )
        if search and search.strip():
            term = f"%{search.strip()}%"
            query = query.filter(
                (AIModel.repo_id.ilike(term))
                | (AIModel.name.ilike(term))
                | (AIModel.publisher.ilike(term))
                | (AIModel.architecture.ilike(term))
            )
        models = query.order_by(AIModel.updated_at.desc(), AIModel.id.desc()).all()

        active_sessions = (
            db.query(ModelRuntimeSession)
            .filter(ModelRuntimeSession.status.in_(["Loading", "Loaded", "Running", "Unloading"]))
            .all()
        )
        sess_by_model = {s.model_id: s for s in active_sessions}
        return [serialize_model(m, sess_by_model.get(m.id)) for m in models]

    def archive_model(self, db: Session, model_id: int, employee_id: Optional[int] = None) -> AIModel:
        model = self.get_model_or_404(db, model_id)
        if model.status in ("Loading", "Loaded", "Running", "Unloading"):
            raise RuntimeError("Unload the active model before archiving.")
        if model.status in ("Queued", "Downloading", "Verifying"):
            raise RuntimeError("Cancel active downloads before archiving.")
        prev_status = model.status
        model.status = "Archived"
        db.add(
            AuditLog(
                employee_id=employee_id,
                action="ARCHIVE_AI_MODEL",
                resource=f"AI_MODEL:{model.repo_id}",
                details=json.dumps({"model_id": model.id, "previous_status": prev_status}),
            )
        )
        db.commit()
        db.refresh(model)
        return model

    def restore_model(self, db: Session, model_id: int, employee_id: Optional[int] = None) -> AIModel:
        model = self.get_model_or_404(db, model_id)
        if model.status != "Archived":
            return model
        has_files = bool(model.local_path and Path(model.local_path).exists())
        model.status = "Installed" if has_files else "Discovered"
        db.add(
            AuditLog(
                employee_id=employee_id,
                action="RESTORE_AI_MODEL",
                resource=f"AI_MODEL:{model.repo_id}",
                details=json.dumps({"model_id": model.id, "restored_status": model.status}),
            )
        )
        db.commit()
        db.refresh(model)
        return model

    def get_model_or_404(self, db: Session, model_id: int) -> AIModel:
        m = db.query(AIModel).filter(AIModel.id == model_id).first()
        if not m:
            raise LookupError(f"Registered model id={model_id} not found")
        return m

    def update_model(
        self,
        db: Session,
        model_id: int,
        *,
        name: Optional[str] = None,
        pipeline_task: Optional[str] = None,
        supported_tasks: Optional[List[str]] = None,
        runtime_engine: Optional[str] = None,
        active_version_id: Optional[int] = None,
        sync_from_hub: bool = False,
        employee_id: Optional[int] = None,
    ) -> AIModel:
        model = self.get_model_or_404(db, model_id)
        if sync_from_hub and model.provider == "huggingface":
            return self.register_from_huggingface(
                db,
                repo_id=model.repo_id,
                revision=model.active_revision or "main",
                runtime_engine=runtime_engine,
                sync_from_hub=True,
                employee_id=employee_id,
            )

        if name:
            model.name = name.strip()
        if pipeline_task is not None:
            model.pipeline_task = pipeline_task.strip() or None
        if supported_tasks is not None:
            model.supported_tasks_json = json.dumps(list(dict.fromkeys(supported_tasks)))
        if runtime_engine:
            model.runtime_engine = runtime_engine.strip()
        if active_version_id is not None:
            if model.status in ("Loaded", "Running", "Loading"):
                raise RuntimeError("Unload the active model before switching its active version.")
            ver = (
                db.query(AIModelVersion)
                .filter(AIModelVersion.id == active_version_id, AIModelVersion.model_id == model.id)
                .first()
            )
            if not ver:
                raise LookupError(f"Version id={active_version_id} not found for model id={model.id}")
            for v in model.versions:
                v.is_active = v.id == ver.id
            model.active_version_id = ver.id
            model.active_revision = ver.revision
            model.local_path = ver.local_path
            model.total_size_bytes = ver.size_bytes
            model.status = ver.status

        db.add(
            AuditLog(
                employee_id=employee_id,
                action="UPDATE_AI_MODEL",
                resource=f"AI_MODEL:{model.repo_id}",
                details=json.dumps({"model_id": model.id, "active_version_id": model.active_version_id}),
            )
        )
        db.commit()
        db.refresh(model)
        return model

    def delete_model(self, db: Session, model_id: int, employee_id: Optional[int] = None) -> Dict[str, Any]:
        model = self.get_model_or_404(db, model_id)
        if model.status in ("Loading", "Loaded", "Running", "Unloading"):
            raise RuntimeError("Model is currently loaded or running. Unload it before deletion.")
        if model.status in ("Queued", "Downloading", "Verifying"):
            raise RuntimeError("Model has an active download. Cancel the download before deletion.")

        repo_id = model.repo_id
        removed_paths: List[str] = []
        for ver in list(model.versions or []):
            if ver.local_path and storage_manager.safe_remove_installed_dir(ver.local_path, db=db):
                removed_paths.append(ver.local_path)
        if model.local_path and storage_manager.safe_remove_installed_dir(model.local_path, db=db):
            removed_paths.append(model.local_path)

        db.add(
            AuditLog(
                employee_id=employee_id,
                action="DELETE_AI_MODEL",
                resource=f"AI_MODEL:{repo_id}",
                details=json.dumps({"model_id": model_id, "removed_paths": removed_paths}),
            )
        )
        db.delete(model)
        db.commit()
        storage_manager.invalidate_cache()
        logger.info("Deleted AI model id=%s repo=%s", model_id, repo_id)
        return {"deleted": True, "model_id": model_id, "repo_id": repo_id, "removed_paths": removed_paths}


model_registry_service = ModelRegistryService()
