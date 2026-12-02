# Changelog — VDart Companion (VCamp)

## [3.0.0 / Desktop v1.0.0] - 2026-12-01
### Added
- Complete Overtime (OT) Engine (`OvertimePolicy`, `OvertimeRecord`, `OvertimeApproval`) with per-team policies, minimum OT duration, rounding increments, holiday/weekly-off rules, and HR review workflow (`Pending`, `Approved`, `Rejected`, `Cancelled`, `Needs Review`).
- HR Dashboard OT approval queue, weekly/monthly OT summaries, CSV/XLSX OT report exports, `Late Arrival`, `Potential OT`, `Approved OT` weekly columns, and `OT Status` filter.
- Minimal employee OT status view in Employee Account workspace (`Potential OT`, `Approved OT`, status, and rejection notes).
- Production PostgreSQL configuration with SQLAlchemy connection pooling, `alembic` schema migrations (`0001_initial_production_schema`), and `scripts/migrate_sqlite_to_postgres.py`.
- Render (`render.yaml`), Vercel (`dashboard/vercel.json`), Netlify (`dashboard/netlify.toml`), and GitHub Actions CI/CD & Windows installer workflows (`.github/workflows/`).
- Complete production runbook suite under `docs/production/` (12 documents).

### Fixed & Hardened
- Separated late login calculation from post-shift OT (`attendance_calculation_service.py`) and fixed overnight shift end-boundary handling.
- Blocked browser-preview device spoofing (`device_registration_service.py`), removed frontend provider API key bundling (`companionStore.ts`), enforced streaming 50 MB upload limits (`companion_service.py`), and added first-launch Windows autostart (`app_runtime.rs`) plus atomic SQLite dev backup.
