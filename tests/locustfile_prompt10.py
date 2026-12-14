"""
Locust load test script for PROMPT 10 (Section 5: Performance & Load Testing).
Exercises normal authenticated API endpoints across roles + health checks.
Credentials can be configured via env vars (defaults match synthetic isolated QA bootstrap).
"""
import os
import json
from locust import HttpUser, task, between, events

ADMIN_LOGIN = os.getenv("LOCUST_ADMIN_LOGIN", "p10.admin")
ADMIN_PASSWORD = os.getenv("LOCUST_ADMIN_PASSWORD", "StrongPass@1024")
EMP_LOGIN = os.getenv("LOCUST_EMP_LOGIN", "p10.emp")
EMP_PASSWORD = os.getenv("LOCUST_EMP_PASSWORD", "StrongPass@1024")
SUMMARY_OUT = os.getenv("LOCUST_SUMMARY_JSON", "")


class MixedApiUser(HttpUser):
    wait_time = between(0.05, 0.25)

    def on_start(self):
        self.admin_headers = {}
        self.emp_headers = {}
        r1 = self.client.post(
            "/api/auth/login",
            json={"login": ADMIN_LOGIN, "password": ADMIN_PASSWORD, "expected_role": "admin"},
            name="/api/auth/login [admin]",
        )
        if r1.status_code == 200:
            self.admin_headers = {"Authorization": f"Bearer {r1.json()['access_token']}"}
        r2 = self.client.post(
            "/api/auth/login",
            json={"login": EMP_LOGIN, "password": EMP_PASSWORD, "expected_role": "employee"},
            name="/api/auth/login [employee]",
        )
        if r2.status_code == 200:
            self.emp_headers = {"Authorization": f"Bearer {r2.json()['access_token']}"}

    @task(4)
    def health_check(self):
        with self.client.get("/api/system/health", catch_response=True, name="/api/system/health") as resp:
            if resp.status_code in (200, 429):
                resp.success() if resp.status_code == 200 else resp.failure("rate_limited_429")

    @task(3)
    def auth_me(self):
        if not self.emp_headers:
            return
        with self.client.get("/api/auth/me", headers=self.emp_headers, catch_response=True, name="/api/auth/me") as resp:
            if resp.status_code == 200:
                resp.success()
            elif resp.status_code == 429:
                resp.failure("rate_limited_429")

    @task(2)
    def list_employees(self):
        if not self.admin_headers:
            return
        with self.client.get(
            "/api/employees?page=1&limit=10",
            headers=self.admin_headers,
            catch_response=True,
            name="/api/employees",
        ) as resp:
            if resp.status_code == 200:
                resp.success()
            elif resp.status_code == 429:
                resp.failure("rate_limited_429")

    @task(1)
    def perf_snapshot(self):
        if not self.admin_headers:
            return
        with self.client.get(
            "/api/system/performance",
            headers=self.admin_headers,
            catch_response=True,
            name="/api/system/performance",
        ) as resp:
            if resp.status_code == 200:
                resp.success()
            elif resp.status_code == 429:
                resp.failure("rate_limited_429")


@events.quitting.add_listener
def _write_summary(environment, **kwargs):
    if not SUMMARY_OUT:
        return
    total = environment.stats.total
    err_429 = sum(
        err.occurrences
        for err in environment.stats.errors.values()
        if "rate_limited_429" in str(err.error)
    )
    total_reqs = total.num_requests
    other_fails = max(0, total.num_failures - err_429)
    ok_reqs = max(0, total_reqs - total.num_failures)
    payload = {
        "total_requests": total_reqs,
        "successful_requests": ok_reqs,
        "rate_limited_429": err_429,
        "other_failures": other_fails,
        "successful_pct": round((ok_reqs / total_reqs) * 100.0, 2) if total_reqs else 0.0,
        "rate_limited_pct": round((err_429 / total_reqs) * 100.0, 2) if total_reqs else 0.0,
        "failed_pct": round((other_fails / total_reqs) * 100.0, 2) if total_reqs else 0.0,
        "rps": round(total.total_rps, 2),
        "rpm": round(total.total_rps * 60.0, 2),
        "avg_ms": round(total.avg_response_time, 2),
        "min_ms": round(total.min_response_time or 0.0, 2),
        "max_ms": round(total.max_response_time or 0.0, 2),
        "p95_ms": round(total.get_response_time_percentile(0.95) or 0.0, 2),
        "p99_ms": round(total.get_response_time_percentile(0.99) or 0.0, 2),
    }
    with open(SUMMARY_OUT, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
