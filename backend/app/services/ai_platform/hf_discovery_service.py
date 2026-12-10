"""Real Hugging Face Hub discovery, metadata inspection, and connectivity service."""
from __future__ import annotations

import hashlib
import json
import re
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from ...config import settings
from ...logging_config import logger
from ...models.ai_platform import AIModel, AIPlatformSetting
from ..ai.ai_config import mask_secret
from ..api_metrics_service import TTLCache
from .storage_manager import decrypt_secret, validate_repo_id, validate_revision

try:
    from huggingface_hub import HfApi, hf_hub_download
    from huggingface_hub.errors import (
        GatedRepoError,
        HfHubHTTPError,
        RepositoryNotFoundError,
        RevisionNotFoundError,
    )
    HF_HUB_AVAILABLE = True
except Exception:  # pragma: no cover
    HfApi = None  # type: ignore
    hf_hub_download = None  # type: ignore
    GatedRepoError = Exception  # type: ignore
    HfHubHTTPError = Exception  # type: ignore
    RepositoryNotFoundError = Exception  # type: ignore
    RevisionNotFoundError = Exception  # type: ignore
    HF_HUB_AVAILABLE = False

TASK_ALIASES: Dict[str, List[str]] = {
    "text-classification": ["text-classification", "sentiment-analysis"],
    "sentiment-analysis": ["sentiment-analysis", "text-classification"],
    "text-generation": ["text-generation"],
    "text2text-generation": ["text-generation", "summarization"],
    "summarization": ["summarization", "text-generation"],
    "feature-extraction": ["feature-extraction", "text-embeddings"],
    "sentence-similarity": ["text-embeddings", "feature-extraction"],
    "image-classification": ["image-classification"],
    "automatic-speech-recognition": ["automatic-speech-recognition"],
}


def infer_supported_tasks(pipeline_task: Optional[str], tags: List[str], architectures: List[str]) -> List[str]:
    tasks: List[str] = []
    if pipeline_task and pipeline_task in TASK_ALIASES:
        tasks.extend(TASK_ALIASES[pipeline_task])
    elif pipeline_task:
        tasks.append(pipeline_task)

    tag_set = {t.lower() for t in tags}
    if "sentiment" in tag_set or "sentiment-analysis" in tag_set:
        if "sentiment-analysis" not in tasks:
            tasks.append("sentiment-analysis")
        if "text-classification" not in tasks:
            tasks.append("text-classification")
    if "sentence-transformers" in tag_set or "feature-extraction" in tag_set:
        for t in ("feature-extraction", "text-embeddings"):
            if t not in tasks:
                tasks.append(t)
    if "summarization" in tag_set and "summarization" not in tasks:
        tasks.append("summarization")
    if "image-classification" in tag_set and "image-classification" not in tasks:
        tasks.append("image-classification")
    if "automatic-speech-recognition" in tag_set and "automatic-speech-recognition" not in tasks:
        tasks.append("automatic-speech-recognition")

    arch_text = " ".join(architectures).lower()
    if any(a in arch_text for a in ("sequenceclassification", "distilbert", "roberta", "bert")) and not tasks:
        tasks.extend(["text-classification", "sentiment-analysis", "feature-extraction"])
    if any(a in arch_text for a in ("causallm", "gpt", "llama", "gemma", "qwen")) and "text-generation" not in tasks:
        tasks.append("text-generation")
    if any(a in arch_text for a in ("vit", "resnet", "convnext", "mobilenet")) and "image-classification" not in tasks:
        tasks.append("image-classification")
    if any(a in arch_text for a in ("whisper", "wav2vec2", "hubert")) and "automatic-speech-recognition" not in tasks:
        tasks.append("automatic-speech-recognition")

    return list(dict.fromkeys(tasks))


def resolve_hf_token(db: Optional[Session] = None) -> str:
    if db is not None:
        row = db.query(AIPlatformSetting).filter(AIPlatformSetting.key == "hf_token").first()
        if row and row.value.strip():
            dec = decrypt_secret(row.value)
            if dec:
                return dec
    return settings.HF_TOKEN or ""


def _extract_license(tags: List[str], card_data: Any) -> Optional[str]:
    if card_data is not None:
        lic = getattr(card_data, "license", None)
        if isinstance(lic, list) and lic:
            return str(lic[0])
        if isinstance(lic, str) and lic.strip():
            return lic.strip()
    for tag in tags:
        if tag.startswith("license:"):
            return tag.split(":", 1)[1]
    return None


def _extract_architecture(info: Any) -> Optional[str]:
    cfg = getattr(info, "config", None)
    if isinstance(cfg, dict):
        archs = cfg.get("architectures")
        if isinstance(archs, list) and archs:
            return str(archs[0])
        if cfg.get("model_type"):
            return str(cfg.get("model_type"))
    return None


def _extract_intended_use(card_text: Optional[str]) -> Optional[str]:
    if not card_text:
        return None
    m = re.search(
        r"(?:^|\n)#{1,3}\s*(?:Intended uses?(?:\s*&\s*limitations)?|Model description|Overview)\s*\n+([\s\S]{10,900}?)(?:\n#{1,3}\s|\Z)",
        card_text,
        flags=re.IGNORECASE,
    )
    if m:
        return m.group(1).strip()
    lines = [ln.strip() for ln in card_text.splitlines() if ln.strip() and not ln.strip().startswith("---")]
    return "\n".join(lines[:6])[:600] if lines else None


class HuggingFaceDiscoveryService:
    """Real Hugging Face Hub API integration with TTL caching and timeouts."""

    def __init__(self) -> None:
        self._cache = TTLCache(max_entries=256)
        self._client_lock = threading.Lock()
        self._clients: Dict[str, "HfApi"] = {}
        self._last_synced_at: Optional[datetime] = None
        self._last_error: Optional[str] = None

    def _client(self, token: str = "") -> "HfApi":
        if not HF_HUB_AVAILABLE or HfApi is None:
            raise RuntimeError("huggingface_hub library is not installed")
        tok = (token or "").strip()
        key = hashlib.sha256(tok.encode("utf-8")).hexdigest()[:16]
        with self._client_lock:
            client = self._clients.get(key)
            if client is None:
                client = HfApi(token=tok or None)
                self._clients[key] = client
            return client

    def check_connectivity(self, db: Optional[Session] = None, force: bool = False) -> Dict[str, Any]:
        token = resolve_hf_token(db)
        cache_key = f"hf:conn:{bool(token)}"
        if not force:
            cached = self._cache.get(cache_key)
            if cached is not None:
                return cached

        result: Dict[str, Any] = {
            "connected": False,
            "api_available": HF_HUB_AVAILABLE,
            "authenticated": False,
            "auth_username": None,
            "token_configured": bool(token),
            "token_masked": mask_secret(token),
            "network_error": None,
            "last_synced_at": self._last_synced_at,
        }
        if not HF_HUB_AVAILABLE:
            result["network_error"] = "huggingface_hub package is not installed"
            return result

        try:
            api = self._client(token)
            # Lightweight real Hub probe
            list(api.list_models(limit=1, sort="downloads"))
            result["connected"] = True
            self._last_synced_at = datetime.utcnow()
            self._last_error = None
            result["last_synced_at"] = self._last_synced_at
            if token:
                try:
                    who = api.whoami(token=token)
                    if isinstance(who, dict) and who.get("name"):
                        result["authenticated"] = True
                        result["auth_username"] = str(who["name"])
                except Exception as exc:
                    result["network_error"] = f"HF token validation warning: {type(exc).__name__}"
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {str(exc)[:200]}"
            self._last_error = err_msg
            result["network_error"] = err_msg
            logger.warning("Hugging Face connectivity check failed: %s", err_msg)

        self._cache.set(cache_key, result, ttl_seconds=30.0)
        return result

    def search_models(
        self,
        *,
        query: Optional[str] = None,
        task: Optional[str] = None,
        library: Optional[str] = None,
        framework: Optional[str] = None,
        tags: Optional[List[str]] = None,
        sort: str = "downloads",
        limit: int = 20,
        page: int = 1,
        db: Optional[Session] = None,
    ) -> Dict[str, Any]:
        token = resolve_hf_token(db)
        clean_limit = max(1, min(int(limit or 20), 50))
        clean_page = max(1, int(page or 1))
        fetch_limit = min(200, clean_limit * clean_page)

        filter_tags: List[str] = []
        if library and library.strip():
            filter_tags.append(library.strip().lower())
        if framework and framework.strip():
            filter_tags.append(framework.strip().lower())
        if tags:
            for t in tags:
                if t and t.strip():
                    filter_tags.append(t.strip().lower())

        sort_key = sort if sort in ("downloads", "likes", "lastModified", "trendingScore") else "downloads"
        cache_key = json.dumps(
            {
                "q": (query or "").strip(),
                "task": (task or "").strip(),
                "filters": sorted(filter_tags),
                "sort": sort_key,
                "limit": clean_limit,
                "page": clean_page,
                "auth": bool(token),
            },
            sort_keys=True,
        )

        registered_map: Dict[str, str] = {}
        if db is not None:
            for m in db.query(AIModel.repo_id, AIModel.status).filter(AIModel.provider == "huggingface").all():
                registered_map[m.repo_id] = m.status

        cached = self._cache.get(cache_key)
        if cached is not None:
            items = []
            for item in cached["items"]:
                cloned = dict(item)
                cloned["already_registered"] = cloned["repo_id"] in registered_map
                cloned["installed_status"] = registered_map.get(cloned["repo_id"])
                items.append(cloned)
            return {
                **cached,
                "items": items,
                "cached": True,
            }

        if not HF_HUB_AVAILABLE:
            raise RuntimeError("huggingface_hub is not installed")

        api = self._client(token)
        kwargs: Dict[str, Any] = {
            "search": (query or "").strip() or None,
            "pipeline_tag": (task or "").strip() or None,
            "filter": filter_tags or None,
            "sort": sort_key,
            "limit": fetch_limit,
            "full": True,
            "cardData": True,
        }
        try:
            raw_models = list(api.list_models(**kwargs))
            self._last_synced_at = datetime.utcnow()
            self._last_error = None
        except Exception as exc:
            err = f"Hugging Face Hub search failed ({type(exc).__name__}): {str(exc)[:240]}"
            self._last_error = err
            logger.warning(err)
            raise ConnectionError(err) from exc

        conn = {
            "connected": True,
            "api_available": HF_HUB_AVAILABLE,
            "authenticated": bool(token),
            "auth_username": None,
            "token_configured": bool(token),
            "token_masked": mask_secret(token),
            "network_error": None,
            "last_synced_at": self._last_synced_at,
        }
        cached_conn = self._cache.get(f"hf:conn:{bool(token)}")
        if isinstance(cached_conn, dict):
            conn = dict(cached_conn)
            conn["connected"] = True
            conn["last_synced_at"] = self._last_synced_at
            conn["network_error"] = None
        else:
            self._cache.set(f"hf:conn:{bool(token)}", conn, ttl_seconds=30.0)

        start_idx = (clean_page - 1) * clean_limit
        page_slice = raw_models[start_idx : start_idx + clean_limit]

        items: List[Dict[str, Any]] = []
        for m in page_slice:
            repo_id = getattr(m, "id", "") or ""
            if not repo_id:
                continue
            m_tags = list(getattr(m, "tags", None) or [])
            pipe_tag = getattr(m, "pipeline_tag", None)
            arch = _extract_architecture(m)
            archs = [arch] if arch else []
            publisher = getattr(m, "author", None) or (repo_id.split("/", 1)[0] if "/" in repo_id else None)
            short_name = repo_id.split("/", 1)[-1] if "/" in repo_id else repo_id
            last_mod = getattr(m, "last_modified", None) or getattr(m, "lastModified", None)
            items.append(
                {
                    "repo_id": repo_id,
                    "name": short_name,
                    "publisher": publisher,
                    "pipeline_task": pipe_tag,
                    "library_name": getattr(m, "library_name", None),
                    "architecture": arch,
                    "license": _extract_license(m_tags, getattr(m, "card_data", None) or getattr(m, "cardData", None)),
                    "downloads": int(getattr(m, "downloads", 0) or 0),
                    "likes": int(getattr(m, "likes", 0) or 0),
                    "tags": m_tags[:25],
                    "gated": bool(getattr(m, "gated", False)),
                    "private": bool(getattr(m, "private", False)),
                    "last_modified": last_mod.isoformat() if hasattr(last_mod, "isoformat") else (str(last_mod) if last_mod else None),
                    "supported_tasks": infer_supported_tasks(pipe_tag, m_tags, archs),
                    "already_registered": repo_id in registered_map,
                    "installed_status": registered_map.get(repo_id),
                }
            )

        payload = {
            "items": items,
            "page": clean_page,
            "limit": clean_limit,
            "total_returned": len(items),
            "cached": False,
            "connectivity": conn,
        }
        self._cache.set(cache_key, payload, ttl_seconds=60.0)
        return payload

    def get_model_details(
        self,
        repo_id: str,
        *,
        revision: str = "main",
        db: Optional[Session] = None,
        fetch_card: bool = True,
    ) -> Dict[str, Any]:
        clean_repo = validate_repo_id(repo_id)
        clean_rev = validate_revision(revision)
        token = resolve_hf_token(db)

        cache_key = f"hf:detail:{clean_repo}:{clean_rev}:{bool(token)}:{fetch_card}"
        cached = self._cache.get(cache_key)

        if cached is None:
            if not HF_HUB_AVAILABLE:
                raise RuntimeError("huggingface_hub is not installed")
            api = self._client(token)
            try:
                info = api.model_info(
                    repo_id=clean_repo,
                    revision=clean_rev,
                    files_metadata=True,
                    timeout=12.0,
                    token=token or None,
                )
            except RepositoryNotFoundError as exc:
                raise LookupError(f"Repository '{clean_repo}' was not found on Hugging Face Hub.") from exc
            except RevisionNotFoundError as exc:
                raise LookupError(f"Revision '{clean_rev}' was not found for '{clean_repo}'.") from exc
            except GatedRepoError as exc:
                raise PermissionError(
                    f"Repository '{clean_repo}' is gated. Configure an authorized Hugging Face token in Settings and accept the model license on Hugging Face."
                ) from exc
            except HfHubHTTPError as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status in (401, 403):
                    raise PermissionError(
                        f"Access denied to '{clean_repo}' (HTTP {status}). Check Hugging Face token permissions."
                    ) from exc
                if status == 404:
                    raise LookupError(f"Repository '{clean_repo}' not found (HTTP 404).") from exc
                raise ConnectionError(f"Hugging Face Hub HTTP error ({status}): {str(exc)[:200]}") from exc
            except Exception as exc:
                raise ConnectionError(f"Failed to query Hugging Face Hub ({type(exc).__name__}): {str(exc)[:200]}") from exc

            tags = list(getattr(info, "tags", None) or [])
            pipe_tag = getattr(info, "pipeline_tag", None)
            cfg = getattr(info, "config", None)
            cfg_dict = cfg if isinstance(cfg, dict) else {}
            archs = cfg_dict.get("architectures") if isinstance(cfg_dict.get("architectures"), list) else []
            architecture = _extract_architecture(info)
            card_data = getattr(info, "card_data", None) or getattr(info, "cardData", None)

            files_out: List[Dict[str, Any]] = []
            total_size = 0
            requires_remote_code = False
            for sib in getattr(info, "siblings", None) or []:
                fname = getattr(sib, "rfilename", "") or ""
                if not fname:
                    continue
                if fname.endswith(".py") and "/" not in fname:
                    requires_remote_code = True
                fsize = getattr(sib, "size", None)
                lfs = getattr(sib, "lfs", None)
                sha256 = None
                is_lfs = False
                if lfs is not None:
                    is_lfs = True
                    if isinstance(lfs, dict):
                        sha256 = lfs.get("sha256")
                        if fsize is None:
                            fsize = lfs.get("size")
                    else:
                        sha256 = getattr(lfs, "sha256", None)
                        if fsize is None:
                            fsize = getattr(lfs, "size", None)
                if isinstance(fsize, int):
                    total_size += fsize
                files_out.append(
                    {
                        "filename": fname,
                        "size_bytes": int(fsize) if isinstance(fsize, int) else None,
                        "sha256": sha256,
                        "is_lfs": is_lfs,
                    }
                )

            if isinstance(cfg_dict.get("auto_map"), dict) and cfg_dict.get("auto_map"):
                requires_remote_code = True

            card_text: Optional[str] = None
            if fetch_card and hf_hub_download is not None and any(f["filename"].lower() == "readme.md" for f in files_out):
                try:
                    readme_path = hf_hub_download(
                        repo_id=clean_repo,
                        filename="README.md",
                        revision=clean_rev,
                        token=token or None,
                        etag_timeout=8.0,
                    )
                    with open(readme_path, "r", encoding="utf-8", errors="replace") as fh:
                        card_text = fh.read(32768)
                except Exception:
                    card_text = None

            last_mod = getattr(info, "last_modified", None) or getattr(info, "lastModified", None)
            publisher = getattr(info, "author", None) or clean_repo.split("/", 1)[0]
            short_name = clean_repo.split("/", 1)[-1]
            supported_tasks = infer_supported_tasks(pipe_tag, tags, [str(a) for a in archs])
            requirements = {
                "library": getattr(info, "library_name", None),
                "model_type": cfg_dict.get("model_type"),
                "architectures": archs,
                "max_position_embeddings": cfg_dict.get("max_position_embeddings"),
                "vocab_size": cfg_dict.get("vocab_size"),
                "estimated_disk_mb": round(total_size / (1024 * 1024), 2) if total_size else None,
                "estimated_ram_mb": round((total_size * 1.4) / (1024 * 1024), 2) if total_size else None,
                "trust_remote_code_disabled_by_default": True,
            }

            cached = {
                "repo_id": clean_repo,
                "name": short_name,
                "publisher": publisher,
                "pipeline_task": pipe_tag,
                "supported_tasks": supported_tasks,
                "library_name": getattr(info, "library_name", None),
                "architecture": architecture,
                "license": _extract_license(tags, card_data),
                "downloads": int(getattr(info, "downloads", 0) or 0),
                "likes": int(getattr(info, "likes", 0) or 0),
                "tags": tags[:40],
                "gated": bool(getattr(info, "gated", False)),
                "private": bool(getattr(info, "private", False)),
                "revision": clean_rev,
                "commit_hash": getattr(info, "sha", None),
                "last_modified": last_mod.isoformat() if hasattr(last_mod, "isoformat") else (str(last_mod) if last_mod else None),
                "model_card": card_text,
                "intended_use": _extract_intended_use(card_text),
                "requirements": requirements,
                "files": files_out,
                "total_size_bytes": total_size,
                "repository_url": f"https://huggingface.co/{clean_repo}",
                "requires_trust_remote_code_warning": requires_remote_code,
            }
            self._last_synced_at = datetime.utcnow()
            self._cache.set(cache_key, cached, ttl_seconds=120.0)

        out = dict(cached)
        out["registered_model_id"] = None
        out["registered_status"] = None
        if db is not None:
            reg = (
                db.query(AIModel)
                .filter(AIModel.provider == "huggingface", AIModel.repo_id == clean_repo)
                .first()
            )
            if reg:
                out["registered_model_id"] = reg.id
                out["registered_status"] = reg.status
        return out


hf_discovery_service = HuggingFaceDiscoveryService()
