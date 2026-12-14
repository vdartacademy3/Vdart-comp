"""
Automated Locust load-test runner for PROMPT 10 Section 5:
  Phase 1 — Normal steady traffic (8 users, 6s)
  Phase 2 — Gradual ramp-up traffic (20 users @ 4/s, 8s)
  Phase 3 — Short high-concurrency burst (45 users @ 25/s, 6s with tightened global RPM=180)
Captures actual RPS, RPM, min/avg/max/p95/p99 latency, OK %, Failed %, and 429 %.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
LOCUSTFILE = ROOT / "tests" / "locustfile_prompt10.py"
PORT = 8025
BASE_URL = f"http://127.0.0.1:{PORT}"


def _wait_http_ok(url: str, timeout_s: float = 25.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            r = httpx.get(url, timeout=2.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for {url}")


def _run_phase(name: str, users: int, spawn_rate: int, duration: str, out_json: str) -> dict:
    env = os.environ.copy()
    env["LOCUST_ADMIN_LOGIN"] = "p10.admin"
    env["LOCUST_ADMIN_PASSWORD"] = "StrongPass@1024"
    env["LOCUST_EMP_LOGIN"] = "p10.emp"
    env["LOCUST_EMP_PASSWORD"] = "StrongPass@1024"
    env["LOCUST_SUMMARY_JSON"] = out_json

    cmd = [
        sys.executable,
        "-m",
        "locust",
        "-f",
        str(LOCUSTFILE),
        "--headless",
        "--host",
        BASE_URL,
        "-u",
        str(users),
        "-r",
        str(spawn_rate),
        "-t",
        duration,
        "--only-summary",
    ]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    data = json.loads(Path(out_json).read_text(encoding="utf-8"))
    data["phase"] = name
    data["users"] = users
    data["spawn_rate"] = spawn_rate
    data["duration"] = duration
    data["locust_exit_code"] = proc.returncode
    return data


def main() -> None:
    tmp_dir = tempfile.mkdtemp(prefix="vcamp_locust_p10_")
    env = os.environ.copy()
    env["VCAMP_DATA_DIR"] = tmp_dir
    env["VCAMP_USE_LOCAL_DEV_DB"] = "0"
    env["VCAMP_ENABLE_DEMO_ACCOUNTS"] = "0"

    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning"],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_http_ok(f"{BASE_URL}/api/system/health")

        # Seed Admin + Employee
        adm = httpx.post(
            f"{BASE_URL}/api/auth/register",
            json={
                "email": "p10locust.admin@example.com",
                "username": "p10.admin",
                "full_name": "Locust Admin",
                "password": "StrongPass@1024",
                "employee_code": "P10-LOC-ADM",
            },
            timeout=10.0,
        )
        assert adm.status_code == 200, adm.text
        adm_hdr = {"Authorization": f"Bearer {adm.json()['access_token']}"}

        emp = httpx.post(
            f"{BASE_URL}/api/employees",
            headers=adm_hdr,
            json={
                "email": "p10locust.emp@example.com",
                "username": "p10.emp",
                "full_name": "Locust Emp",
                "password": "StrongPass@1024",
                "role": "EMPLOYEE",
                "employee_code": "P10-LOC-EMP",
            },
            timeout=10.0,
        )
        assert emp.status_code == 200, emp.text

        p1 = _run_phase("Phase 1: Normal Traffic", 8, 4, "6s", str(Path(tmp_dir) / "p1.json"))
        p2 = _run_phase("Phase 2: Gradual Ramp-Up", 20, 4, "8s", str(Path(tmp_dir) / "p2.json"))

        # Tighten /api/system/health endpoint cap briefly for Phase 3 burst verification
        # (keeps admin /api/system/rate-limits & /api/system/performance endpoints unblocked)
        upd = httpx.put(
            f"{BASE_URL}/api/system/rate-limits",
            headers=adm_hdr,
            json={
                "tier": "endpoint:/api/system/health",
                "scope_type": "endpoint",
                "scope_key": "/api/system/health",
                "max_requests": 20,
                "window_seconds": 60,
                "rps_limit": 5,
                "is_enabled": True,
                "description": "locust_phase3_burst_limit",
            },
            timeout=5.0,
        )
        assert upd.status_code == 200, upd.text
        p3 = _run_phase("Phase 3: Traffic Burst + Rate Limit Verification", 25, 10, "8s", str(Path(tmp_dir) / "p3.json"))

        # Remove burst rule before grabbing server performance snapshot
        httpx.delete(
            f"{BASE_URL}/api/system/rate-limits/rules/endpoint/%2Fapi%2Fsystem%2Fhealth",
            headers=adm_hdr,
            timeout=5.0,
        )
        perf_resp = httpx.get(f"{BASE_URL}/api/system/performance", headers=adm_hdr, timeout=5.0)
        assert perf_resp.status_code == 200, perf_resp.text
        perf = perf_resp.json()
        report = {
            "phases": [p1, p2, p3],
            "server_snapshot": {
                "traffic": perf["traffic"],
                "latency_ms": perf["latency_ms"],
                "database": {"total_queries": perf["database"]["total_queries"], "avg_query_ms": perf["database"]["avg_query_ms"]},
            },
        }
        print(json.dumps(report, indent=2))
    finally:
        srv.terminate()
        srv.wait(timeout=5)
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
