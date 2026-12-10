# Universal AI Model Management & Execution Platform (`VCamp AI Infrastructure`)

## 1. Architecture
The Universal AI Model Management & Execution Platform is a centralized, reusable AI infrastructure layer built directly into **VDart Companion (VCamp)**.

```text
Dashboard AI Model Console (React + TypeScript)
   │  REST + SSE (JWT Admin-Gated)
   ▼
FastAPI API Layer (/api/ai/*)  +  Internal Python Facade (UniversalAIService)
   ├── HuggingFaceDiscoveryService  (huggingface_hub HfApi + TTL cache + timeouts)
   ├── ModelRegistryService         (SQLAlchemy + Alembic + Local Import + Versions)
   ├── ModelDownloadManager         (ThreadPoolExecutor + SHA-256 verification + SSE)
   ├── ModelRuntimeManager          (Hardware check + RAM guardrails + Load/Unload)
   ├── UniversalInferenceEngine     (8-task validation, batching, timing, privacy)
   └── ResourceMonitorService       (psutil CPU/RAM/Disk + optional nvidia-smi GPU)
   │
   ▼
Separated Storage Layout (VCAMP_AI_STORAGE_DIR)
   ├── cache/      (Hugging Face Hub download cache)
   ├── installed/  (Verified immutable model artifacts per repo & revision)
   ├── tmp/        (Atomic staging during active downloads)
   ├── metadata/   (Verification manifests)
   └── logs/       (Platform logs)
```

---

## 2. Installation
```powershell
cd backend
pip install -r requirements.txt

cd ..\dashboard
npm install
npm run build
```

On Windows, `msvc-runtime` (`>=14.44.0`) is included in `backend/requirements.txt` to ensure `VCRUNTIME140_THREADS.dll` is available for PyTorch (`torch>=2.4.0`) on Python 3.11–3.14.

---

## 3. Dependencies
- **Backend AI & Monitoring:** `huggingface-hub`, `transformers`, `torch`, `safetensors`, `pillow`, `psutil`, `msvc-runtime` (Windows).
- **Existing Platform:** `fastapi`, `uvicorn`, `sqlalchemy`, `alembic`, `pydantic`, `argon2-cffi`, `pyjwt`.
- **Optional Audio Decoding (ASR non-WAV formats):** `soundfile` / `librosa`. Standard uncompressed `.wav` PCM works natively without extra packages.

---

## 4. Hugging Face Setup
- Public repositories work immediately without authentication.
- For gated or private repositories, configure a Hugging Face Access Token (`hf_...`) via **AI Model Console -> Settings** or via the `HF_TOKEN` / `HUGGINGFACE_HUB_TOKEN` environment variable.
- Connectivity status (`GET /api/ai/connectivity`) reports live API reachability, token configuration (masked), and authenticated Hugging Face username.

---

## 5. Authentication Setup
- All administrative AI operations (discovery, registration, local import, downloading, loading/unloading, configuration, resource monitoring, history, and settings) require an authenticated `ADMIN` or `SUPER_ADMIN` JWT (`require_admin`).
- Standard `EMPLOYEE` and `HR` accounts receive HTTP `403 Forbidden` on administrative endpoints.
- Unauthenticated requests receive HTTP `401 Unauthorized`.

---

## 6. Model Storage Configuration
- Default root: `<VCAMP_DATA_DIR>/ai_models` (desktop: `%APPDATA%\VDart Companion\data\ai_models`; dev: `backend/ai_models`).
- Override via environment variable `VCAMP_AI_STORAGE_DIR` or dynamically in **AI Model Console -> Settings**.
- Subdirectories (`cache/`, `installed/`, `tmp/`, `metadata/`, `logs/`) are automatically created and path-validated against traversal.
- Only metadata, filesystem paths, commit hashes, and SHA-256 digests are stored in SQLite/PostgreSQL—never model weight binaries.

---

## 7. Model Discovery
- Endpoint: `GET /api/ai/models/search?q=...&task=...&library=...&framework=...&tags=...&sort=downloads|likes|lastModified&limit=20&page=1`
- Detail inspection: `GET /api/ai/models/hub/{owner}/{repo_name}?revision=main`
- Returns actual repository metadata from `huggingface_hub.HfApi` (never fabricated). Results are cached for 60–120s with explicit request timeouts.

---

## 8. Model Downloads
- Start background download: `POST /api/ai/models/download` (`202 Accepted` with `job_uuid`).
- Live progress: `GET /api/ai/downloads/{job_id}` (polling) and `GET /api/ai/downloads/{job_id}/stream` (Server-Sent Events).
- Controls: `POST /api/ai/downloads/{job_id}/cancel`, `POST /api/ai/downloads/{job_id}/retry`.
- Pre-checks: duplicate active download prevention, repository access validation, and available disk space check (`507` if insufficient).
- Verification: computes SHA-256 and verifies expected file sizes/LFS hashes **before** moving artifacts into `installed/` and marking the model `Installed`.

---

## 9. Model Registration & Local Import
- Register HF model metadata: `POST /api/ai/models/register`.
- Import local directory: `POST /api/ai/models/import-local` (validates `config.json`/weights, computes manifest SHA-256, rejects system paths).
- Version switching & metadata updates: `PATCH /api/ai/models/{model_id}`.
- Deletion: `DELETE /api/ai/models/{model_id}` (blocked while loaded or downloading; deletes installed weights from managed storage).

---

## 10. Model Loading and Unloading
- Configure runtime parameters: `PUT /api/ai/models/{model_id}/config` (`device`, `dtype`, `batch_size`, `max_sequence_length`, `max_new_tokens`, `temperature`, `top_p`, `max_concurrency`).
- Load model: `POST /api/ai/models/{model_id}/load`:
  - Checks registered status, files on disk, `trust_remote_code=False` policy, hardware capabilities, `max_loaded_models`, and `psutil` available RAM guardrails.
  - Prevents duplicate runtime instances for the same model.
- Unload model: `POST /api/ai/models/{model_id}/unload`:
  - Marks `Unloading`, drains active requests, clears model/tokenizer references, runs `gc.collect()` and `torch.cuda.empty_cache()` (when CUDA is active).

---

## 11. Inference Execution
- Endpoint: `POST /api/ai/inference` (and `POST /api/ai/inference/upload` for image/audio files).
- Supported tasks:
  1. `text-classification`
  2. `sentiment-analysis`
  3. `text-generation`
  4. `summarization`
  5. `feature-extraction`
  6. `text-embeddings`
  7. `image-classification`
  8. `automatic-speech-recognition`
- Strictly validates task compatibility against the loaded model's architecture and capabilities.
- Records execution metrics (`request_id`, `model_id`, `revision`, `runtime_engine`, `device`, `duration_ms`, `confidence`) in `model_inference_records` while omitting raw sensitive input text by default (`store_input=False`).

---

## 12. Resource Monitoring
- `GET /api/ai/resources?snapshot=true&include_history=true`
- `GET /api/ai/resources/history`
- Uses `psutil` for real CPU %, RAM total/used/available, and disk free/used + directory sizes.
- Queries `nvidia-smi` / `torch.cuda` for GPU metrics when CUDA hardware is present; otherwise explicitly reports GPU as `Unavailable` (never fabricated).
- Background sampler captures persisted `ModelResourceSnapshot` rows every 30 seconds while the server is running.

---

## 13. API Documentation
Interactive OpenAPI documentation is available at `/api/docs` in development mode. Key endpoints:
- `GET /api/ai/health`
- `GET /api/ai/overview`
- `GET /api/ai/connectivity`
- `GET /api/ai/models/search`
- `GET /api/ai/models/hub/{owner}/{repo_name}`
- `GET /api/ai/models` / `GET /api/ai/models/installed` / `GET /api/ai/models/{model_id}`
- `POST /api/ai/models/register` / `POST /api/ai/models/import-local`
- `PATCH /api/ai/models/{model_id}` / `DELETE /api/ai/models/{model_id}`
- `POST /api/ai/models/download` / `GET /api/ai/downloads` / `GET /api/ai/downloads/{job_id}` / `/stream` / `/cancel` / `/retry`
- `PUT /api/ai/models/{model_id}/config` / `POST /api/ai/models/{model_id}/load` / `/unload` / `GET /status`
- `POST /api/ai/inference` / `POST /api/ai/inference/upload` / `GET /api/ai/inference/history`
- `GET /api/ai/resources` / `GET /api/ai/resources/history`
- `GET /api/ai/settings` / `PUT /api/ai/settings`

---

## 14. Security
- **Admin-Only Governance:** Every management, discovery, download, lifecycle, resource, and settings route uses `require_admin`.
- **Token Security:** HF tokens are encrypted at rest in `ai_platform_settings` using an authenticated stream cipher (`enc:v1:...` keyed from `JWT_SECRET_KEY`), never logged, and returned only in masked form (`hf_***xyz`).
- **Untrusted Repository Protection:** `trust_remote_code=False` is enforced on all Hugging Face model/config/tokenizer loads.
- **Path & Repo Validation:** Strict regex validation on `repo_id` and `revision`; `Path.resolve().is_relative_to(...)` bounds all storage paths; OS system directories are blocked from local import.
- **Rate Limiting:** Tiered sliding-window limits protect `/api/ai/inference`, `/api/ai/models/download`, and `/api/ai/*`.

---

## 15. Internal Module Integration Example
Other VCamp backend modules (such as HR Analytics, Document Intelligence, or Companion Chat) can call any loaded registered model cleanly through `universal_ai_service` (or `ai_provider.run_managed_model_inference`):

```python
from app.services.ai_platform import universal_ai_service

# Automatic selection of a loaded model compatible with "sentiment-analysis",
# or pass model_id / repo_id explicitly:
result = universal_ai_service.run_inference(
    task="sentiment-analysis",
    text="The new sprint schedule feels much more balanced!",
    caller_module="hr_wellbeing_pipeline",
)
print(result["output"]["label"], result["output"]["score"], result["duration_ms"])
```

---

## 16. Testing & Migrations
Run Alembic migrations (for PostgreSQL or managed upgrades):
```powershell
cd backend
alembic upgrade head
# Rollback the AI platform tables if ever needed:
# alembic downgrade 0002_enterprise_rbac_telemetry
```

Run the automated end-to-end verification suite:
```powershell
python tests\test_ai_platform_e2e.py
python tests\test_backend_api.py
```

---

## 17. Troubleshooting & Limitations
- **Windows PyTorch `shm.dll` Error (WinError 126):** Ensure `msvc-runtime>=14.44.0` is installed (`pip install msvc-runtime`) or install the latest Microsoft Visual C++ 2015–2022 Redistributable (x64).
- **Gated Models (HTTP 403):** Accept the model license on huggingface.co and save an authorized HF token in **AI Model Console -> Settings**.
- **GPU Execution:** Hosts with Intel integrated graphics or without NVIDIA CUDA run on CPU (`device="cpu"`, `dtype="float32"`); GPU utilization/VRAM metrics accurately display as unavailable.
- **Models Requiring Custom Code:** Repositories relying on `auto_map` / `trust_remote_code` are blocked by default (`VCAMP_AI_ALLOW_TRUST_REMOTE_CODE=0`) for security.
