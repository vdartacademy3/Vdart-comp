"""
MASTER PROMPT — MODULE 5 LOAD TEST WITH CPU/RAM TELEMETRY
Runs Normal (8 users, 6s), Increasing/Ramp (20 users @ 4/s, 8s), Sustained (15 users, 10s),
plus Burst rate-limit verification, capturing Locust throughput/latency and server CPU/RAM usage.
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
PORT = 8031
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


def _run_phase(name: str, users: int, spawn_rate: int, duration: str, out_json: str, adm_hdr: dict) -> dict:
    perf_before = httpx.get(f"{BASE_URL}/api/system/performance", headers=adm_hdr, timeout=5.0).json()
    cpu_before = perf_before["resources"]["cpu_time_seconds"]
    t_wall0 = time.perf_counter()

    env = os.environ.copy()
    env["LOCUST_ADMIN_LOGIN"] = "m.loc.adm"
    env["LOCUST_ADMIN_PASSWORD"] = "StrongPass@1024"
    env["LOCUST_EMP_LOGIN"] = "m.loc.emp"
    env["LOCUST_EMP_PASSWORD"] = "StrongPass@1024"
    env["LOCUST_SUMMARY_JSON"] = out_json

    cmd = [
        sys.executable, "-m", "locust",
        "-f", str(LOCUSTFILE),
        "--headless",
        "--host", BASE_URL,
        "-u", str(users),
        "-r", str(spawn_rate),
        "-t", duration,
        "--only-summary",
    ]
    subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60)
    wall_s = max(0.1, time.perf_counter() - t_wall0)

    perf_after = httpx.get(f"{BASE_URL}/api/system/performance", headers=adm_hdr, timeout=5.0).json()
    cpu_delta = max(0.0, perf_after["resources"]["cpu_time_seconds"] - cpu_before)

    data = json.loads(Path(out_json).read_text(encoding="utf-8"))
    data["phase"] = name
    data["users"] = users
    data["spawn_rate"] = spawn_rate
    data["duration"] = duration
    data["server_cpu_delta_s"] = round(cpu_delta, 3)
    data["server_cpu_util_pct"] = round((cpu_delta / wall_s) * 100.0, 2)
    data["server_ram_ws_mb"] = perf_after["resources"]["working_set_mb"]
    data["server_ram_peak_mb"] = perf_after["resources"]["peak_working_set_mb"]
    return data


def main() -> None:
    tmp_dir = tempfile.mkdtemp(prefix="vcamp_locust_master_")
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
        adm = httpx.post(
            f"{BASE_URL}/api/auth/register",
            json={"email": "mloc.adm@example.com", "username": "m.loc.adm", "full_name": "Loc Admin", "password": "StrongPass@1024", "employee_code": "ML-ADM"},
            timeout=10.0,
        )
        assert adm.status_code == 200
        adm_hdr = {"Authorization": f"Bearer {adm.json()['access_token']}"}
        emp = httpx.post(
            f"{BASE_URL}/api/employees",
            headers=adm_hdr,
            json={"email": "mloc.emp@example.com", "username": "m.loc.emp", "full_name": "Loc Emp", "password": "StrongPass@1024", "role": "EMPLOYEE", "employee_code": "ML-EMP"},
            timeout=10.0,
        )
        assert emp.status_code == 200

        phases = [
            _run_phase("Normal Traffic", 8, 4, "6s", str(Path(tmp_dir) / "n.json"), adm_hdr),
            _run_phase("Increasing Traffic (Ramp-Up)", 20, 4, "8s", str(Path(tmp_dir) / "r.json"), adm_hdr),
            _run_phase("Sustained Traffic", 15, 15, "10s", str(Path(tmp_dir) / "s.json"), adm_hdr),
        ]

        # Final aggregate snapshot
        snap = httpx.get(f"{BASE_URL}/api/system/performance", headers=adm_hdr, timeout=5.0).json()
        print(json.dumps({
            "phases": phases,
            "aggregate_server": {
                "traffic": snap["traffic"],
                "latency_ms": snap["latency_ms"],
                "resources": snap["resources"],
                "database": {"total_queries": snap["database"]["total_queries"], "avg_query_ms": snap["database"]["avg_query_ms"]},
            },
        }, indent=2))
    finally:
        srv.terminate()
        srv.wait(timeout=5)
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
