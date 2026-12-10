"""Storage, path safety, disk checks, and encrypted secret helpers for the AI Model Platform."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path
from typing import Dict, Optional, Tuple
from sqlalchemy.orm import Session

from ...config import settings
from ...models.ai_platform import AIPlatformSetting

_REPO_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_REVISION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$")
_FORBIDDEN_LOCAL_PREFIXES = (
    "c:\\windows",
    "c:/windows",
    "c:\\program files",
    "/etc",
    "/usr",
    "/bin",
    "/sbin",
    "/proc",
    "/sys",
    "/dev",
)


def validate_repo_id(repo_id: str) -> str:
    """Validate Hugging Face or local namespace/model repository identifier."""
    clean = (repo_id or "").strip()
    if not clean or ".." in clean or "\\" in clean or "\x00" in clean:
        raise ValueError("Invalid repository ID: traversal characters are forbidden")
    if not _REPO_ID_PATTERN.match(clean):
        raise ValueError(
            "Invalid repository ID format. Expected '<owner>/<model-name>' using alphanumeric, '.', '_', or '-' characters."
        )
    owner, name = clean.split("/", 1)
    if owner in (".", "..") or name in (".", ".."):
        raise ValueError("Invalid repository ID segments")
    return clean


def validate_revision(revision: Optional[str]) -> str:
    clean = (revision or "main").strip() or "main"
    if ".." in clean or "\\" in clean or "\x00" in clean or clean.startswith("/"):
        raise ValueError("Invalid revision identifier")
    if not _REVISION_PATTERN.match(clean):
        raise ValueError("Invalid revision format")
    return clean


def validate_local_import_path(raw_path: str) -> Path:
    """Validate and resolve a local model directory path safely."""
    text_path = (raw_path or "").strip()
    if not text_path or "\x00" in text_path:
        raise ValueError("Local model path is required")
    resolved = Path(text_path).expanduser().resolve()
    lower = str(resolved).lower()
    for prefix in _FORBIDDEN_LOCAL_PREFIXES:
        if lower == prefix or lower.startswith(prefix + os.sep) or lower.startswith(prefix + "/"):
            raise ValueError("Access to system directories is forbidden")
    if not resolved.exists() or not resolved.is_dir():
        raise ValueError(f"Local model directory does not exist: {resolved}")
    return resolved


def _derive_cipher_key() -> bytes:
    secret = (settings.JWT_SECRET_KEY or "vcamp-fallback-dev-key").encode("utf-8")
    return hashlib.sha256(b"vcamp_ai_platform_secret_v1:" + secret).digest()


def encrypt_secret(plaintext: str) -> str:
    """Authenticated stream-cipher encryption for storing HF tokens safely in DB."""
    raw = (plaintext or "").strip()
    if not raw:
        return ""
    key = _derive_cipher_key()
    nonce = secrets.token_bytes(16)
    data = raw.encode("utf-8")
    keystream = bytearray()
    counter = 0
    while len(keystream) < len(data):
        block = hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest()
        keystream.extend(block)
        counter += 1
    cipher = bytes(b ^ k for b, k in zip(data, keystream[: len(data)]))
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).hexdigest()[:32]
    return "enc:v1:" + base64.urlsafe_b64encode(nonce).decode("ascii") + ":" + mac + ":" + base64.urlsafe_b64encode(cipher).decode("ascii")


def decrypt_secret(stored: str) -> str:
    val = (stored or "").strip()
    if not val:
        return ""
    if not val.startswith("enc:v1:"):
        return val
    try:
        _, _, nonce_b64, mac_hex, cipher_b64 = val.split(":", 4)
        key = _derive_cipher_key()
        nonce = base64.urlsafe_b64decode(nonce_b64.encode("ascii"))
        cipher = base64.urlsafe_b64decode(cipher_b64.encode("ascii"))
        expected_mac = hmac.new(key, nonce + cipher, hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(mac_hex, expected_mac):
            return ""
        keystream = bytearray()
        counter = 0
        while len(keystream) < len(cipher):
            keystream.extend(hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest())
            counter += 1
        plain = bytes(b ^ k for b, k in zip(cipher, keystream[: len(cipher)]))
        return plain.decode("utf-8")
    except Exception:
        return ""


class AIStorageManager:
    """Manages separated AI storage directories, disk bounds, and safe path resolution."""

    def __init__(self) -> None:
        self._stats_lock = threading.Lock()
        self._stats_cache: Optional[Tuple[str, float, Dict[str, float]]] = None

    def invalidate_cache(self) -> None:
        with self._stats_lock:
            self._stats_cache = None

    def get_root_dir(self, db: Optional[Session] = None) -> Path:
        root = settings.AI_STORAGE_DIR
        if db is not None:
            row = db.query(AIPlatformSetting).filter(AIPlatformSetting.key == "ai_storage_dir").first()
            if row and row.value.strip():
                root = Path(row.value.strip()).expanduser()
        resolved = root.resolve()
        self.ensure_layout(resolved)
        return resolved

    def ensure_layout(self, root: Optional[Path] = None) -> Dict[str, Path]:
        base = (root or settings.AI_STORAGE_DIR).resolve()
        dirs = {
            "root": base,
            "cache": base / "cache",
            "installed": base / "installed",
            "tmp": base / "tmp",
            "metadata": base / "metadata",
            "logs": base / "logs",
        }
        for p in dirs.values():
            p.mkdir(parents=True, exist_ok=True)
        return dirs

    def get_subdirs(self, db: Optional[Session] = None) -> Dict[str, Path]:
        return self.ensure_layout(self.get_root_dir(db))

    def safe_installed_model_dir(self, repo_id: str, revision: str, db: Optional[Session] = None) -> Path:
        clean_repo = validate_repo_id(repo_id)
        clean_rev = validate_revision(revision)
        dirs = self.get_subdirs(db)
        installed_root = dirs["installed"].resolve()
        slug = clean_repo.replace("/", "__")
        rev_slug = re.sub(r"[^A-Za-z0-9._-]", "_", clean_rev)
        target = (installed_root / slug / rev_slug).resolve()
        if not target.is_relative_to(installed_root):
            raise ValueError("Resolved model storage path escapes installed root")
        return target

    def safe_temp_dir(self, job_uuid: str, db: Optional[Session] = None) -> Path:
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "", job_uuid or "")
        if not safe_id:
            raise ValueError("Invalid job identifier")
        dirs = self.get_subdirs(db)
        tmp_root = dirs["tmp"].resolve()
        target = (tmp_root / safe_id).resolve()
        if not target.is_relative_to(tmp_root):
            raise ValueError("Resolved temp directory escapes tmp root")
        target.mkdir(parents=True, exist_ok=True)
        return target

    @staticmethod
    def dir_size_bytes(path: Path) -> int:
        if not path.exists():
            return 0
        if path.is_file():
            return path.stat().st_size
        total = 0
        for root, _, files in os.walk(path):
            for fname in files:
                fpath = Path(root) / fname
                try:
                    total += fpath.stat().st_size
                except OSError:
                    pass
        return total

    def get_storage_stats(self, db: Optional[Session] = None, force: bool = False) -> Dict[str, float]:
        dirs = self.get_subdirs(db)
        root_key = str(dirs["root"])
        now = time.monotonic()
        if not force:
            with self._stats_lock:
                if self._stats_cache and self._stats_cache[0] == root_key and (now - self._stats_cache[1]) < 10.0:
                    return dict(self._stats_cache[2])

        usage = shutil.disk_usage(dirs["root"])
        installed_bytes = self.dir_size_bytes(dirs["installed"])
        cache_bytes = self.dir_size_bytes(dirs["cache"])
        tmp_bytes = self.dir_size_bytes(dirs["tmp"])
        stats = {
            "root_dir": str(dirs["root"]),
            "cache_dir": str(dirs["cache"]),
            "installed_dir": str(dirs["installed"]),
            "tmp_dir": str(dirs["tmp"]),
            "metadata_dir": str(dirs["metadata"]),
            "logs_dir": str(dirs["logs"]),
            "disk_total_gb": round(usage.total / (1024 ** 3), 2),
            "disk_free_gb": round(usage.free / (1024 ** 3), 2),
            "installed_mb": round(installed_bytes / (1024 ** 2), 2),
            "cache_mb": round(cache_bytes / (1024 ** 2), 2),
            "tmp_mb": round(tmp_bytes / (1024 ** 2), 2),
            "total_model_storage_mb": round((installed_bytes + cache_bytes + tmp_bytes) / (1024 ** 2), 2),
        }
        with self._stats_lock:
            self._stats_cache = (root_key, now, dict(stats))
        return stats

    def check_disk_space(self, required_bytes: int, db: Optional[Session] = None, min_free_buffer_mb: int = 512) -> Tuple[bool, int]:
        dirs = self.get_subdirs(db)
        free_bytes = shutil.disk_usage(dirs["root"]).free
        buffer_bytes = min_free_buffer_mb * 1024 * 1024
        ok = free_bytes >= (max(0, required_bytes) + buffer_bytes)
        return ok, free_bytes

    def safe_remove_installed_dir(self, local_path: Optional[str], db: Optional[Session] = None) -> bool:
        if not local_path:
            return False
        dirs = self.get_subdirs(db)
        installed_root = dirs["installed"].resolve()
        target = Path(local_path).resolve()
        if not target.is_relative_to(installed_root) or target == installed_root:
            return False
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
            # Remove empty parent repo folder if no other versions remain
            parent = target.parent
            if parent != installed_root and parent.is_relative_to(installed_root):
                try:
                    if not any(parent.iterdir()):
                        parent.rmdir()
                except OSError:
                    pass
            return True
        return False


storage_manager = AIStorageManager()
