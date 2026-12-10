"""Asynchronous Hugging Face Model Download Engine with progress, cancel, retry, and verification."""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from ...config import settings
from ...database import SessionLocal
from ...logging_config import logger
from ...models.ai_platform import AIModel, AIModelVersion, ModelDownloadJob
from ...models.user import AuditLog
from .hf_discovery_service import hf_discovery_service, resolve_hf_token
from .model_registry_service import compute_file_sha256, model_registry_service
from .storage_manager import storage_manager, validate_repo_id, validate_revision

try:
    from huggingface_hub import hf_hub_download
except Exception:  # pragma: no cover
    hf_hub_download = None  # type: ignore


def serialize_download_job(job: ModelDownloadJob) -> Dict[str, Any]:
    return {
        "id": job.id,
        "job_uuid": job.job_uuid,
        "model_id": job.model_id,
        "repo_id": job.repo_id,
        "revision": job.revision,
        "commit_hash": job.commit_hash,
        "status": job.status,
        "total_files": job.total_files,
        "completed_files": job.completed_files,
        "total_bytes": job.total_bytes,
        "downloaded_bytes": job.downloaded_bytes,
        "progress_pct": round(float(job.progress_pct or 0.0), 2),
        "current_file": job.current_file,
        "target_dir": job.target_dir,
        "error_message": job.error_message,
        "retry_count": job.retry_count,
        "cancel_requested": job.cancel_requested,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "duration_seconds": job.duration_seconds,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
    }


class ModelDownloadManager:
    """Thread-pool backed download orchestrator persisting progress & verification in DB."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, settings.AI_MAX_CONCURRENT_DOWNLOADS),
            thread_name_prefix="vcamp-hf-dl",
        )
        self._cancel_flags: Dict[str, threading.Event] = {}

    def _get_cancel_event(self, job_uuid: str) -> threading.Event:
        with self._lock:
            ev = self._cancel_flags.get(job_uuid)
            if ev is None:
                ev = threading.Event()
                self._cancel_flags[job_uuid] = ev
            return ev

    def start_download(
        self,
        db: Session,
        *,
        repo_id: str,
        revision: str = "main",
        runtime_engine: Optional[str] = None,
        employee_id: Optional[int] = None,
    ) -> ModelDownloadJob:
        clean_repo = validate_repo_id(repo_id)
        clean_rev = validate_revision(revision)

        # Duplicate active download check
        active_job = (
            db.query(ModelDownloadJob)
            .filter(
                ModelDownloadJob.repo_id == clean_repo,
                ModelDownloadJob.revision == clean_rev,
                ModelDownloadJob.status.in_(["Queued", "Downloading", "Verifying"]),
            )
            .first()
        )
        if active_job:
            raise ValueError(
                f"Download already in progress for '{clean_repo}' ({clean_rev}), job={active_job.job_uuid}"
            )

        # Fetch real Hub metadata, validate access, gated/private permissions, and disk space
        details = hf_discovery_service.get_model_details(
            clean_repo,
            revision=clean_rev,
            db=db,
            fetch_card=True,
        )
        files = details.get("files") or []
        if not files:
            raise ValueError(f"Repository '{clean_repo}' has no downloadable files.")

        total_bytes = int(details.get("total_size_bytes") or 0)
        ok_disk, free_bytes = storage_manager.check_disk_space(total_bytes, db=db)
        if not ok_disk:
            free_gb = round(free_bytes / (1024 ** 3), 2)
            req_gb = round(total_bytes / (1024 ** 3), 2)
            raise OSError(
                f"Insufficient disk space to download '{clean_repo}' (required={req_gb} GB + safety buffer, free={free_gb} GB)."
            )

        model = model_registry_service.register_from_huggingface(
            db,
            repo_id=clean_repo,
            revision=clean_rev,
            runtime_engine=runtime_engine,
            sync_from_hub=True,
            employee_id=employee_id,
        )
        model.status = "Queued"
        model.last_error = None

        job_uuid = uuid.uuid4().hex
        target_dir = storage_manager.safe_installed_model_dir(clean_repo, clean_rev, db=db)
        job = ModelDownloadJob(
            job_uuid=job_uuid,
            model_id=model.id,
            repo_id=clean_repo,
            revision=clean_rev,
            commit_hash=details.get("commit_hash"),
            status="Queued",
            total_files=len(files),
            completed_files=0,
            total_bytes=total_bytes,
            downloaded_bytes=0,
            progress_pct=0.0,
            target_dir=str(target_dir),
            created_by=employee_id,
        )
        db.add(job)
        db.add(
            AuditLog(
                employee_id=employee_id,
                action="START_MODEL_DOWNLOAD",
                resource=f"AI_MODEL:{clean_repo}",
                details=json.dumps({"job_uuid": job_uuid, "revision": clean_rev, "total_bytes": total_bytes}),
            )
        )
        db.commit()
        db.refresh(job)

        cancel_ev = self._get_cancel_event(job_uuid)
        cancel_ev.clear()
        self._executor.submit(self._run_download_job, job_uuid, files, details.get("commit_hash"))
        return job

    def _run_download_job(self, job_uuid: str, files: List[Dict[str, Any]], commit_hash: Optional[str]) -> None:
        start_ts = time.monotonic()
        cancel_ev = self._get_cancel_event(job_uuid)
        db = SessionLocal()
        temp_dir: Optional[Path] = None

        try:
            job = db.query(ModelDownloadJob).filter(ModelDownloadJob.job_uuid == job_uuid).first()
            if not job:
                return
            model = db.query(AIModel).filter(AIModel.id == job.model_id).first()
            if not model:
                return

            if hf_hub_download is None:
                raise RuntimeError("huggingface_hub is not installed")

            token = resolve_hf_token(db)
            dirs = storage_manager.get_subdirs(db)
            cache_dir = dirs["cache"]
            temp_dir = storage_manager.safe_temp_dir(job_uuid, db=db)
            final_dir = storage_manager.safe_installed_model_dir(job.repo_id, job.revision, db=db)

            job.status = "Downloading"
            job.started_at = datetime.utcnow()
            job.error_message = None
            model.status = "Downloading"
            model.last_error = None
            db.commit()

            # Filter out potentially unsafe root Python files? Keep metadata/weights; never auto-execute Python scripts
            pinned_rev = commit_hash or job.revision
            downloaded_bytes = 0
            completed_files = 0
            manifest: List[Dict[str, Any]] = []

            for fmeta in files:
                if cancel_ev.is_set() or self._is_cancel_requested(db, job_uuid):
                    raise InterruptedError("Download cancelled by administrator")

                fname = fmeta["filename"]
                expected_size = fmeta.get("size_bytes") or 0
                expected_sha = fmeta.get("sha256")
                job.current_file = fname
                db.commit()

                # Security check: ensure relative filename cannot escape temp_dir
                dest_candidate = (temp_dir / fname).resolve()
                if not dest_candidate.is_relative_to(temp_dir.resolve()):
                    raise ValueError(f"Unsafe repository file path blocked: {fname}")

                local_file = hf_hub_download(
                    repo_id=job.repo_id,
                    filename=fname,
                    revision=pinned_rev,
                    cache_dir=str(cache_dir),
                    local_dir=str(temp_dir),
                    token=token or None,
                    etag_timeout=20.0,
                )
                actual_path = Path(local_file).resolve()
                if not actual_path.exists():
                    raise FileNotFoundError(f"Downloaded artifact missing on disk: {fname}")

                actual_size = actual_path.stat().st_size
                downloaded_bytes += expected_size or actual_size
                completed_files += 1

                job.completed_files = completed_files
                job.downloaded_bytes = downloaded_bytes
                if job.total_bytes > 0:
                    job.progress_pct = min(95.0, round((downloaded_bytes / job.total_bytes) * 95.0, 2))
                else:
                    job.progress_pct = min(95.0, round((completed_files / max(1, len(files))) * 95.0, 2))
                db.commit()

                manifest.append(
                    {
                        "filename": fname,
                        "expected_size": expected_size,
                        "actual_size": actual_size,
                        "expected_sha256": expected_sha,
                        "temp_path": str(actual_path),
                    }
                )

            if cancel_ev.is_set() or self._is_cancel_requested(db, job_uuid):
                raise InterruptedError("Download cancelled by administrator")

            # Verification phase (never report success until verified!)
            job.status = "Verifying"
            job.current_file = "Verifying checksums and file integrity"
            job.progress_pct = 96.0
            model.status = "Verifying"
            db.commit()

            verified_manifest: List[Dict[str, Any]] = []
            total_actual_bytes = 0
            for entry in manifest:
                fpath = Path(entry["temp_path"])
                if not fpath.exists():
                    raise FileNotFoundError(f"Missing file during verification: {entry['filename']}")
                actual_size = fpath.stat().st_size
                if entry["expected_size"] and actual_size != entry["expected_size"]:
                    raise ValueError(
                        f"File size mismatch for {entry['filename']}: expected {entry['expected_size']}, got {actual_size}"
                    )
                actual_sha = compute_file_sha256(fpath)
                if entry["expected_sha256"] and actual_sha.lower() != str(entry["expected_sha256"]).lower():
                    raise ValueError(
                        f"SHA-256 verification failed for {entry['filename']}"
                    )
                total_actual_bytes += actual_size
                verified_manifest.append(
                    {
                        "filename": entry["filename"],
                        "size_bytes": actual_size,
                        "sha256": actual_sha,
                    }
                )

            # Atomic install move from tmp -> installed
            if final_dir.exists():
                shutil.rmtree(final_dir, ignore_errors=True)
            final_dir.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(temp_dir), str(final_dir))
            # Remove .cache folder if huggingface_hub placed one inside local_dir
            hf_local_cache = final_dir / ".cache"
            if hf_local_cache.exists():
                shutil.rmtree(hf_local_cache, ignore_errors=True)

            bundle_sha = hashlib.sha256(
                json.dumps(verified_manifest, sort_keys=True).encode("utf-8")
            ).hexdigest()

            ver = (
                db.query(AIModelVersion)
                .filter(AIModelVersion.model_id == model.id, AIModelVersion.revision == job.revision)
                .first()
            )
            for existing_ver in model.versions or []:
                existing_ver.is_active = False

            if ver is None:
                ver = AIModelVersion(
                    model_id=model.id,
                    version_label=job.revision,
                    revision=job.revision,
                    commit_hash=pinned_rev,
                    local_path=str(final_dir),
                    size_bytes=total_actual_bytes,
                    file_manifest_json=json.dumps(verified_manifest),
                    checksum_sha256=bundle_sha,
                    verified=True,
                    status="Installed",
                    is_active=True,
                )
                db.add(ver)
                db.flush()
            else:
                ver.commit_hash = pinned_rev
                ver.local_path = str(final_dir)
                ver.size_bytes = total_actual_bytes
                ver.file_manifest_json = json.dumps(verified_manifest)
                ver.checksum_sha256 = bundle_sha
                ver.verified = True
                ver.status = "Installed"
                ver.is_active = True

            model.active_version_id = ver.id
            model.active_revision = ver.revision
            model.local_path = str(final_dir)
            model.total_size_bytes = total_actual_bytes
            model.status = "Installed"
            model.last_error = None
            model.last_synced_at = datetime.utcnow()

            # Write metadata snapshot
            meta_file = dirs["metadata"] / f"{model.repo_id.replace('/', '__')}__{job.revision}.json"
            meta_file.write_text(
                json.dumps(
                    {
                        "repo_id": model.repo_id,
                        "revision": job.revision,
                        "commit_hash": pinned_rev,
                        "bundle_sha256": bundle_sha,
                        "files": verified_manifest,
                        "installed_at": datetime.utcnow().isoformat(),
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            job.status = "Completed"
            job.commit_hash = pinned_rev
            job.downloaded_bytes = total_actual_bytes
            job.total_bytes = total_actual_bytes
            job.progress_pct = 100.0
            job.current_file = None
            job.completed_at = datetime.utcnow()
            job.duration_seconds = round(time.monotonic() - start_ts, 2)
            db.commit()
            storage_manager.invalidate_cache()
            logger.info(
                "Downloaded & verified AI model %s (rev=%s, size=%s bytes, duration=%.2fs)",
                model.repo_id,
                job.revision,
                total_actual_bytes,
                job.duration_seconds,
            )

        except InterruptedError as exc:
            db.rollback()
            job = db.query(ModelDownloadJob).filter(ModelDownloadJob.job_uuid == job_uuid).first()
            if job:
                job.status = "Cancelled"
                job.error_message = str(exc)
                job.completed_at = datetime.utcnow()
                job.duration_seconds = round(time.monotonic() - start_ts, 2)
                model = db.query(AIModel).filter(AIModel.id == job.model_id).first()
                if model:
                    model.status = "Installed" if model.local_path and Path(model.local_path).exists() else "Discovered"
                db.commit()
        except Exception as exc:
            db.rollback()
            err = f"{type(exc).__name__}: {str(exc)[:400]}"
            logger.error("Model download job %s failed: %s", job_uuid, err)
            job = db.query(ModelDownloadJob).filter(ModelDownloadJob.job_uuid == job_uuid).first()
            if job:
                job.status = "Failed"
                job.error_message = err
                job.completed_at = datetime.utcnow()
                job.duration_seconds = round(time.monotonic() - start_ts, 2)
                model = db.query(AIModel).filter(AIModel.id == job.model_id).first()
                if model:
                    model.status = "Failed"
                    model.last_error = err
                db.commit()
        finally:
            if temp_dir and temp_dir.exists():
                shutil.rmtree(temp_dir, ignore_errors=True)
            with self._lock:
                self._cancel_flags.pop(job_uuid, None)
            db.close()

    @staticmethod
    def _is_cancel_requested(db: Session, job_uuid: str) -> bool:
        row = db.query(ModelDownloadJob.cancel_requested).filter(ModelDownloadJob.job_uuid == job_uuid).first()
        return bool(row and row[0])

    def cancel_download(self, db: Session, job_uuid: str, employee_id: Optional[int] = None) -> ModelDownloadJob:
        job = db.query(ModelDownloadJob).filter(ModelDownloadJob.job_uuid == job_uuid).first()
        if not job:
            raise LookupError(f"Download job '{job_uuid}' not found")
        if job.status in ("Completed", "Cancelled", "Failed"):
            return job
        job.cancel_requested = True
        if job.status == "Queued":
            job.status = "Cancelled"
            job.error_message = "Cancelled while queued"
            job.completed_at = datetime.utcnow()
        db.add(
            AuditLog(
                employee_id=employee_id,
                action="CANCEL_MODEL_DOWNLOAD",
                resource=f"DOWNLOAD:{job_uuid}",
            )
        )
        db.commit()
        self._get_cancel_event(job_uuid).set()
        db.refresh(job)
        return job

    def retry_download(self, db: Session, job_uuid: str, employee_id: Optional[int] = None) -> ModelDownloadJob:
        old_job = db.query(ModelDownloadJob).filter(ModelDownloadJob.job_uuid == job_uuid).first()
        if not old_job:
            raise LookupError(f"Download job '{job_uuid}' not found")
        if old_job.status in ("Queued", "Downloading", "Verifying"):
            raise ValueError("Cannot retry a download that is currently active.")
        new_job = self.start_download(
            db,
            repo_id=old_job.repo_id,
            revision=old_job.revision,
            employee_id=employee_id,
        )
        new_job.retry_count = (old_job.retry_count or 0) + 1
        db.commit()
        db.refresh(new_job)
        return new_job

    def get_job(self, db: Session, job_uuid: str) -> ModelDownloadJob:
        job = db.query(ModelDownloadJob).filter(ModelDownloadJob.job_uuid == job_uuid).first()
        if not job:
            raise LookupError(f"Download job '{job_uuid}' not found")
        return job

    def list_jobs(self, db: Session, limit: int = 50) -> List[ModelDownloadJob]:
        return (
            db.query(ModelDownloadJob)
            .order_by(ModelDownloadJob.created_at.desc(), ModelDownloadJob.id.desc())
            .limit(max(1, min(limit, 200)))
            .all()
        )


download_manager = ModelDownloadManager()
