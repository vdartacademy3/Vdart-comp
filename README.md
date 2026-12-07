# VCamp (VDart Companion) — Windows Desktop Companion, AI Wellbeing & Automatic Attendance Platform

VCamp (VDart Companion) is an Electron + React + Three.js + FastAPI Windows desktop companion and workforce management system engineered for smooth performance on 8 GB RAM Windows 11 laptops without a dedicated GPU.

---

## Core Architecture

```
Vdart-comp/
├── desktop/                       # Electron + React + Three.js desktop companion client
│   ├── electron/                  # Main process, preload bridge, backend supervisor, Win32 helpers
│   ├── build/                     # App icons + custom NSIS pre-flight script (installer.nsh)
│   ├── public/characters/         # Rigged 3D GLB characters (sheru_bhai, Athletic_women, Athletic_man)
│   └── src/                       # 3D canvas, WebGL GLB loader, chat, voice, attendance sync
├── dashboard/                     # Standalone HR & Employee web console (React + Vite + Tailwind)
├── backend/                       # FastAPI REST API + SQLAlchemy + Alembic + PyInstaller bundle
│   ├── app/                       # Auth (Argon2id/JWT), attendance/OT engine, AI, sentiment, RBAC
│   ├── desktop_server.py          # Single-process loopback desktop API server (SQLite WAL)
│   └── vcamp_backend.spec         # Optimized PyInstaller specification
├── scripts/
│   ├── node-mem-safe.mjs          # Arch- and RAM-aware Node V8 heap & sequential build launcher
│   └── build_windows_installer.ps1# End-to-end backend + frontend + single NSIS installer builder
├── tests/                         # Backend, RBAC, OT, AI question, sentiment & unit tests
└── release/                       # Single production Windows installer + SHA-256 checksums
```

---

## Key Capabilities

- **3D Desktop Companion**: Always-on-top transparent companion with `sheru_bhai` (default), `Athletic_women`, `Athletic_man`, and procedural robot avatars, persisted across restarts with Three.js instance disposal and ANGLE D3D11 shader stability.
- **Automatic Windows Attendance & Overtime**: Session lifecycle tracking (login, sleep/hibernate, resume, lock/unlock, logout/shutdown), offline event queue, team schedule late detection, and HR overtime approval workflows.
- **Role-Gated HR & Employee Console**: Employee directory, weekly attendance dashboard & filters, AI reference question uploads, privacy-preserving multilingual sentiment analytics (English, Tamil, Tanglish), and reminder scheduling.
- **Bundled Desktop Backend**: Zero external server or browser dependency for desktop users—`VDart Companion.exe` automatically starts `vcamp-backend.exe` on loopback with SQLite WAL persistence.

---

## Environment Configuration

Copy `.env.example` to `.env` for local or server customization (never commit `.env`):

- `DATABASE_URL`: PostgreSQL URL for hosted server deployments (desktop mode automatically uses local SQLite WAL inside user app data).
- `VCAMP_JWT_SECRET` / `JWT_SECRET`: Cryptographically random signing secret (48+ chars).
- `GROQ_API_KEY` / `VCAMP_AI_PROVIDER`: Optional LLM provider credentials.
- `VCAMP_HR_MIN_GROUP_SIZE`: Minimum group size (`>= 3`) for anonymized org sentiment aggregates.
- `VCAMP_ENABLE_DEMO_ACCOUNTS`: Set `1` only for development/testing seeding (`0` in production).

---

## Development Setup & Build Instructions

### Prerequisites
- Windows 11/10 (x64)
- Node.js `v20+` / `v24+`
- Python `3.11+` (`pip install -r backend/requirements.txt pyinstaller`)

### Run Dashboard (`http://127.0.0.1:3000`)
```powershell
cd dashboard
npm install
npm run dev
npm run build
```

### Run Desktop Electron App (Dev)
```powershell
cd desktop
npm install
npm run dev
npm run electron:start
```

### Build Single Production Windows Installer
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build_windows_installer.ps1
```
Output:
- `release/VDart-Companion-Setup-x64.exe`
- `release/SHA256SUMS.txt`

### Render Backend Deployment
- Blueprint: [render.yaml](file:///d:/Aathil/Vdart-comp/render.yaml) (`rootDir: backend`, `pip install -r requirements.txt`, `uvicorn app.main:app --host 0.0.0.0 --port $PORT`, health check `/health/ready`).
- Health endpoints: `/health` (liveness), `/health/ready` (DB readiness), `/health/ai` (Custom Gemma AI status & reachability).
- Required Render Secrets / Env Vars: `CUSTOM_AI_BASE_URL`, `CUSTOM_AI_API_KEY`, `AI_PROVIDER=custom`, `DATABASE_URL` (PostgreSQL), `VCAMP_JWT_SECRET`, `FRONTEND_URL`, `VCAMP_CORS_ORIGINS`, optional `REDIS_URL`.

### Dashboard Hosting (Netlify / Vercel)
- Base directory: `dashboard` (`npm run build`, publish `dist`, SPA redirect rules in [netlify.toml](file:///d:/Aathil/Vdart-comp/dashboard/netlify.toml) & [vercel.json](file:///d:/Aathil/Vdart-comp/dashboard/vercel.json)).
- Frontend Env Var: `VITE_API_BASE_URL=https://YOUR-RENDER-BACKEND.onrender.com` (never configure `CUSTOM_AI_API_KEY` in frontend env vars).

---

## Automated Verification Suite

```powershell
# Backend API, RBAC, Attendance/OT & AI Question Engine tests
python tests\test_attendance_system.py
python tests\test_employee_dashboard_rbac.py
python tests\test_backend_api.py
python tests\test_ai_question_engine_full.py
python tests\test_hr_dashboard_question_engine.py

# Live server isolation & sentiment benchmark tests (requires backend on 127.0.0.1:8000)
python tests\test_data_isolation.py
python tests\test_sentiment_evaluation.py

# Frontend sentiment & language unit tests
node tests\test_services.js
```
