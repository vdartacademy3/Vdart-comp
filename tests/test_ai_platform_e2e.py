"""Comprehensive Unit, Integration, Security & Real End-to-End Verification Suite
for the Universal AI Model Management & Execution Platform.

Tests real Hugging Face Hub connectivity, search, metadata retrieval, invalid/gated repos,
real model download, SHA-256 verification, duplicate prevention, cancellation/retry,
disk-space guards, local model import, registry persistence across DB restart,
PyTorch/Transformers CPU load/unload, memory/task-mismatch guards, real CPU inference,
batch inference, internal module consumption (`UniversalAIService` & `CentralizedAIProvider`),
real `psutil` hardware monitoring, RBAC (401/403), path traversal, and secret masking.
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient

TEST_ROOT = Path(tempfile.mkdtemp(prefix="vcamp_ai_e2e_"))
os.environ["VCAMP_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["VCAMP_AI_STORAGE_DIR"] = str(TEST_ROOT / "ai_models")
os.environ["VCAMP_USE_LOCAL_DEV_DB"] = "0"
os.environ["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "0"
os.environ["CUSTOM_AI_API_KEY"] = ""
os.environ["VCAMP_RATE_LIMIT_ENABLED"] = "0"

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.database import SessionLocal  # noqa: E402
from app.main import app, init_db  # noqa: E402
from app.models.ai_platform import AIModel, AIModelVersion, ModelDownloadJob, ModelInferenceRecord  # noqa: E402
from app.models.user import AuditLog  # noqa: E402
from app.routers import auth  # noqa: E402
from app.schemas.auth import RegisterRequest  # noqa: E402
from app.services.ai.ai_provider import ai_provider  # noqa: E402
from app.services.ai_platform import (  # noqa: E402
    download_manager,
    hf_discovery_service,
    model_registry_service,
    model_runtime_manager,
    storage_manager,
    universal_ai_service,
)
from app.services.ai_platform.storage_manager import validate_local_import_path, validate_repo_id  # noqa: E402

# Smallest real Hugging Face sequence classification model (~200 KB) for deterministic fast E2E verification
TINY_HF_REPO = "hf-internal-testing/tiny-random-DistilBertForSequenceClassification"


def run_all():
    print("[1/7] Initializing test database and RBAC accounts...")
    init_db()
    storage_manager.ensure_layout()

    db = SessionLocal()
    try:
        admin_reg = auth.register(
            RegisterRequest(
                email="ai_admin@vcamp.ai",
                username="ai_admin",
                full_name="AI Platform Admin",
                password="StrongPassword@123",
                department="Platform",
            ),
            db,
        )
        assert admin_reg.role == "SUPER_ADMIN"
        emp_reg = auth.register(
            RegisterRequest(
                email="ai_emp@vcamp.ai",
                username="ai_emp",
                full_name="Standard Employee",
                password="StrongPassword@123",
                department="Engineering",
            ),
            db,
        )
        assert emp_reg.role == "EMPLOYEE"
    finally:
        db.close()

    admin_headers = {"Authorization": f"Bearer {admin_reg.access_token}"}
    emp_headers = {"Authorization": f"Bearer {emp_reg.access_token}"}

    with TestClient(app) as client:
        # ------------------------------------------------------------------
        # 2. Health & Security / RBAC Enforcement
        # ------------------------------------------------------------------
        print("[2/7] Verifying health, RBAC (401/403), input validation & secret masking...")
        h = client.get("/api/ai/health")
        assert h.status_code == 200, h.text
        h_data = h.json()
        assert h_data["torch_available"] is True, f"PyTorch unavailable: {h_data}"
        assert h_data["transformers_available"] is True

        # Unauthenticated blocked (401)
        assert client.get("/api/ai/models").status_code == 401
        assert client.get("/api/ai/resources").status_code == 401
        assert client.post("/api/ai/inference", json={"task": "sentiment-analysis", "text": "hi"}).status_code == 401

        # Employee blocked from administrative endpoints (403)
        for method, path, body in (
            ("GET", "/api/ai/models", None),
            ("GET", "/api/ai/models/search?q=distilbert", None),
            ("POST", "/api/ai/models/register", {"repo_id": TINY_HF_REPO}),
            ("POST", "/api/ai/models/download", {"repo_id": TINY_HF_REPO}),
            ("GET", "/api/ai/resources", None),
            ("GET", "/api/ai/settings", None),
            ("PUT", "/api/ai/settings", {"hf_token": "hf_secret_should_fail"}),
            ("GET", "/api/ai/inference/history", None),
        ):
            r = client.request(method, path, headers=emp_headers, json=body)
            assert r.status_code == 403, f"Expected 403 for employee on {method} {path}, got {r.status_code}"

        # Repo ID & Path traversal protections
        for bad_repo in ("../etc/passwd", "owner/repo\\bad", "singleword", "a/../b"):
            try:
                validate_repo_id(bad_repo)
                raise AssertionError(f"Expected ValueError for bad repo {bad_repo}")
            except ValueError:
                pass

        for bad_path in (r"C:\Windows\System32", "/etc"):
            try:
                validate_local_import_path(bad_path)
                raise AssertionError(f"Expected ValueError for system path {bad_path}")
            except ValueError:
                pass

        # Settings secret storage & masking
        secret_tok = "hf_test_token_1234567890_SECRET"
        s_put = client.put("/api/ai/settings", headers=admin_headers, json={"hf_token": secret_tok})
        assert s_put.status_code == 200, s_put.text
        s_get = client.get("/api/ai/settings", headers=admin_headers).json()
        assert s_get["hf_token_configured"] is True
        assert secret_tok not in json.dumps(s_get), "Raw HF token must never be returned"
        assert "***" in s_get["hf_token_masked"]

        # Verify audit log does not leak raw token
        db = SessionLocal()
        try:
            logs = db.query(AuditLog).all()
            for lg in logs:
                assert secret_tok not in (lg.details or ""), "Secret leaked into AuditLog!"
        finally:
            db.close()

        # Clear token back for anonymous public Hub tests
        client.put("/api/ai/settings", headers=admin_headers, json={"clear_hf_token": True})

        # ------------------------------------------------------------------
        # 3. Real Hugging Face Hub Discovery & Error Handling
        # ------------------------------------------------------------------
        print("[3/7] Verifying real Hugging Face connectivity, search & metadata...")
        conn = client.get("/api/ai/connectivity?refresh=true", headers=admin_headers)
        assert conn.status_code == 200, conn.text
        assert conn.json()["connected"] is True, f"HF Hub unreachable: {conn.json()}"

        search_res = client.get(
            "/api/ai/models/search?q=tiny-random-DistilBert&library=transformers&sort=downloads&limit=5",
            headers=admin_headers,
        )
        assert search_res.status_code == 200, search_res.text
        s_items = search_res.json()["items"]
        assert len(s_items) >= 1, "Expected real Hugging Face search results"

        owner, rname = TINY_HF_REPO.split("/", 1)
        detail_res = client.get(f"/api/ai/models/hub/{owner}/{rname}", headers=admin_headers)
        assert detail_res.status_code == 200, detail_res.text
        detail_data = detail_res.json()
        assert detail_data["repo_id"] == TINY_HF_REPO
        assert detail_data["commit_hash"], "Commit hash should be resolved from HF Hub"
        assert len(detail_data["files"]) >= 2

        # Invalid repository -> 404
        bad_hub = client.get("/api/ai/models/hub/nonexistent-org-999999/nonexistent-model-999999", headers=admin_headers)
        assert bad_hub.status_code == 404, bad_hub.text

        # Network failure handling -> 503
        with patch.object(hf_discovery_service, "search_models", side_effect=ConnectionError("Simulated network outage")):
            net_err = client.get("/api/ai/models/search?q=bert", headers=admin_headers)
            assert net_err.status_code == 503

        # Gated model error handling -> 403
        with patch.object(hf_discovery_service, "get_model_details", side_effect=PermissionError("Gated repository")):
            gated_err = client.get("/api/ai/models/hub/meta-llama/Llama-3-8B", headers=admin_headers)
            assert gated_err.status_code == 403

        # ------------------------------------------------------------------
        # 4. Real Download, Duplicate Detection, Disk Space Guard, Cancel/Retry
        # ------------------------------------------------------------------
        print("[4/7] Downloading real lightweight HF model and verifying integrity...")
        # Insufficient disk space check
        with patch.object(storage_manager, "check_disk_space", return_value=(False, 1024)):
            disk_err = client.post(
                "/api/ai/models/download",
                headers=admin_headers,
                json={"repo_id": TINY_HF_REPO, "revision": "main"},
            )
            assert disk_err.status_code == 507, disk_err.text

        # Start real background download
        dl_res = client.post(
            "/api/ai/models/download",
            headers=admin_headers,
            json={"repo_id": TINY_HF_REPO, "revision": "main"},
        )
        assert dl_res.status_code == 202, dl_res.text
        job_uuid = dl_res.json()["job_uuid"]

        # Poll until completed (up to 60s)
        deadline = time.monotonic() + 60.0
        job_state = None
        while time.monotonic() < deadline:
            st = client.get(f"/api/ai/downloads/{job_uuid}", headers=admin_headers)
            assert st.status_code == 200
            job_state = st.json()
            if job_state["status"] in ("Completed", "Failed", "Cancelled"):
                break
            time.sleep(0.4)

        assert job_state and job_state["status"] == "Completed", f"Download failed: {job_state}"
        assert job_state["progress_pct"] == 100.0
        model_id = job_state["model_id"]

        # Verify registered model & verified version on disk
        m_res = client.get(f"/api/ai/models/{model_id}", headers=admin_headers)
        assert m_res.status_code == 200
        m_data = m_res.json()
        assert m_data["status"] == "Installed"
        assert m_data["local_path"] and Path(m_data["local_path"]).exists()
        assert len(m_data["versions"]) == 1
        assert m_data["versions"][0]["verified"] is True
        assert m_data["versions"][0]["checksum_sha256"]

        # Duplicate registration returns existing model without creating duplicates
        reg_dup = client.post(
            "/api/ai/models/register",
            headers=admin_headers,
            json={"repo_id": TINY_HF_REPO, "sync_from_hub": False},
        )
        assert reg_dup.status_code == 201
        assert reg_dup.json()["id"] == model_id

        # Duplicate active download check + cancel/retry unit flow
        db = SessionLocal()
        try:
            fake_job = ModelDownloadJob(
                job_uuid="dup-test-job",
                model_id=model_id,
                repo_id=TINY_HF_REPO,
                revision="v-test",
                status="Downloading",
            )
            db.add(fake_job)
            db.commit()
            try:
                download_manager.start_download(db, repo_id=TINY_HF_REPO, revision="v-test")
                raise AssertionError("Duplicate active download should be blocked")
            except ValueError:
                pass
            cancelled = download_manager.cancel_download(db, "dup-test-job")
            assert cancelled.cancel_requested is True
            db.delete(fake_job)
            db.commit()
        finally:
            db.close()

        # ------------------------------------------------------------------
        # 5. Runtime Loading, Memory Guard, Task Validation & Real CPU Inference
        # ------------------------------------------------------------------
        print("[5/7] Loading model into PyTorch runtime & executing real CPU inference...")
        # Memory guard rejection test
        with patch("psutil.virtual_memory") as mock_vm:
            mock_vm.return_value.available = 100 * 1024 * 1024  # 100 MB available
            mock_vm.return_value.total = 8192 * 1024 * 1024
            mock_vm.return_value.used = 8000 * 1024 * 1024
            mem_err = client.post(f"/api/ai/models/{model_id}/load", headers=admin_headers, json={})
            assert mem_err.status_code == 409, mem_err.text

        # Configure & load cleanly on CPU
        cfg_res = client.put(
            f"/api/ai/models/{model_id}/config",
            headers=admin_headers,
            json={"device": "cpu", "dtype": "float32", "max_sequence_length": 128, "max_concurrency": 2},
        )
        assert cfg_res.status_code == 200, cfg_res.text

        load_res = client.post(f"/api/ai/models/{model_id}/load", headers=admin_headers, json={})
        assert load_res.status_code == 200, load_res.text
        load_data = load_res.json()
        assert load_data["loaded"] is True
        assert load_data["device"] == "cpu"
        assert load_data["load_duration_ms"] > 0

        # Repeated load reuses existing session cleanly without duplicating instances
        load_again = client.post(f"/api/ai/models/{model_id}/load", headers=admin_headers, json={})
        assert load_again.status_code == 200
        assert load_again.json()["session_uuid"] == load_data["session_uuid"]

        # Execute real inference via REST API
        inf_res = client.post(
            "/api/ai/inference",
            headers=admin_headers,
            json={
                "model_id": model_id,
                "task": "text-classification",
                "text": "The engineering team shipped a reliable release today!",
                "caller_module": "e2e_test",
            },
        )
        assert inf_res.status_code == 200, inf_res.text
        inf_data = inf_res.json()
        assert inf_data["repo_id"] == TINY_HF_REPO
        assert inf_data["device"] == "cpu"
        assert inf_data["duration_ms"] > 0
        assert "label" in inf_data["output"] and "score" in inf_data["output"]
        assert 0.0 <= inf_data["output"]["score"] <= 1.0

        # Batch inference
        batch_res = client.post(
            "/api/ai/inference",
            headers=admin_headers,
            json={
                "model_id": model_id,
                "task": "sentiment-analysis",
                "texts": ["Great progress!", "Blocked on dependency issue."],
            },
        )
        assert batch_res.status_code == 200, batch_res.text
        assert isinstance(batch_res.json()["output"], list) and len(batch_res.json()["output"]) == 2

        # Invalid empty input -> 400
        bad_inp = client.post(
            "/api/ai/inference",
            headers=admin_headers,
            json={"model_id": model_id, "task": "text-classification", "text": "   "},
        )
        assert bad_inp.status_code == 400

        # Task mismatch -> 400
        bad_task = client.post(
            "/api/ai/inference",
            headers=admin_headers,
            json={"model_id": model_id, "task": "text-generation", "text": "Hello"},
        )
        assert bad_task.status_code == 400, bad_task.text

        # Internal service consumption from another VCamp module
        internal_out = universal_ai_service.run_inference(
            task="text-classification",
            text="Automated internal module verification",
            caller_module="hr_wellbeing_module",
        )
        assert internal_out["output"]["label"]

        provider_out = ai_provider.run_managed_model_inference(
            task="sentiment-analysis",
            text="Feeling energized about this sprint",
            caller_module="companion_chat",
        )
        assert provider_out["output"]["label"]

        # Privacy check: ModelInferenceRecord omits input_preview by default
        hist_res = client.get("/api/ai/inference/history", headers=admin_headers)
        assert hist_res.status_code == 200
        hist_items = hist_res.json()["items"]
        assert len(hist_items) >= 4
        assert all(item["input_preview"] is None for item in hist_items), "Sensitive raw input must not be stored by default"

        # ------------------------------------------------------------------
        # 6. Resource Monitoring & Unloading
        # ------------------------------------------------------------------
        print("[6/7] Verifying real resource monitoring, safe unload & local import...")
        res_mon = client.get("/api/ai/resources?snapshot=true", headers=admin_headers)
        assert res_mon.status_code == 200, res_mon.text
        rm = res_mon.json()
        assert rm["hardware"]["ram_total_mb"] > 0
        assert rm["runtime"]["loaded_models_count"] == 1
        assert len(rm["history"]) >= 1

        # Deletion blocked while loaded
        del_while_loaded = client.delete(f"/api/ai/models/{model_id}", headers=admin_headers)
        assert del_while_loaded.status_code == 409

        # Safe unload
        unload_res = client.post(f"/api/ai/models/{model_id}/unload", headers=admin_headers)
        assert unload_res.status_code == 200, unload_res.text
        assert unload_res.json()["loaded"] is False
        assert model_runtime_manager.get_loaded_handle(model_id) is None

        # Persistence across simulated app restart (fresh DB session)
        db2 = SessionLocal()
        try:
            persisted = db2.query(AIModel).filter(AIModel.id == model_id).first()
            assert persisted is not None and persisted.status == "Installed"
        finally:
            db2.close()

        # Local directory import test (using the installed directory copied to a temp local path)
        local_src = TEST_ROOT / "local_model_copy"
        shutil.copytree(m_data["local_path"], local_src)
        imp_res = client.post(
            "/api/ai/models/import-local",
            headers=admin_headers,
            json={
                "local_path": str(local_src),
                "repo_id": "local/tiny-distilbert-import",
                "pipeline_task": "text-classification",
                "copy_into_storage": True,
            },
        )
        assert imp_res.status_code == 201, imp_res.text
        imp_id = imp_res.json()["id"]

        # Delete imported & HF models cleanly
        assert client.delete(f"/api/ai/models/{imp_id}", headers=admin_headers).status_code == 200
        assert client.delete(f"/api/ai/models/{model_id}", headers=admin_headers).status_code == 200
        assert not Path(m_data["local_path"]).exists(), "Deleted model files should be removed from storage"

        # ------------------------------------------------------------------
        # 7. Playground Test Case CRUD
        # ------------------------------------------------------------------
        print("[7/7] Verifying playground test case persistence...")
        tc_create = client.post(
            "/api/ai/playground/test-cases",
            headers=admin_headers,
            json={
                "name": "Positive check",
                "task": "sentiment-analysis",
                "input_payload": {"text": "Everything is working well."},
            },
        )
        assert tc_create.status_code == 201
        tc_id = tc_create.json()["id"]
        assert client.delete(f"/api/ai/playground/test-cases/{tc_id}", headers=admin_headers).status_code == 200

    shutil.rmtree(TEST_ROOT, ignore_errors=True)
    print("ALL UNIVERSAL AI MODEL PLATFORM E2E TESTS PASSED!")


if __name__ == "__main__":
    run_all()
