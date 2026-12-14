"""
VCamp Performance Benchmark Suite
Measures startup time, RAM, CPU, AI inference/evaluation time, DB query counts/latency,
3D character asset footprint, and frontend/desktop bundle sizes.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def _measure_disk_sizes() -> dict:
    dash_dist = REPO_ROOT / "dashboard" / "dist"
    desk_dist = REPO_ROOT / "desktop" / "dist"
    desk_chars = desk_dist / "characters"
    desk_assets = desk_dist / "assets"
    pub_chars = REPO_ROOT / "desktop" / "public" / "characters"
    backend_app = REPO_ROOT / "backend" / "app"
    data_dir = REPO_ROOT / "data"
    root_dup_chars = sum(
        _dir_size_bytes(REPO_ROOT / d) for d in ("Athletic_man", "Athletic_women", "sheru_bhai")
    )

    return {
        "dashboard_dist_kb": round(_dir_size_bytes(dash_dist) / 1024, 2),
        "desktop_dist_mb": round(_dir_size_bytes(desk_dist) / (1024 * 1024), 2),
        "desktop_dist_characters_mb": round(_dir_size_bytes(desk_chars) / (1024 * 1024), 2),
        "desktop_dist_assets_kb": round(_dir_size_bytes(desk_assets) / 1024, 2),
        "desktop_public_characters_mb": round(_dir_size_bytes(pub_chars) / (1024 * 1024), 2),
        "root_duplicate_characters_mb": round(root_dup_chars / (1024 * 1024), 2),
        "backend_app_kb": round(_dir_size_bytes(backend_app) / 1024, 2),
        "data_dir_kb": round(_dir_size_bytes(data_dir) / 1024, 2),
    }


def _run_backend_subprocess_probe() -> dict:
    probe_code = r'''
import ctypes, json, os, sys, tempfile, time
from pathlib import Path

class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]

def mem_mb():
    if os.name == "nt":
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), ctypes.c_ulong]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int
        m = PROCESS_MEMORY_COUNTERS()
        m.cb = ctypes.sizeof(m)
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(m), m.cb):
            return round(m.WorkingSetSize / 1048576.0, 2), round(m.PeakWorkingSetSize / 1048576.0, 2)
    return 0.0, 0.0

data_dir = tempfile.mkdtemp(prefix="vcamp_perf_")
os.environ["VCAMP_DATA_DIR"] = data_dir
os.environ["VCAMP_USE_LOCAL_DEV_DB"] = "0"
os.environ["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "1"
sys.path.insert(0, str(Path(os.getcwd()) / "backend"))

rss0, _ = mem_mb()
c0 = time.process_time()
t0 = time.perf_counter()
from app.main import app, init_db
import_ms = (time.perf_counter() - t0) * 1000.0
rss_after_import, peak_after_import = mem_mb()

t1 = time.perf_counter()
init_db()
init_db_cold_ms = (time.perf_counter() - t1) * 1000.0
rss_after_init, _ = mem_mb()

t2 = time.perf_counter()
init_db()
init_db_warm_ms = (time.perf_counter() - t2) * 1000.0

from app.database import SessionLocal, engine
from app.models.user import Employee, EmployeeRole
from app.auth.security import hash_password
from app.services.sentiment_service import sentiment_classifier
from app.services.evaluation_service import BENCHMARK_DATASET, evaluation_service
from sqlalchemy import event
import httpx

# Sentiment throughput (10x 46 samples = 460 classifications)
t3 = time.perf_counter()
for _ in range(10):
    for item in BENCHMARK_DATASET:
        sentiment_classifier.classify(item["text"])
sentiment_460_ms = (time.perf_counter() - t3) * 1000.0

# Evaluation benchmark (including metrics computation)
db = SessionLocal()
t4 = time.perf_counter()
ev = evaluation_service.run_benchmark(db, model_version="perf-bench")
eval_ms = (time.perf_counter() - t4) * 1000.0
eval_accuracy = float(ev.accuracy)
rss_after_eval, peak_after_eval = mem_mb()

# Seed 25 extra employees for realistic HR weekly matrix query count check
for i in range(25):
    db.add(Employee(
        email=f"perf_emp_{i}@vcamp.ai",
        username=f"perf_emp_{i}",
        full_name=f"Perf Employee {i}",
        hashed_password=hash_password("Pass@12345") if i == 0 else "$argon2id$v=19$m=65536,t=3,p=4$dummy$dummy",
        role=EmployeeRole.EMPLOYEE,
        employee_code=f"PERF-{i:03d}",
        team="Core Product" if i % 2 == 0 else "Platform Ops",
        project="VCamp",
        is_active=True,
    ))
db.commit()
db.close()

# Count SQL queries per endpoint via TestClient (ASGI)
q_count = 0
def count_q(conn, cursor, statement, parameters, context, executemany):
    global q_count
    q_count += 1
event.listen(engine, "before_cursor_execute", count_q)

from fastapi.testclient import TestClient
with TestClient(app) as client:
    r_login = client.post("/api/auth/login", json={"login": "hr", "password": "hr@12345", "expected_role": "hr"})
    hr_hdr = {"Authorization": f"Bearer {r_login.json()['access_token']}"}
    r_admin = client.post("/api/auth/login", json={"login": "admin", "password": "admin@12345", "expected_role": "admin"})
    adm_hdr = {"Authorization": f"Bearer {r_admin.json()['access_token']}"}

    q_count = 0
    t_cat = time.perf_counter()
    rc = client.get("/api/questions/categories", headers=hr_hdr)
    cat_ms = (time.perf_counter() - t_cat) * 1000.0
    cat_queries = q_count

    q_count = 0
    t_wk = time.perf_counter()
    rw = client.get("/api/attendance/hr/weekly", headers=hr_hdr)
    wk_ms = (time.perf_counter() - t_wk) * 1000.0
    wk_queries = q_count

    # Second warm call (if cached)
    q_count = 0
    t_wk2 = time.perf_counter()
    rw2 = client.get("/api/attendance/hr/weekly", headers=hr_hdr)
    wk_warm_ms = (time.perf_counter() - t_wk2) * 1000.0
    wk_warm_queries = q_count

    r_perf = client.get("/api/system/performance", headers=adm_hdr)

cpu_total_ms = (time.process_time() - c0) * 1000.0
rss_final, peak_final = mem_mb()

print(json.dumps({
    "import_ms": round(import_ms, 2),
    "init_db_cold_ms": round(init_db_cold_ms, 2),
    "init_db_warm_ms": round(init_db_warm_ms, 2),
    "sentiment_460_ms": round(sentiment_460_ms, 2),
    "eval_ms": round(eval_ms, 2),
    "eval_accuracy": eval_accuracy,
    "categories_ms": round(cat_ms, 2),
    "categories_queries": cat_queries,
    "hr_weekly_cold_ms": round(wk_ms, 2),
    "hr_weekly_cold_queries": wk_queries,
    "hr_weekly_warm_ms": round(wk_warm_ms, 2),
    "hr_weekly_warm_queries": wk_warm_queries,
    "rss_start_mb": rss0,
    "rss_after_import_mb": rss_after_import,
    "rss_after_init_mb": rss_after_init,
    "rss_after_eval_mb": rss_after_eval,
    "rss_final_mb": rss_final,
    "peak_rss_mb": peak_final,
    "cpu_total_ms": round(cpu_total_ms, 2),
    "sklearn_loaded": "sklearn" in sys.modules,
    "numpy_loaded": "numpy" in sys.modules,
    "openpyxl_loaded": "openpyxl" in sys.modules,
}))
'''
    proc = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Backend probe failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1])


def _measure_glb_load_times() -> dict:
    target_dir = REPO_ROOT / "desktop" / "dist" / "characters"
    if not target_dir.exists():
        target_dir = REPO_ROOT / "desktop" / "public" / "characters"
    node_script = r'''
import fs from 'node:fs';
import path from 'node:path';
import { performance } from 'node:perf_hooks';
import * as THREE from './desktop/node_modules/three/build/three.module.js';
import { GLTFLoader } from './desktop/node_modules/three/examples/jsm/loaders/GLTFLoader.js';

globalThis.self = globalThis;
globalThis.Blob = globalThis.Blob || class {};
globalThis.URL = globalThis.URL || { createObjectURL: () => '', revokeObjectURL: () => {} };

const charRoot = process.argv[1];
const loader = new GLTFLoader();
function parseGlb(fp) {
  const buf = fs.readFileSync(fp);
  const ab = buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
  return new Promise((resolve, reject) => loader.parse(ab, '', resolve, reject));
}

const results = {};
for (const folder of ['sheru_bhai', 'Athletic_man', 'Athletic_women']) {
  const dir = path.join(charRoot, folder);
  if (!fs.existsSync(dir)) continue;
  const files = fs.readdirSync(dir).filter((f) => f.endsWith('.glb'));
  let totalBytes = 0;
  const t0 = performance.now();
  let animCount = 0;
  for (const f of files) {
    if (folder === 'sheru_bhai' && f.startsWith('model-rigged')) continue;
    const fp = path.join(dir, f);
    totalBytes += fs.statSync(fp).size;
    const gltf = await parseGlb(fp);
    animCount += (gltf.animations || []).length;
  }
  const elapsedMs = performance.now() - t0;
  results[folder] = {
    glb_count: folder === 'sheru_bhai' ? files.filter((f) => !f.startsWith('model-rigged')).length : files.length,
    total_mb: Number((totalBytes / 1048576).toFixed(2)),
    animations_parsed: animCount,
    load_parse_ms: Number(elapsedMs.toFixed(1)),
  };
}
console.log(JSON.stringify(results));
'''
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", node_script, str(target_dir)],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        return {"error": proc.stderr.strip()}
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    return json.loads(lines[-1])


def main() -> int:
    report = {
        "disk_sizes": _measure_disk_sizes(),
        "backend": _run_backend_subprocess_probe(),
        "character_models": _measure_glb_load_times(),
    }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
