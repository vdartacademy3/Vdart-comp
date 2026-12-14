"""
API Request Handling, RPM/RPS Monitoring, Multi-Dimensional Sliding-Window Rate Limiting,
Shared Cross-Instance Counter Store, Performance Telemetry & TTL Response Caching Service.
"""
import ctypes
import math
import os
import socket
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Deque, Dict, List, Optional, Tuple


def _read_process_memory_mb() -> Tuple[float, float]:
    """Return (working_set_mb, peak_working_set_mb) with zero external dependencies."""
    if os.name == "nt":
        try:
            class _PMC(ctypes.Structure):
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

            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            psapi = ctypes.windll.psapi
            psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PMC), ctypes.c_ulong]
            psapi.GetProcessMemoryInfo.restype = ctypes.c_int
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(pmc)
            if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
                return round(pmc.WorkingSetSize / 1048576.0, 2), round(pmc.PeakWorkingSetSize / 1048576.0, 2)
        except Exception:
            return 0.0, 0.0
    try:
        with open("/proc/self/status", "r", encoding="utf-8") as fh:
            rss_kb = 0.0
            peak_kb = 0.0
            for line in fh:
                if line.startswith("VmRSS:"):
                    rss_kb = float(line.split()[1])
                elif line.startswith("VmHWM:"):
                    peak_kb = float(line.split()[1])
            return round(rss_kb / 1024.0, 2), round(peak_kb / 1024.0, 2)
    except Exception:
        return 0.0, 0.0


@dataclass
class RateLimitRule:
    tier: str
    max_requests: int
    window_seconds: int
    description: str
    scope_type: str = "tier"
    scope_key: str = ""
    rps_limit: Optional[int] = None
    is_enabled: bool = True

    def __post_init__(self):
        if not self.scope_key:
            self.scope_key = self.tier


DEFAULT_RATE_LIMITS: Dict[str, RateLimitRule] = {
    "auth": RateLimitRule(
        tier="auth",
        scope_type="tier",
        scope_key="auth",
        max_requests=int(os.getenv("VCAMP_RL_AUTH_RPM", "1200")),
        window_seconds=60,
        rps_limit=int(os.getenv("VCAMP_RL_AUTH_RPS", "0")) or None,
        description="Authentication endpoints (supports corporate NAT bursts)",
    ),
    "auth_account": RateLimitRule(
        tier="auth_account",
        scope_type="tier",
        scope_key="auth_account",
        max_requests=int(os.getenv("VCAMP_RL_AUTH_ACCOUNT_RPM", "15")),
        window_seconds=60,
        description="Per-account failed login brute-force protection",
    ),
    "attendance_sync": RateLimitRule(
        tier="attendance_sync",
        scope_type="tier",
        scope_key="attendance_sync",
        max_requests=int(os.getenv("VCAMP_RL_ATTENDANCE_RPM", "240")),
        window_seconds=60,
        description="Workstation heartbeat & attendance event sync",
    ),
    "companion": RateLimitRule(
        tier="companion",
        scope_type="tier",
        scope_key="companion",
        max_requests=int(os.getenv("VCAMP_RL_COMPANION_RPM", "120")),
        window_seconds=60,
        description="Employee companion profile, chat & character updates",
    ),
    "hr_admin": RateLimitRule(
        tier="hr_admin",
        scope_type="tier",
        scope_key="hr_admin",
        max_requests=int(os.getenv("VCAMP_RL_HR_ADMIN_RPM", "300")),
        window_seconds=60,
        description="HR & Admin console directory, analytics & telemetry",
    ),
    "default": RateLimitRule(
        tier="default",
        scope_type="tier",
        scope_key="default",
        max_requests=int(os.getenv("VCAMP_RL_DEFAULT_RPM", "300")),
        window_seconds=60,
        description="General API tier",
    ),
}

DEFAULT_SCOPED_LIMITS: Dict[Tuple[str, str], RateLimitRule] = {
    ("global", "application"): RateLimitRule(
        tier="global:application",
        scope_type="global",
        scope_key="application",
        max_requests=int(os.getenv("VCAMP_RL_GLOBAL_RPM", "10000")),
        window_seconds=60,
        rps_limit=int(os.getenv("VCAMP_RL_GLOBAL_RPS", "1000")) or None,
        description="Global application API requests per minute & per-second burst limit",
    ),
    ("ip", "default"): RateLimitRule(
        tier="ip:default",
        scope_type="ip",
        scope_key="default",
        max_requests=int(os.getenv("VCAMP_RL_IP_RPM", "3000")),
        window_seconds=60,
        rps_limit=int(os.getenv("VCAMP_RL_IP_RPS", "500")) or None,
        description="Per client IP address limit",
    ),
    ("user", "authenticated"): RateLimitRule(
        tier="user:authenticated",
        scope_type="user",
        scope_key="authenticated",
        max_requests=int(os.getenv("VCAMP_RL_USER_RPM", "600")),
        window_seconds=60,
        rps_limit=int(os.getenv("VCAMP_RL_USER_RPS", "120")) or None,
        description="Default per authenticated employee/user limit",
    ),
    ("role", "EMPLOYEE"): RateLimitRule(
        tier="role:EMPLOYEE",
        scope_type="role",
        scope_key="EMPLOYEE",
        max_requests=int(os.getenv("VCAMP_RL_ROLE_EMPLOYEE_RPM", "600")),
        window_seconds=60,
        description="Role limit for EMPLOYEE accounts",
    ),
    ("role", "HR"): RateLimitRule(
        tier="role:HR",
        scope_type="role",
        scope_key="HR",
        max_requests=int(os.getenv("VCAMP_RL_ROLE_HR_RPM", "1200")),
        window_seconds=60,
        description="Role limit for HR accounts",
    ),
    ("role", "ADMIN"): RateLimitRule(
        tier="role:ADMIN",
        scope_type="role",
        scope_key="ADMIN",
        max_requests=int(os.getenv("VCAMP_RL_ROLE_ADMIN_RPM", "2400")),
        window_seconds=60,
        description="Role limit for ADMIN accounts",
    ),
    ("role", "SUPER_ADMIN"): RateLimitRule(
        tier="role:SUPER_ADMIN",
        scope_type="role",
        scope_key="SUPER_ADMIN",
        max_requests=int(os.getenv("VCAMP_RL_ROLE_SUPER_ADMIN_RPM", "5000")),
        window_seconds=60,
        description="Role limit for SUPER_ADMIN accounts",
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
    Centralized RPM/RPS counter, latency tracker, DB query profiler,
    multi-dimensional sliding-window rate limiter, shared DB/Redis coordinator,
    and configurable timeout/payload governor.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._started_at = time.time()
        self._rules: Dict[str, RateLimitRule] = {
            k: RateLimitRule(
                tier=v.tier,
                max_requests=v.max_requests,
                window_seconds=v.window_seconds,
                description=v.description,
                scope_type=v.scope_type,
                scope_key=v.scope_key,
                rps_limit=v.rps_limit,
                is_enabled=v.is_enabled,
            )
            for k, v in DEFAULT_RATE_LIMITS.items()
        }
        self._scoped_rules: Dict[Tuple[str, str], RateLimitRule] = {
            k: RateLimitRule(
                tier=v.tier,
                max_requests=v.max_requests,
                window_seconds=v.window_seconds,
                description=v.description,
                scope_type=v.scope_type,
                scope_key=v.scope_key,
                rps_limit=v.rps_limit,
                is_enabled=v.is_enabled,
            )
            for k, v in DEFAULT_SCOPED_LIMITS.items()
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
        self._recent_rl_events: Deque[Dict[str, Any]] = deque(maxlen=100)
        self._pending_db_logs: Deque[Dict[str, Any]] = deque(maxlen=2000)
        self._pending_db_rl_events: Deque[Dict[str, Any]] = deque(maxlen=500)
        self._flush_lock = threading.Lock()
        self._async_flush_running = False
        self._active_requests = 0
        self._total_requests = 0
        self._total_4xx = 0
        self._total_5xx = 0
        self._total_429 = 0

        # Request handling parameters (dynamically configurable at runtime)
        self.request_timeout_seconds: float = float(os.getenv("VCAMP_REQUEST_TIMEOUT_SECONDS", "30.0"))
        self.max_request_body_bytes: int = int(os.getenv("VCAMP_MAX_REQUEST_BODY_BYTES", str(2 * 1024 * 1024)))
        self._last_rule_sync_ts: float = 0.0

        # Database query profiler
        self._db_query_count = 0
        self._db_slow_queries: Deque[Dict[str, Any]] = deque(maxlen=30)
        self._db_latencies_ms: Deque[float] = deque(maxlen=2000)

        # Shared rate-limit backend: redis | shared_db | memory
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

        multi_workers = int(os.getenv("WEB_CONCURRENCY", os.getenv("UVICORN_WORKERS", "1"))) > 1
        self._shared_db_mode: bool = os.getenv("VCAMP_SHARED_RATE_LIMIT_DB", "1" if multi_workers else "0") == "1"

        # Startup & performance counters
        self._startup_timings: Dict[str, float] = {}
        self.cache = TTLCache(max_entries=512)

    def get_storage_mode(self) -> str:
        if self._redis_client is not None:
            return "redis"
        if self._shared_db_mode:
            return "shared_db"
        return "memory"

    def set_shared_db_mode(self, enabled: bool) -> None:
        with self._lock:
            self._shared_db_mode = bool(enabled)

    def record_startup_timing(self, **timings_ms: float) -> None:
        with self._lock:
            for k, v in timings_ms.items():
                self._startup_timings[k] = round(float(v), 2)

    @staticmethod
    def classify_tier(path: str) -> str:
        if path.startswith("/api/auth"):
            return "auth"
        if path.startswith("/api/attendance/sync") or path.startswith("/api/attendance/device"):
            return "attendance_sync"
        if path.startswith("/api/hr") or path.startswith("/api/employees") or path.startswith("/api/system") or path.startswith("/api/attendance/hr"):
            return "hr_admin"
        if path.startswith("/api/companion") or path.startswith("/api/conversations") or path.startswith("/api/sentiment"):
            return "companion"
        return "default"

    @staticmethod
    def _serialize_rule(r: RateLimitRule) -> Dict[str, Any]:
        return {
            "tier": r.tier,
            "scope_type": r.scope_type,
            "scope_key": r.scope_key or r.tier,
            "max_requests": r.max_requests,
            "window_seconds": r.window_seconds,
            "rps_limit": r.rps_limit,
            "is_enabled": r.is_enabled,
            "description": r.description,
        }

    def sync_rules_from_db(self, db_session_factory, *, force: bool = False) -> None:
        """Reload persisted DB rule overrides cleanly across multiple backend instances."""
        now_mono = time.monotonic()
        if not force and (now_mono - self._last_rule_sync_ts) < 2.0:
            return
        self._last_rule_sync_ts = now_mono
        try:
            from ..models.api_management import APIRateLimitRuleModel

            db = db_session_factory()
            try:
                rows = db.query(APIRateLimitRuleModel).all()
            finally:
                db.close()
        except Exception:
            return

        if not rows:
            return
        with self._lock:
            for row in rows:
                tier_label = row.scope_key if row.scope_type == "tier" else f"{row.scope_type}:{row.scope_key}"
                rule_obj = RateLimitRule(
                    tier=tier_label,
                    scope_type=row.scope_type,
                    scope_key=row.scope_key,
                    max_requests=max(1, int(row.max_requests)),
                    window_seconds=max(1, int(row.window_seconds)),
                    rps_limit=int(row.rps_limit) if row.rps_limit else None,
                    description=row.description or "",
                    is_enabled=bool(row.is_enabled),
                )
                if row.scope_type == "tier":
                    self._rules[row.scope_key] = rule_obj
                else:
                    self._scoped_rules[(row.scope_type, row.scope_key)] = rule_obj

    def _check_window_redis(self, bucket_id: str, limit: int, window: int) -> Optional[Tuple[bool, int, int, int]]:
        if self._redis_client is None:
            return None
        now_wall = time.time()
        try:
            rkey = f"vcamp:rl:{bucket_id}"
            pipe = self._redis_client.pipeline()
            pipe.zremrangebyscore(rkey, 0, now_wall - window)
            pipe.zadd(rkey, {f"{now_wall}:{threading.get_ident()}:{time.monotonic_ns()}": now_wall})
            pipe.zcard(rkey)
            pipe.expire(rkey, window + 5)
            _, _, current_count, _ = pipe.execute()
            cnt = int(current_count)
            allowed = cnt <= limit
            remaining = max(0, limit - cnt)
            reset_epoch = int(now_wall + (1 if not allowed else window))
            return allowed, limit, remaining, reset_epoch
        except Exception:
            return None

    def _check_window_shared_db(
        self,
        bucket_id: str,
        limit: int,
        window: int,
    ) -> Optional[Tuple[bool, int, int, int]]:
        """
        Shared sliding-window counter backed by SQLite/PostgreSQL so independent backend
        instances synchronize exact RPM & RPS quotas cleanly without Redis.
        """
        try:
            from ..database import SessionLocal
            from ..models.api_management import APIRateLimitBucket
        except Exception:
            return None

        now_wall = time.time()
        cur_win = int(now_wall // window)
        elapsed_in_win = now_wall - (cur_win * window)
        weight_prev = max(0.0, (window - elapsed_in_win) / float(window))

        for attempt in range(4):
            db = SessionLocal()
            try:
                row = (
                    db.query(APIRateLimitBucket)
                    .filter(APIRateLimitBucket.bucket_key == bucket_id)
                    .first()
                )
                if row is None:
                    row = APIRateLimitBucket(
                        bucket_key=bucket_id,
                        window_seconds=window,
                        window_start=cur_win,
                        current_count=1,
                        prev_count=0,
                        updated_at=now_wall,
                    )
                    db.add(row)
                    db.commit()
                    return True, limit, max(0, limit - 1), int((cur_win + 1) * window)

                if row.window_start == cur_win and row.window_seconds == window:
                    effective = (row.prev_count * weight_prev) + row.current_count
                    if effective >= limit:
                        retry_after = max(1, int(math.ceil(window - elapsed_in_win))) if window > 1 else 1
                        return False, limit, 0, int(now_wall + retry_after)
                    row.current_count += 1
                    new_eff = (row.prev_count * weight_prev) + row.current_count
                else:
                    if row.window_start == cur_win - 1 and row.window_seconds == window:
                        row.prev_count = row.current_count
                    else:
                        row.prev_count = 0
                    row.window_start = cur_win
                    row.window_seconds = window
                    row.current_count = 1
                    new_eff = row.prev_count * weight_prev + 1.0
                    if new_eff > limit:
                        row.current_count = 0
                        db.commit()
                        retry_after = max(1, int(math.ceil(window - elapsed_in_win))) if window > 1 else 1
                        return False, limit, 0, int(now_wall + retry_after)

                row.updated_at = now_wall
                db.commit()
                remaining = max(0, int(math.floor(limit - new_eff)))
                return True, limit, remaining, int((cur_win + 1) * window)
            except Exception:
                db.rollback()
                if attempt < 3:
                    time.sleep(0.005 * (attempt + 1))
            finally:
                db.close()
        return None

    def _check_window_memory(self, bucket_id: str, limit: int, window: int) -> Tuple[bool, int, int, int]:
        now_wall = time.time()
        now_mono = time.monotonic()
        reset_epoch = int(now_wall + window)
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
            if len(self._rl_buckets) > 12000:
                stale = [k for k, q in self._rl_buckets.items() if not q or q[-1] <= cutoff]
                for k in stale[:2500]:
                    self._rl_buckets.pop(k, None)
            return True, limit, remaining, reset_epoch

    def _eval_bucket(self, bucket_id: str, limit: int, window: int) -> Tuple[bool, int, int, int]:
        limit = max(1, int(limit))
        window = max(1, int(window))
        res = self._check_window_redis(bucket_id, limit, window)
        if res is not None:
            return res
        if self._shared_db_mode:
            db_res = self._check_window_shared_db(bucket_id, limit, window)
            if db_res is not None:
                return db_res
        return self._check_window_memory(bucket_id, limit, window)

    def check_rate_limit(self, tier: str, subject_key: str) -> Tuple[bool, int, int, int]:
        """
        Backward-compatible sliding-window rate limiter check by tier and subject_key.
        Returns (allowed, limit, remaining, reset_epoch_seconds).
        """
        rule = self._rules.get(tier) or self._rules["default"]
        if not rule.is_enabled:
            return True, rule.max_requests, rule.max_requests, int(time.time() + rule.window_seconds)
        if rule.rps_limit and rule.rps_limit > 0:
            ok_rps, _, _, reset_rps = self._eval_bucket(f"rps:{tier}:{subject_key}", rule.rps_limit, 1)
            if not ok_rps:
                return False, rule.rps_limit, 0, reset_rps
        return self._eval_bucket(f"{tier}:{subject_key}", rule.max_requests, rule.window_seconds)

    def evaluate_request_limits(
        self,
        *,
        method: str,
        path: str,
        client_ip: str,
        employee_id: Optional[int],
        role: Optional[str],
    ) -> Tuple[bool, Dict[str, str], Optional[Dict[str, Any]]]:
        """
        Evaluate multi-dimensional rate limits across:
        - Per-API-endpoint override
        - Global application RPM & RPS
        - Per-IP limit
        - Per-User limit (if authenticated)
        - Per-Role limit (if authenticated)
        - Endpoint tier limit
        Returns (allowed, response_headers, violation_details_or_none).
        """
        norm_path = self._normalize_path(path)
        tier = self.classify_tier(path)
        ep_key = f"{method.upper()}:{norm_path}"
        subject_tier = f"user:{employee_id}" if employee_id is not None else f"ip:{client_ip}"

        checks: List[Tuple[str, str, str, RateLimitRule]] = []
        with self._lock:
            ep_rule = self._scoped_rules.get(("endpoint", ep_key)) or self._scoped_rules.get(("endpoint", norm_path))
            if ep_rule and ep_rule.is_enabled:
                checks.append(("endpoint", f"ep:{ep_key}:{subject_tier}", ep_rule.scope_key, ep_rule))

            glob_rule = self._scoped_rules.get(("global", "application"))
            if glob_rule and glob_rule.is_enabled:
                checks.append(("global", "global:application", "application", glob_rule))

            ip_rule = self._scoped_rules.get(("ip", client_ip)) or self._scoped_rules.get(("ip", "default"))
            if ip_rule and ip_rule.is_enabled:
                checks.append(("ip", f"ip:{client_ip}", client_ip, ip_rule))

            if employee_id is not None:
                user_rule = self._scoped_rules.get(("user", str(employee_id))) or self._scoped_rules.get(("user", "authenticated"))
                if user_rule and user_rule.is_enabled:
                    checks.append(("user", f"user:{employee_id}", str(employee_id), user_rule))

            if role:
                role_rule = self._scoped_rules.get(("role", role.upper()))
                if role_rule and role_rule.is_enabled:
                    checks.append(("role", f"role:{role.upper()}:{employee_id or client_ip}", role.upper(), role_rule))

            tier_rule = self._rules.get(tier) or self._rules["default"]
            if tier_rule.is_enabled:
                checks.append(("tier", f"{tier}:{subject_tier}", tier, tier_rule))

        primary_headers: Dict[str, str] = {"X-RateLimit-Algorithm": "sliding_window"}
        for scope_type, bucket_key, scope_key, rule in checks:
            # 1) Optional per-second burst check (RPS)
            if rule.rps_limit and rule.rps_limit > 0:
                ok_s, lim_s, rem_s, reset_s = self._eval_bucket(f"rps:{bucket_key}", rule.rps_limit, 1)
                if not ok_s:
                    retry_s = max(1, reset_s - int(time.time()))
                    headers = {
                        "X-RateLimit-Algorithm": "sliding_window",
                        "X-RateLimit-Scope": f"{scope_type}_rps",
                        "X-RateLimit-Limit": str(lim_s),
                        "X-RateLimit-Remaining": "0",
                        "X-RateLimit-Reset": str(reset_s),
                        "Retry-After": str(retry_s),
                    }
                    return False, headers, {
                        "scope_type": f"{scope_type}_rps",
                        "scope_key": scope_key,
                        "tier": tier,
                        "limit_value": lim_s,
                        "window_seconds": 1,
                        "retry_after_seconds": retry_s,
                    }

            # 2) Window (RPM / custom window) check
            ok_w, lim_w, rem_w, reset_w = self._eval_bucket(bucket_key, rule.max_requests, rule.window_seconds)
            if scope_type == "tier" or "X-RateLimit-Limit" not in primary_headers:
                primary_headers = {
                    "X-RateLimit-Algorithm": "sliding_window",
                    "X-RateLimit-Scope": scope_type,
                    "X-RateLimit-Limit": str(lim_w),
                    "X-RateLimit-Remaining": str(rem_w),
                    "X-RateLimit-Reset": str(reset_w),
                }
            if not ok_w:
                retry_w = max(1, reset_w - int(time.time()))
                headers = {
                    "X-RateLimit-Algorithm": "sliding_window",
                    "X-RateLimit-Scope": scope_type,
                    "X-RateLimit-Limit": str(lim_w),
                    "X-RateLimit-Remaining": "0",
                    "X-RateLimit-Reset": str(reset_w),
                    "Retry-After": str(retry_w),
                }
                return False, headers, {
                    "scope_type": scope_type,
                    "scope_key": scope_key,
                    "tier": tier,
                    "limit_value": lim_w,
                    "window_seconds": rule.window_seconds,
                    "retry_after_seconds": retry_w,
                }

        return True, primary_headers, None

    def get_rules(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [self._serialize_rule(r) for r in self._rules.values()]

    def get_all_rules(self) -> List[Dict[str, Any]]:
        with self._lock:
            combined = list(self._scoped_rules.values()) + list(self._rules.values())
            return [self._serialize_rule(r) for r in combined]

    def update_rule(
        self,
        tier: str,
        max_requests: int,
        window_seconds: Optional[int] = None,
        *,
        scope_type: str = "tier",
        scope_key: Optional[str] = None,
        rps_limit: Optional[int] = None,
        is_enabled: Optional[bool] = None,
        description: Optional[str] = None,
    ) -> Dict[str, Any]:
        s_type = (scope_type or "tier").strip().lower()
        s_key = (scope_key or tier).strip()
        if s_type != "tier" and ":" in tier and scope_key is None:
            s_key = tier.split(":", 1)[1]

        with self._lock:
            if s_type == "tier":
                if s_key not in self._rules:
                    raise KeyError(f"Unknown rate-limit tier: {s_key}")
                rule = self._rules[s_key]
            else:
                rule = self._scoped_rules.get((s_type, s_key))
                if rule is None:
                    rule = RateLimitRule(
                        tier=f"{s_type}:{s_key}",
                        scope_type=s_type,
                        scope_key=s_key,
                        max_requests=max(1, min(100000, int(max_requests))),
                        window_seconds=max(1, min(3600, int(window_seconds or 60))),
                        description=description or f"Custom {s_type} rate limit for {s_key}",
                    )
                    self._scoped_rules[(s_type, s_key)] = rule

            rule.max_requests = max(1, min(100000, int(max_requests)))
            if window_seconds is not None:
                rule.window_seconds = max(1, min(3600, int(window_seconds)))
            if rps_limit is not None:
                rule.rps_limit = max(1, int(rps_limit)) if rps_limit > 0 else None
            if is_enabled is not None:
                rule.is_enabled = bool(is_enabled)
            if description is not None:
                rule.description = description
            return self._serialize_rule(rule)

    def record_rate_limit_event(
        self,
        *,
        request_id: str,
        scope_type: str,
        scope_key: str,
        tier: str,
        method: str,
        path: str,
        client_ip: str,
        employee_id: Optional[int],
        role: Optional[str],
        limit_value: int,
        window_seconds: int,
        retry_after_seconds: int,
    ) -> None:
        evt = {
            "request_id": request_id,
            "scope_type": scope_type,
            "scope_key": scope_key,
            "tier": tier,
            "method": method,
            "endpoint": self._normalize_path(path),
            "client_ip": client_ip,
            "employee_id": employee_id,
            "role": role,
            "limit_value": limit_value,
            "window_seconds": window_seconds,
            "retry_after_seconds": retry_after_seconds,
            "created_at": datetime.utcnow().isoformat() + "Z",
        }
        with self._lock:
            self._recent_rl_events.append(evt)
            self._pending_db_rl_events.append(evt)
        self._trigger_async_flush()

    def enqueue_request_log(
        self,
        *,
        request_id: str,
        method: str,
        path: str,
        status_code: int,
        duration_ms: float,
        client_ip: str,
        employee_id: Optional[int],
        role: Optional[str],
        rate_limited: bool = False,
        error_code: Optional[str] = None,
    ) -> None:
        row = {
            "request_id": request_id,
            "method": method,
            "endpoint": self._normalize_path(path)[:220],
            "status_code": status_code,
            "duration_ms": round(duration_ms, 2),
            "client_ip": client_ip[:64],
            "employee_id": employee_id,
            "role": role,
            "tier": self.classify_tier(path),
            "rate_limited": rate_limited,
            "error_code": error_code,
        }
        should_flush = False
        with self._lock:
            self._pending_db_logs.append(row)
            should_flush = len(self._pending_db_logs) >= 50
        if should_flush:
            self._trigger_async_flush()

    def _trigger_async_flush(self) -> None:
        """Schedule a non-blocking single-flight background DB flush so the ASGI event loop never stalls."""
        with self._lock:
            if self._async_flush_running:
                return
            self._async_flush_running = True

        def _worker() -> None:
            try:
                self.flush_logs_to_db(force=True)
            finally:
                with self._lock:
                    self._async_flush_running = False

        threading.Thread(target=_worker, daemon=True, name="vcamp-log-flush").start()

    def flush_logs_to_db(self, *, force: bool = True, min_batch: int = 25) -> int:
        with self._lock:
            if not force and len(self._pending_db_logs) < min_batch and not self._pending_db_rl_events:
                return 0
            req_batch = []
            while self._pending_db_logs:
                req_batch.append(self._pending_db_logs.popleft())
            rl_batch = []
            while self._pending_db_rl_events:
                rl_batch.append(self._pending_db_rl_events.popleft())

        if not req_batch and not rl_batch:
            return 0
        try:
            from ..database import SessionLocal
            from ..models.api_management import APIRateLimitEvent, APIRequestLog

            now_utc = datetime.utcnow()
            with self._flush_lock:
                db = SessionLocal()
                try:
                    if req_batch:
                        for item in req_batch:
                            item.setdefault("created_at", now_utc)
                        db.bulk_insert_mappings(APIRequestLog, req_batch)
                    if rl_batch:
                        mapped_rl = [
                            {
                                "request_id": evt["request_id"],
                                "scope_type": evt["scope_type"],
                                "scope_key": evt["scope_key"],
                                "tier": evt["tier"],
                                "method": evt["method"],
                                "endpoint": evt["endpoint"],
                                "client_ip": evt["client_ip"],
                                "employee_id": evt["employee_id"],
                                "role": evt["role"],
                                "limit_value": evt["limit_value"],
                                "window_seconds": evt["window_seconds"],
                                "retry_after_seconds": evt["retry_after_seconds"],
                                "created_at": now_utc,
                            }
                            for evt in rl_batch
                        ]
                        db.bulk_insert_mappings(APIRateLimitEvent, mapped_rl)
                    db.commit()
                    return len(req_batch) + len(rl_batch)
                except Exception:
                    db.rollback()
                    return 0
                finally:
                    db.close()
        except Exception:
            return 0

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
            rl_events = list(reversed(self._recent_rl_events))
            db_q_count = self._db_query_count
            startup_info = dict(self._startup_timings)
            timeout_s = self.request_timeout_seconds
            max_body_bytes = self.max_request_body_bytes

        ws_mb, peak_ws_mb = _read_process_memory_mb()
        cpu_s = round(time.process_time(), 3)
        failed = t4xx + t5xx
        successful = max(0, total - failed)

        return {
            "worker": {
                "pid": os.getpid(),
                "hostname": socket.gethostname(),
                "uptime_seconds": round(uptime, 1),
                "redis_rate_limiter": self._redis_client is not None,
                "rate_limit_backend": self.get_storage_mode(),
            },
            "resources": {
                "working_set_mb": ws_mb,
                "peak_working_set_mb": peak_ws_mb,
                "cpu_time_seconds": cpu_s,
            },
            "startup": startup_info,
            "request_config": {
                "request_timeout_seconds": timeout_s,
                "max_request_body_bytes": max_body_bytes,
                "rate_limit_backend": self.get_storage_mode(),
            },
            "traffic": {
                "active_requests": active,
                "total_requests": total,
                "successful_requests": successful,
                "failed_requests": failed,
                "successful_pct": round((successful / total) * 100.0, 2) if total else 0.0,
                "failed_pct": round((failed / total) * 100.0, 2) if total else 0.0,
                "rate_limited_pct": round((t429 / total) * 100.0, 2) if total else 0.0,
                "rpm_1m": c_1m,
                "rpm_5m_avg": round(c_5m / 5.0, 2),
                "rpm_15m_avg": round(c_15m / 15.0, 2),
                "rps_10s": round(c_10s / 10.0, 2),
                "errors_4xx": t4xx,
                "errors_5xx": t5xx,
                "rate_limited_429": t429,
                "error_rate_pct": round((failed / total) * 100.0, 2) if total else 0.0,
            },
            "latency_ms": {
                "min": round(latencies[0], 2) if latencies else 0.0,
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
            "recent_rate_limit_events": rl_events[:25],
            "rate_limits": self.get_rules(),
            "rate_limits_all": self.get_all_rules(),
        }


api_metrics_service = APIMetricsAndRateLimitService()
