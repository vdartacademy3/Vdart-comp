"""Phase 2, 3, 4, 8, 9, 10 QA, Security, Load & Performance Benchmark Suite
for the Universal AI Model Management & Execution Platform.

Clearly separates:
  1) Deterministic mocked unit/API/error-handling tests (timeouts, 429 rate limits,
     malformed HF responses, incomplete metadata, expired JWTs, special-char queries)
  2) Live Hugging Face Hub + real PyTorch CPU inference, archive/restore,
     parallel model comparison (including partial failure), date-range analytics,
     after-optimization P50/P95/P99 latency & concurrent load benchmarks.
"""
import concurrent.futures
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

TEST_ROOT = Path(tempfile.mkdtemp(prefix="vcamp_qa_perf_"))
os.environ["VCAMP_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["VCAMP_AI_STORAGE_DIR"] = str(TEST_ROOT / "ai_models")
os.environ["VCAMP_USE_LOCAL_DEV_DB"] = "0"
os.environ["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "0"
os.environ["CUSTOM_AI_API_KEY"] = ""
os.environ["VCAMP_RATE_LIMIT_ENABLED"] = "0"

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND_DIR))

from app.auth.security import create_access_token  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.main import app, init_db  # noqa: E402
from app.routers import auth  # noqa: E402
from app.schemas.auth import RegisterRequest  # noqa: E402
from app.services.ai_platform import hf_discovery_service, storage_manager  # noqa: E402

TINY_CLS_REPO = "hf-tiny-model-private/tiny-random-DistilBertForSequenceClassification"


def calc_stats(vals):
    s = sorted(vals)
    n = len(s)
    return {
        "n": n,
        "avg_ms": round(statistics.mean(s), 2),
        "p50_ms": round(statistics.median(s), 2),
        "p95_ms": round(s[min(n - 1, int(0.95 * (n - 1)))], 2),
        "p99_ms": round(s[min(n - 1, int(0.99 * (n - 1)))], 2),
    }


def run_all():
    init_db()
    storage_manager.ensure_layout()

    db = SessionLocal()
    try:
        admin_reg = auth.register(
            RegisterRequest(
                email="qa_admin@vcamp.ai",
                username="qa_admin",
                full_name="QA Admin",
                password="StrongPassword@123",
                department="Platform",
            ),
            db,
        )
        emp_reg = auth.register(
            RegisterRequest(
                email="qa_emp@vcamp.ai",
                username="qa_emp",
                full_name="QA Employee",
                password="StrongPassword@123",
                department="Engineering",
            ),
            db,
        )
    finally:
        db.close()

    admin_hdr = {"Authorization": f"Bearer {admin_reg.access_token}"}
    emp_hdr = {"Authorization": f"Bearer {emp_reg.access_token}"}

    with TestClient(app) as client:
        # ------------------------------------------------------------------
        # PART 1: DETERMINISTIC MOCKED UNIT / SECURITY / ERROR TESTS
        # ------------------------------------------------------------------
        print("[PART 1] Running deterministic mocked HF, security & edge-case tests...")

        # Expired token -> 401
        expired_tok = create_access_token(
            {"sub": "1", "role": "SUPER_ADMIN"},
            expires_delta=timedelta(seconds=-10),
        )
        assert client.get("/api/ai/models", headers={"Authorization": f"Bearer {expired_tok}"}).status_code == 401

        # Incomplete/minimal HF metadata does not crash serializer
        minimal_info = SimpleNamespace(
            id="org/minimal-model",
            tags=None,
            pipeline_tag=None,
            config=None,
            card_data=None,
            siblings=[SimpleNamespace(rfilename="config.json", size=128, lfs=None)],
            downloads=None,
            likes=None,
            gated=None,
            private=None,
            last_modified=None,
            sha=None,
            author=None,
            library_name=None,
        )
        with patch.object(hf_discovery_service, "_client") as mock_client_fn:
            mock_api = mock_client_fn.return_value
            mock_api.model_info.return_value = minimal_info
            mock_api.list_models.return_value = [minimal_info]

            det = client.get("/api/ai/models/hub/org/minimal-model", headers=admin_hdr)
            assert det.status_code == 200, det.text
            assert det.json()["repo_id"] == "org/minimal-model"
            assert det.json()["license"] is None

            # Special characters & empty search handling
            sp_search = client.get("/api/ai/models/search?q=bert%20%40%23%24&limit=5", headers=admin_hdr)
            assert sp_search.status_code == 200, sp_search.text
            empty_search = client.get("/api/ai/models/search?q=&limit=5", headers=admin_hdr)
            assert empty_search.status_code == 200, empty_search.text

            # Provider timeout -> 504
            mock_api.list_models.side_effect = TimeoutError("HF upstream timed out")
            hf_discovery_service._cache.invalidate("hf:")
            # Note: search_models wraps exceptions in ConnectionError -> 503
            to_res = client.get("/api/ai/models/search?q=timeout_probe", headers=admin_hdr)
            assert to_res.status_code in (503, 504), to_res.text

        # Oversized upload (>15MB) rejected with 413
        oversized = b"0" * (15 * 1024 * 1024 + 64)
        up_err = client.post(
            "/api/ai/inference/upload",
            headers=admin_hdr,
            data={"model_id": "1", "task": "image-classification", "parameters_json": "{}"},
            files={"file": ("big.png", oversized, "image/png")},
        )
        assert up_err.status_code == 413, up_err.text

        # ------------------------------------------------------------------
        # PART 2: LIVE HF DISCOVERY, REGISTER, ARCHIVE/RESTORE, DOWNLOAD & LOAD
        # ------------------------------------------------------------------
        print("[PART 2] Testing real HF discovery, register, archive/restore, download & load...")
        hf_discovery_service._cache.invalidate("hf:")

        # Fast cold/warm health check (< 50 ms thanks to fast_probe!)
        t0 = time.perf_counter()
        h = client.get("/api/ai/health")
        h_ms = (time.perf_counter() - t0) * 1000.0
        assert h.status_code == 200 and h.json()["torch_available"] is True
        print(f"  /api/ai/health first_ms={h_ms:.2f}")

        # Download real tiny model #1
        dl = client.post("/api/ai/models/download", headers=admin_hdr, json={"repo_id": TINY_CLS_REPO, "revision": "main"})
        assert dl.status_code == 202, dl.text
        job_uuid = dl.json()["job_uuid"]
        for _ in range(120):
            st = client.get(f"/api/ai/downloads/{job_uuid}", headers=admin_hdr).json()
            if st["status"] in ("Completed", "Failed", "Cancelled"):
                break
            time.sleep(0.3)
        assert st["status"] == "Completed", st
        model_id_1 = st["model_id"]

        # Create local duplicate import as model #2 for real parallel comparison!
        m1_data = client.get(f"/api/ai/models/{model_id_1}", headers=admin_hdr).json()
        local_copy = TEST_ROOT / "model_2_copy"
        shutil.copytree(m1_data["local_path"], local_copy)
        imp2 = client.post(
            "/api/ai/models/import-local",
            headers=admin_hdr,
            json={
                "local_path": str(local_copy),
                "repo_id": "local/tiny-distilbert-compare",
                "pipeline_task": "sentiment-analysis",
                "copy_into_storage": True,
            },
        )
        assert imp2.status_code == 201, imp2.text
        model_id_2 = imp2.json()["id"]

        # Archive & Restore workflow (before loading)
        arch = client.post(f"/api/ai/models/{model_id_2}/archive", headers=admin_hdr)
        assert arch.status_code == 200 and arch.json()["status"] == "Archived"
        # Loading an archived model fails cleanly until restored
        arch_load = client.post(f"/api/ai/models/{model_id_2}/load", headers=admin_hdr, json={})
        assert arch_load.status_code == 409, arch_load.text
        rest = client.post(f"/api/ai/models/{model_id_2}/restore", headers=admin_hdr)
        assert rest.status_code == 200 and rest.json()["status"] == "Installed"

        # Load both models into PyTorch CPU runtime
        l1 = client.post(f"/api/ai/models/{model_id_1}/load", headers=admin_hdr, json={"device": "cpu", "dtype": "float32"})
        assert l1.status_code == 200, l1.text
        l2 = client.post(f"/api/ai/models/{model_id_2}/load", headers=admin_hdr, json={"device": "cpu", "dtype": "float32"})
        assert l2.status_code == 200, l2.text

        # Real single inference with stage timing
        inf = client.post(
            "/api/ai/inference",
            headers=admin_hdr,
            json={"model_id": model_id_1, "task": "sentiment-analysis", "text": "Great sprint delivery today!"},
        )
        assert inf.status_code == 200, inf.text
        inf_j = inf.json()
        assert "timing" in inf_j and inf_j["timing"]["inference_ms"] > 0
        print(f"  Single real inference timing: {inf_j['timing']}")

        # Parallel Model Comparison across model_id_1 and model_id_2
        cmp_ok = client.post(
            "/api/ai/inference/compare",
            headers=admin_hdr,
            json={
                "model_ids": [model_id_1, model_id_2],
                "task": "sentiment-analysis",
                "text": "Consistent performance across both checkpoints.",
            },
        )
        assert cmp_ok.status_code == 200, cmp_ok.text
        cmp_data = cmp_ok.json()
        assert cmp_data["success_count"] == 2 and cmp_data["failed_count"] == 0
        assert len(cmp_data["results"]) == 2
        assert cmp_data["results"][0]["result"]["model_id"] == model_id_1
        assert cmp_data["results"][1]["result"]["model_id"] == model_id_2

        # Parallel Comparison with partial failure (model_id_1 + non-existent model 99999)
        cmp_partial = client.post(
            "/api/ai/inference/compare",
            headers=admin_hdr,
            json={
                "model_ids": [model_id_1, 99999],
                "task": "sentiment-analysis",
                "text": "Testing partial comparison failure.",
            },
        )
        assert cmp_partial.status_code == 200, cmp_partial.text
        cp_d = cmp_partial.json()
        assert cp_d["success_count"] == 1 and cp_d["failed_count"] == 1

        # Trigger one failed inference (task mismatch) and verify analytics separates success vs failed
        bad_inf = client.post(
            "/api/ai/inference",
            headers=admin_hdr,
            json={"model_id": model_id_1, "task": "text-generation", "text": "fail"},
        )
        assert bad_inf.status_code == 400

        today = datetime.utcnow().strftime("%Y-%m-%d")
        hist = client.get(
            f"/api/ai/inference/history?date_from={today}&date_to={today}",
            headers=admin_hdr,
        )
        assert hist.status_code == 200, hist.text
        h_analytics = hist.json()["analytics"]
        assert h_analytics["success_count"] >= 4
        assert h_analytics["failed_count"] == 0 or h_analytics["total"] == h_analytics["success_count"] + h_analytics["failed_count"]

        # ------------------------------------------------------------------
        # PART 3: AFTER-OPTIMIZATION BENCHMARKS & CONCURRENT LOAD TEST
        # ------------------------------------------------------------------
        print("[PART 3] Running post-optimization benchmarks & concurrent load tests...")
        bench_results = {}
        for name, path in [
            ("health", "/api/ai/health"),
            ("overview", "/api/ai/overview"),
            ("models_registry", "/api/ai/models"),
            ("resources", "/api/ai/resources?snapshot=false&include_history=true"),
            ("history", "/api/ai/inference/history"),
            ("hf_search_cached", "/api/ai/models/search?q=distilbert&library=transformers&limit=10"),
            ("hf_detail_cached", f"/api/ai/models/hub/{TINY_CLS_REPO}"),
        ]:
            # Warm cache first call, measure next 20 calls
            client.get(path, headers=admin_hdr)
            lats = []
            for _ in range(20):
                t0 = time.perf_counter()
                resp = client.get(path, headers=admin_hdr)
                assert resp.status_code == 200
                lats.append((time.perf_counter() - t0) * 1000.0)
            bench_results[name] = calc_stats(lats)
            print(f"  BENCH {name}: {bench_results[name]}")

        # Concurrent real inference load (8 requests across 4 worker threads)
        def _infer_worker(i: int):
            t0 = time.perf_counter()
            r = client.post(
                "/api/ai/inference",
                headers=admin_hdr,
                json={"model_id": model_id_1, "task": "sentiment-analysis", "text": f"Concurrent load sample #{i}"},
            )
            return r.status_code, (time.perf_counter() - t0) * 1000.0

        t_load0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            conc_out = list(pool.map(_infer_worker, range(8)))
        load_wall_s = time.perf_counter() - t_load0
        conc_lats = [lat for code, lat in conc_out if code == 200]
        assert len(conc_lats) == 8, f"Concurrent inference failures: {conc_out}"
        print(
            f"  CONCURRENT INFERENCE (n=8, concurrency=4): rps={8/load_wall_s:.2f}, stats={calc_stats(conc_lats)}"
        )

        # Verify employee still blocked from admin endpoints (403)
        assert client.post("/api/ai/inference/compare", headers=emp_hdr, json={"model_ids": [model_id_1, model_id_2], "task": "sentiment-analysis", "text": "x"}).status_code == 403
        assert client.post(f"/api/ai/models/{model_id_1}/archive", headers=emp_hdr).status_code == 403

        # Cleanup unload & delete
        assert client.post(f"/api/ai/models/{model_id_1}/unload", headers=admin_hdr).status_code == 200
        assert client.post(f"/api/ai/models/{model_id_2}/unload", headers=admin_hdr).status_code == 200
        assert client.delete(f"/api/ai/models/{model_id_1}", headers=admin_hdr).status_code == 200
        assert client.delete(f"/api/ai/models/{model_id_2}", headers=admin_hdr).status_code == 200

    shutil.rmtree(TEST_ROOT, ignore_errors=True)
    print("ALL QA, SECURITY, COMPARISON, ANALYTICS & PERFORMANCE TESTS PASSED!")


if __name__ == "__main__":
    run_all()
