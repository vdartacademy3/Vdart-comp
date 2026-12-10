"""
API Request Handling, RPM Monitoring, Sliding-Window Rate Limiting,
Performance Telemetry & TTL Response Caching Service.
Designed for 600+ concurrent employees across multi-worker deployments.
"""
import math
import os
import socket
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any, Deque, Dict, List, Optional, Tuple


@dataclass
class RateLimitRule:
    tier: str
    max_requests: int
    window_seconds: int
    description: str


DEFAULT_RATE_LIMITS: Dict[str, RateLimitRule] = {
    "auth": RateLimitRule(
        tier="auth",
        max_requests=int(os.getenv("VCAMP_RL_AUTH_RPM", "1200")),
        window_seconds=60,
        description="Authentication endpoints (supports corporate NAT bursts for 600 employees)",
    ),
    "auth_account": RateLimitRule(
        tier="auth_account",
        max_requests=int(os.getenv("VCAMP_RL_AUTH_ACCOUNT_RPM", "15")),
        window_seconds=60,
        description="Per-account failed login brute-force protection",
    ),
    "attendance_sync": RateLimitRule(
        tier="attendance_sync",
        max_requests=int(os.getenv("VCAMP_RL_ATTENDANCE_RPM", "240")),
        window_seconds=60,
        description="Workstation heartbeat & attendance event sync",
    ),
    "companion": RateLimitRule(
        tier="companion",
        max_requests=int(os.getenv("VCAMP_RL_COMPANION_RPM", "120")),
        window_seconds=60,
        description="Employee companion profile, chat & character updates",
    ),
    "hr_admin": RateLimitRule(
        tier="hr_admin",
        max_requests=int(os.getenv("VCAMP_RL_HR_ADMIN_RPM", "300")),
        window_seconds=60,
        description="HR & Admin console directory, analytics & telemetry",
    ),
    "default": RateLimitRule(
        tier="default",
        max_requests=int(os.getenv("VCAMP_RL_DEFAULT_RPM", "300")),
        window_seconds=60,
        description="General API tier",
    ),
}


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_vals[int(k)], 2)
    return round(sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f), 2)


class TTLCache:
    """Thread-safe short-TTL in-memory cache with prefix invalidation."""

    def __init__(self, max_entries: int = 512):
        self._lock = threading.Lock()
        self._store: Dict[str, Tuple[float, Any]] = {}
        self._max_entries = max_entries
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Optional[Any]:
        now = time.monotonic()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.misses += 1
                return None
            expires_at, val = entry
            if now >= expires_at:
                self._store.pop(key, None)
                self.misses += 1
                return None
            self.hits += 1
            return val

    def set(self, key: str, value: Any, ttl_seconds: float = 15.0) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._store) >= self._max_entries:
                expired = [k for k, (exp, _) in self._store.items() if now >= exp]
                for k in expired:
                    self._store.pop(k, None)
                if len(self._store) >= self._max_entries:
                    # Evict oldest inserted key
                    oldest_key = next(iter(self._store))
                    self._store.pop(oldest_key, None)
            self._store[key] = (now + ttl_seconds, value)

    def invalidate(self, prefix: str = "") -> int:
        with self._lock:
            if not prefix:
                count = len(self._store)
                self._store.clear()
                return count
            keys = [k for k in self._store if k.startswith(prefix)]
            for k in keys:
                self._store.pop(k, None)
            return len(keys)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            total = self.hits + self.misses
            return {
                "entries": len(self._store),
                "hits": self.hits,
                "misses": self.misses,
                "hit_rate_pct": round((self.hits / total) * 100.0, 2) if total else 0.0,
            }


class APIMetricsAndRateLimitService:
    """
    Centralized RPM counter, latency tracker, DB query profiler,
    and tiered sliding-window rate limiter.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._started_at = time.time()
        self._rules: Dict[str, RateLimitRule] = {
            k: RateLimitRule(v.tier, v.max_requests, v.window_seconds, v.description)
            for k, v in DEFAULT_RATE_LIMITS.items()
        }
        self._rl_buckets: Dict[str, Deque[float]] = {}
        self._req_timestamps: Deque[Tuple[float, int, float]] = deque(maxlen=50000)
        self._latencies_ms: Deque[float] = deque(maxlen=5000)
        self._endpoint_stats: Dict[str, Dict[str, Any]] = defaultdict(
            lambda: {
                "count": 0,
                "errors_4xx": 0,
                "errors_5xx": 0,
                "rate_limited": 0,
                "latencies": deque(maxlen=500),
            }
        )
        self._slow_requests: Deque[Dict[str, Any]] = deque(maxlen=50)
        self._active_requests = 0
        self._total_requests = 0
        self._total_4xx = 0
        self._total_5xx = 0
        self._total_429 = 0

        # Database query profiler
        self._db_query_count = 0
        self._db_slow_queries: Deque[Dict[str, Any]] = deque(maxlen=30)
        self._db_latencies_ms: Deque[float] = deque(maxlen=2000)

        # Optional Redis client if REDIS_URL is configured and redis is installed
        self._redis_url = os.getenv("REDIS_URL", "").strip()
        self._redis_client = None
        if self._redis_url:
            try:
                import redis  # type: ignore

                self._redis_client = redis.Redis.from_url(
                    self._redis_url,
                    decode_responses=True,
                    socket_connect_timeout=1.0,
                    socket_timeout=1.0,
                )
            except Exception:
                self._redis_client = None

        self.cache = TTLCache(max_entries=512)

    @staticmethod
    def classify_tier(path: str) -> str:
        if path.startswith("/api/auth"):
            return "auth"
        if path.startswith("/api/attendance/sync") or path.startswith("/api/attendance/device"):
            return "attendance_sync"
        if path.startswith("/api/hr") or path.startswith("/api/employees") or path.startswith("/api/system") or path.startswith("/api/attendance/hr") or path.startswith("/api/logs") or path.startswith("/api/sessions"):
            return "hr_admin"
        if path.startswith("/api/companion") or path.startswith("/api/conversations") or path.startswith("/api/sentiment"):
            return "companion"
        return "default"

    def check_rate_limit(self, tier: str, subject_key: str) -> Tuple[bool, int, int, int]:
        """
        Sliding-window rate limiter.
        Returns (allowed, limit, remaining, reset_epoch_seconds).
        """
        rule = self._rules.get(tier) or self._rules["default"]
        limit = max(1, rule.max_requests)
        window = max(1, rule.window_seconds)
        now_wall = time.time()
        reset_epoch = int(now_wall + window)

        if self._redis_client is not None:
            try:
                rkey = f"vcamp:rl:{tier}:{subject_key}"
                pipe = self._redis_client.pipeline()
                pipe.zremrangebyscore(rkey, 0, now_wall - window)
                pipe.zadd(rkey, {f"{now_wall}:{threading.get_ident()}": now_wall})
                pipe.zcard(rkey)
                pipe.expire(rkey, window + 5)
                _, _, current_count, _ = pipe.execute()
                allowed = int(current_count) <= limit
                remaining = max(0, limit - int(current_count))
                return allowed, limit, remaining, reset_epoch
            except Exception:
                pass

        now_mono = time.monotonic()
        bucket_id = f"{tier}:{subject_key}"
        with self._lock:
            dq = self._rl_buckets.get(bucket_id)
            if dq is None:
                dq = deque()
                self._rl_buckets[bucket_id] = dq
            cutoff = now_mono - window
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                oldest = dq[0]
                retry_after = max(1, int(math.ceil(window - (now_mono - oldest))))
                return False, limit, 0, int(now_wall + retry_after)
            dq.append(now_mono)
            remaining = max(0, limit - len(dq))
            # Periodic bucket hygiene to avoid unbounded memory growth
            if len(self._rl_buckets) > 10000:
                stale = [k for k, q in self._rl_buckets.items() if not q or q[-1] <= cutoff]
                for k in stale[:2000]:
                    self._rl_buckets.pop(k, None)
            return True, limit, remaining, reset_epoch

    def get_rules(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                {
                    "tier": r.tier,
                    "max_requests": r.max_requests,
                    "window_seconds": r.window_seconds,
                    "description": r.description,
                }
                for r in self._rules.values()
            ]

    def update_rule(self, tier: str, max_requests: int, window_seconds: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            if tier not in self._rules:
                raise KeyError(f"Unknown rate-limit tier: {tier}")
            rule = self._rules[tier]
            rule.max_requests = max(1, min(50000, int(max_requests)))
            if window_seconds is not None:
                rule.window_seconds = max(1, min(3600, int(window_seconds)))
            return {
                "tier": rule.tier,
                "max_requests": rule.max_requests,
                "window_seconds": rule.window_seconds,
                "description": rule.description,
            }

    def begin_request(self) -> None:
        with self._lock:
            self._active_requests += 1

    def end_request(
        self,
        *,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
        request_id: str = "",
    ) -> None:
        now = time.time()
        norm_path = self._normalize_path(path)
        ep_key = f"{method} {norm_path}"

        with self._lock:
            self._active_requests = max(0, self._active_requests - 1)
            self._total_requests += 1
            if status_code == 429:
                self._total_429 += 1
            if 400 <= status_code < 500:
                self._total_4xx += 1
            elif status_code >= 500:
                self._total_5xx += 1

            self._req_timestamps.append((now, status_code, duration_ms))
            self._latencies_ms.append(duration_ms)

            ep = self._endpoint_stats[ep_key]
            ep["count"] += 1
            if status_code == 429:
                ep["rate_limited"] += 1
            if 400 <= status_code < 500:
                ep["errors_4xx"] += 1
            elif status_code >= 500:
                ep["errors_5xx"] += 1
            ep["latencies"].append(duration_ms)

            if duration_ms >= 250.0:
                self._slow_requests.append(
                    {
                        "request_id": request_id,
                        "endpoint": ep_key,
                        "status_code": status_code,
                        "duration_ms": round(duration_ms, 2),
                        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                    }
                )

    def record_db_query(self, duration_ms: float, statement: str) -> None:
        with self._lock:
            self._db_query_count += 1
            self._db_latencies_ms.append(duration_ms)
            if duration_ms >= 100.0:
                self._db_slow_queries.append(
                    {
                        "duration_ms": round(duration_ms, 2),
                        "statement": " ".join(statement.split())[:220],
                        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time())),
                    }
                )

    @staticmethod
    def _normalize_path(path: str) -> str:
        parts = path.split("/")
        out = []
        for p in parts:
            if p.isdigit():
                out.append("{id}")
            else:
                out.append(p)
        return "/".join(out)

    def get_performance_snapshot(self, db_pool_stats: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            recent = list(self._req_timestamps)
            latencies = sorted(self._latencies_ms)
            db_latencies = sorted(self._db_latencies_ms)
            active = self._active_requests
            total = self._total_requests
            t4xx = self._total_4xx
            t5xx = self._total_5xx
            t429 = self._total_429
            uptime = max(1.0, now - self._started_at)

            c_10s = sum(1 for ts, _, _ in recent if now - ts <= 10.0)
            c_1m = sum(1 for ts, _, _ in recent if now - ts <= 60.0)
            c_5m = sum(1 for ts, _, _ in recent if now - ts <= 300.0)
            c_15m = sum(1 for ts, _, _ in recent if now - ts <= 900.0)

            # Build per-minute RPM series for last 15 minutes
            minute_buckets: Dict[int, Dict[str, Any]] = {}
            current_min = int(now // 60)
            for offset in range(14, -1, -1):
                m_idx = current_min - offset
                minute_buckets[m_idx] = {
                    "minute": time.strftime("%H:%M", time.gmtime(m_idx * 60)),
                    "rpm": 0,
                    "errors": 0,
                    "avg_ms": 0.0,
                    "_sum_ms": 0.0,
                }
            for ts, code, dur in recent:
                m_idx = int(ts // 60)
                if m_idx in minute_buckets:
                    b = minute_buckets[m_idx]
                    b["rpm"] += 1
                    b["_sum_ms"] += dur
                    if code >= 400:
                        b["errors"] += 1
            rpm_series = []
            for b in minute_buckets.values():
                cnt = b["rpm"]
                rpm_series.append(
                    {
                        "minute": b["minute"],
                        "rpm": cnt,
                        "errors": b["errors"],
                        "avg_ms": round(b["_sum_ms"] / cnt, 2) if cnt else 0.0,
                    }
                )

            endpoints = []
            for ep_name, data in self._endpoint_stats.items():
                ep_lats = sorted(data["latencies"])
                endpoints.append(
                    {
                        "endpoint": ep_name,
                        "count": data["count"],
                        "errors_4xx": data["errors_4xx"],
                        "errors_5xx": data["errors_5xx"],
                        "rate_limited": data["rate_limited"],
                        "avg_ms": round(sum(ep_lats) / len(ep_lats), 2) if ep_lats else 0.0,
                        "p95_ms": _percentile(ep_lats, 95),
                        "max_ms": round(ep_lats[-1], 2) if ep_lats else 0.0,
                    }
                )
            endpoints.sort(key=lambda x: x["count"], reverse=True)

            slow_reqs = list(reversed(self._slow_requests))
            slow_db = list(reversed(self._db_slow_queries))
            db_q_count = self._db_query_count

        return {
            "worker": {
                "pid": os.getpid(),
                "hostname": socket.gethostname(),
                "uptime_seconds": round(uptime, 1),
                "redis_rate_limiter": self._redis_client is not None,
            },
            "traffic": {
                "active_requests": active,
                "total_requests": total,
                "rpm_1m": c_1m,
                "rpm_5m_avg": round(c_5m / 5.0, 2),
                "rpm_15m_avg": round(c_15m / 15.0, 2),
                "rps_10s": round(c_10s / 10.0, 2),
                "errors_4xx": t4xx,
                "errors_5xx": t5xx,
                "rate_limited_429": t429,
                "error_rate_pct": round(((t4xx + t5xx) / total) * 100.0, 2) if total else 0.0,
            },
            "latency_ms": {
                "avg": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
                "p50": _percentile(latencies, 50),
                "p95": _percentile(latencies, 95),
                "p99": _percentile(latencies, 99),
                "max": round(latencies[-1], 2) if latencies else 0.0,
            },
            "database": {
                "total_queries": db_q_count,
                "avg_query_ms": round(sum(db_latencies) / len(db_latencies), 2) if db_latencies else 0.0,
                "p95_query_ms": _percentile(db_latencies, 95),
                "slow_queries": slow_db,
                "pool": db_pool_stats or {},
            },
            "cache": self.cache.stats(),
            "rpm_series": rpm_series,
            "top_endpoints": endpoints[:25],
            "slow_requests": slow_reqs[:20],
            "rate_limits": self.get_rules(),
        }


api_metrics_service = APIMetricsAndRateLimitService()
