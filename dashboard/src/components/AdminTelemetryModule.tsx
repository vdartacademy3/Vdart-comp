import React, { useEffect, useState } from 'react';
import { apiClient } from '../services/apiClient';
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  Cpu,
  Database,
  Gauge,
  RefreshCw,
  Server,
  Shield,
  Zap,
} from 'lucide-react';

interface PerformanceData {
  worker: {
    pid: number;
    hostname: string;
    uptime_seconds: number;
    redis_rate_limiter: boolean;
    rate_limit_backend?: string;
  };
  request_config?: {
    request_timeout_seconds: number;
    max_request_body_bytes: number;
    rate_limit_backend: string;
  };
  traffic: {
    active_requests: number;
    total_requests: number;
    successful_requests?: number;
    failed_requests?: number;
    successful_pct?: number;
    failed_pct?: number;
    rate_limited_pct?: number;
    rpm_1m: number;
    rpm_5m_avg: number;
    rpm_15m_avg: number;
    rps_10s: number;
    errors_4xx: number;
    errors_5xx: number;
    rate_limited_429: number;
    error_rate_pct: number;
  };
  latency_ms: {
    min?: number;
    avg: number;
    p50: number;
    p95: number;
    p99: number;
    max: number;
  };
  database: {
    total_queries: number;
    avg_query_ms: number;
    p95_query_ms: number;
    slow_queries: Array<{ duration_ms: number; statement: string; timestamp: string }>;
    pool: Record<string, any>;
  };
  cache: {
    entries: number;
    hits: number;
    misses: number;
    hit_rate_pct: number;
  };
  rpm_series: Array<{ minute: string; rpm: number; errors: number; avg_ms: number }>;
  top_endpoints: Array<{
    endpoint: string;
    count: number;
    errors_4xx: number;
    errors_5xx: number;
    rate_limited: number;
    avg_ms: number;
    p95_ms: number;
    max_ms: number;
  }>;
  slow_requests: Array<{
    request_id: string;
    endpoint: string;
    status_code: number;
    duration_ms: number;
    timestamp: string;
  }>;
  rate_limits: Array<{
    tier: string;
    scope_type?: string;
    scope_key?: string;
    max_requests: number;
    window_seconds: number;
    rps_limit?: number | null;
    is_enabled?: boolean;
    description: string;
  }>;
  rate_limits_all?: Array<{
    tier: string;
    scope_type: string;
    scope_key: string;
    max_requests: number;
    window_seconds: number;
    rps_limit?: number | null;
    is_enabled: boolean;
    description: string;
  }>;
  recent_rate_limit_events?: Array<{
    request_id: string;
    scope_type: string;
    scope_key: string;
    tier: string;
    method: string;
    endpoint: string;
    client_ip: string;
    limit_value: number;
    retry_after_seconds: number;
    created_at: string;
  }>;
}

interface ClusterStatus {
  target_employee_capacity: number;
  registered_employees: number;
  active_sessions: number;
  configured_workers: number;
  load_balancer_strategy: string;
  gzip_compression: boolean;
  database_pool: Record<string, any>;
  production_pg_ready: boolean;
  worker_pid: number;
  redis_shared_rate_limit: boolean;
  recommendations: string[];
}

export const AdminTelemetryModule: React.FC = () => {
  const [perf, setPerf] = useState<PerformanceData | null>(null);
  const [cluster, setCluster] = useState<ClusterStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [autoRefresh, setAutoRefresh] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editingLimits, setEditingLimits] = useState<Record<string, { max_requests: number; rps_limit: string; is_enabled: boolean }>>({});
  const [gatewayCfg, setGatewayCfg] = useState({
    request_timeout_seconds: 30,
    max_request_body_bytes: 2097152,
    shared_db_rate_limiting: false,
  });
  const [customRule, setCustomRule] = useState({
    scope_type: 'endpoint',
    scope_key: '',
    max_requests: 60,
    rps_limit: '',
    description: '',
  });

  const loadTelemetry = async () => {
    setLoading(true);
    setError(null);
    try {
      const [p, c, cfg] = await Promise.all([
        apiClient.get<PerformanceData>('/system/performance'),
        apiClient.get<ClusterStatus>('/system/cluster-status'),
        apiClient.get<any>('/system/api-config').catch(() => null),
      ]);
      setPerf(p);
      setCluster(c);
      if (cfg) {
        setGatewayCfg({
          request_timeout_seconds: Number(cfg.request_timeout_seconds ?? 30),
          max_request_body_bytes: Number(cfg.max_request_body_bytes ?? 2097152),
          shared_db_rate_limiting: cfg.rate_limit_backend === 'shared_db',
        });
      }
      const ruleList = p.rate_limits_all || p.rate_limits || [];
      setEditingLimits((prev) => {
        const next = { ...prev };
        for (const r of ruleList) {
          const ruleKey = `${r.scope_type || 'tier'}:${r.scope_key || r.tier}`;
          if (next[ruleKey] === undefined) {
            next[ruleKey] = {
              max_requests: r.max_requests,
              rps_limit: r.rps_limit ? String(r.rps_limit) : '',
              is_enabled: r.is_enabled ?? true,
            };
          }
        }
        return next;
      });
    } catch (err: any) {
      setError(err.message || 'Failed to load performance & scaling telemetry.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadTelemetry();
  }, []);

  useEffect(() => {
    if (!autoRefresh) return;
    const timer = setInterval(() => {
      void loadTelemetry();
    }, 5000);
    return () => clearInterval(timer);
  }, [autoRefresh]);

  const handleUpdateLimit = async (scopeType: string, scopeKey: string, tierLabel: string) => {
    const ruleKey = `${scopeType}:${scopeKey}`;
    const entry = editingLimits[ruleKey];
    if (!entry || entry.max_requests < 1) return;
    setError(null);
    try {
      await apiClient.put('/system/rate-limits', {
        tier: tierLabel,
        scope_type: scopeType,
        scope_key: scopeKey,
        max_requests: Number(entry.max_requests),
        rps_limit: entry.rps_limit ? Number(entry.rps_limit) : 0,
        is_enabled: entry.is_enabled,
      });
      setNotice(`Updated ${scopeType} limit "${scopeKey}" to ${entry.max_requests} req/min.`);
      setTimeout(() => setNotice(null), 3000);
      await loadTelemetry();
    } catch (err: any) {
      setError(err.message || 'Failed to update rate limit.');
    }
  };

  const handleAddCustomRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!customRule.scope_key.trim()) return;
    setError(null);
    try {
      await apiClient.put('/system/rate-limits', {
        tier: `${customRule.scope_type}:${customRule.scope_key.trim()}`,
        scope_type: customRule.scope_type,
        scope_key: customRule.scope_key.trim(),
        max_requests: Number(customRule.max_requests),
        rps_limit: customRule.rps_limit ? Number(customRule.rps_limit) : 0,
        description: customRule.description.trim() || undefined,
      });
      setCustomRule({ scope_type: 'endpoint', scope_key: '', max_requests: 60, rps_limit: '', description: '' });
      setNotice('Custom scoped rate-limit rule saved.');
      setTimeout(() => setNotice(null), 3000);
      await loadTelemetry();
    } catch (err: any) {
      setError(err.message || 'Failed to save custom rule.');
    }
  };

  const handleDeleteCustomRule = async (scopeType: string, scopeKey: string) => {
    setError(null);
    try {
      await apiClient.delete(`/system/rate-limits/rules/${scopeType}/${encodeURIComponent(scopeKey)}`);
      setNotice(`Removed custom rule ${scopeType}:${scopeKey}.`);
      setTimeout(() => setNotice(null), 2500);
      await loadTelemetry();
    } catch (err: any) {
      setError(err.message || 'Failed to delete rule.');
    }
  };

  const handleSaveGatewayConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await apiClient.put('/system/api-config', gatewayCfg);
      setNotice('Updated API gateway timeout, payload limit & shared storage mode.');
      setTimeout(() => setNotice(null), 3000);
      await loadTelemetry();
    } catch (err: any) {
      setError(err.message || 'Failed to update API config.');
    }
  };

  const handleApplyRetention = async () => {
    setError(null);
    try {
      const res = await apiClient.post('/system/retention/apply?retention_days=30');
      setNotice(`Retention pruned ${res.purged_logs} logs, ${res.purged_events} 429 events, ${res.purged_idempotency} expired idempotency keys.`);
      setTimeout(() => setNotice(null), 4000);
      await loadTelemetry();
    } catch (err: any) {
      setError(err.message || 'Failed to apply retention policy.');
    }
  };

  const maxSeriesRpm = Math.max(1, ...(perf?.rpm_series || []).map((b) => b.rpm));

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-vcamp-text flex items-center gap-2">
            <Gauge className="w-5 h-5 text-vcamp-primary" /> RPM Monitoring, Rate Limiting &amp; Load Balancing
          </h2>
          <p className="text-xs text-vcamp-muted">
            Live API request throughput (RPM), P50/P95/P99 latency, DB pooling, TTL cache &amp; 600-employee capacity.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <label className="flex items-center gap-1.5 text-xs text-vcamp-text bg-white border border-vcamp-border px-3 py-1.5 rounded-xl cursor-pointer">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
            />
            <span>Live 5s Poll</span>
          </label>
          <button
            type="button"
            onClick={() => void loadTelemetry()}
            disabled={loading}
            className="p-2 rounded-xl bg-white border border-vcamp-border hover:bg-slate-50 text-vcamp-muted"
            title="Refresh Telemetry"
          >
            <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {notice && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
          <span>{notice}</span>
        </div>
      )}
      {error && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-vcamp-error text-xs flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Primary KPI Cards */}
      {perf && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="flex items-center justify-between text-xs text-vcamp-muted">
              <span>Live RPM (1m)</span>
              <Activity className="w-4 h-4 text-vcamp-primary" />
            </div>
            <div className="text-2xl font-bold text-vcamp-primary mt-1">{perf.traffic.rpm_1m}</div>
            <div className="text-[11px] text-vcamp-muted mt-0.5">
              5m avg: {perf.traffic.rpm_5m_avg} • RPS (10s): {perf.traffic.rps_10s}
            </div>
          </div>

          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="flex items-center justify-between text-xs text-vcamp-muted">
              <span>Latency (P50 / P95 / P99)</span>
              <Zap className="w-4 h-4 text-emerald-600" />
            </div>
            <div className="text-lg font-bold text-vcamp-text mt-1">
              {perf.latency_ms.p50} / {perf.latency_ms.p95} / {perf.latency_ms.p99} ms
            </div>
            <div className="text-[11px] text-vcamp-muted mt-0.5">
              Min: {perf.latency_ms.min ?? 0} ms • Avg: {perf.latency_ms.avg} ms • Max: {perf.latency_ms.max} ms
            </div>
          </div>

          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="flex items-center justify-between text-xs text-vcamp-muted">
              <span>Errors &amp; Rate Limits</span>
              <Shield className="w-4 h-4 text-amber-600" />
            </div>
            <div className="text-2xl font-bold text-vcamp-text mt-1">{perf.traffic.error_rate_pct}%</div>
            <div className="text-[11px] text-vcamp-muted mt-0.5">
              OK: {perf.traffic.successful_requests ?? (perf.traffic.total_requests - perf.traffic.errors_4xx - perf.traffic.errors_5xx)} ({perf.traffic.successful_pct ?? (perf.traffic.total_requests ? Number((((perf.traffic.total_requests - perf.traffic.errors_4xx - perf.traffic.errors_5xx) / perf.traffic.total_requests) * 100).toFixed(1)) : 0)}%) • Fail: {perf.traffic.failed_requests ?? (perf.traffic.errors_4xx + perf.traffic.errors_5xx)} ({perf.traffic.failed_pct ?? perf.traffic.error_rate_pct}%) • 429: {perf.traffic.rate_limited_429} ({perf.traffic.rate_limited_pct ?? 0}%)
            </div>
          </div>

          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="flex items-center justify-between text-xs text-vcamp-muted">
              <span>Cache &amp; DB Performance</span>
              <Database className="w-4 h-4 text-vcamp-primary" />
            </div>
            <div className="text-2xl font-bold text-emerald-600 mt-1">{perf.cache.hit_rate_pct}% Hit</div>
            <div className="text-[11px] text-vcamp-muted mt-0.5">
              DB avg: {perf.database.avg_query_ms} ms • Queries: {perf.database.total_queries}
            </div>
          </div>
        </div>
      )}

      {/* 15-Minute RPM Bar Chart */}
      {perf && (
        <div className="p-5 rounded-2xl bg-white border border-vcamp-border shadow-sm space-y-3">
          <div className="flex items-center justify-between">
            <h3 className="text-sm font-bold text-vcamp-text">Rolling 15-Minute RPM Throughput</h3>
            <span className="text-[11px] text-vcamp-muted">
              Total Requests: <strong>{perf.traffic.total_requests}</strong> • Active In-Flight:{' '}
              <strong>{perf.traffic.active_requests}</strong>
            </span>
          </div>
          <div className="h-36 flex items-end gap-1.5 pt-4 border-b border-slate-200 pb-1">
            {perf.rpm_series.map((b) => {
              const pct = Math.max(4, Math.round((b.rpm / maxSeriesRpm) * 100));
              return (
                <div key={b.minute} className="flex-1 flex flex-col items-center gap-1 group" title={`${b.minute} UTC: ${b.rpm} req/min (${b.errors} errors, avg ${b.avg_ms}ms)`}>
                  <div className="w-full flex items-end justify-center h-24">
                    <div
                      style={{ height: `${pct}%` }}
                      className={`w-full max-w-[26px] rounded-t-md transition-all ${
                        b.errors > 0 ? 'bg-amber-500' : 'bg-vcamp-primary/85 group-hover:bg-vcamp-primary'
                      }`}
                    />
                  </div>
                  <span className="text-[9px] font-mono text-vcamp-muted hidden sm:block">{b.minute}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Load Balancing & 600-Employee Cluster Status */}
      {cluster && (
        <div className="p-5 rounded-2xl bg-white border border-vcamp-border shadow-sm space-y-3">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <h3 className="text-sm font-bold text-vcamp-text flex items-center gap-2">
              <Server className="w-4 h-4 text-vcamp-primary" /> Scalable Load Balancing &amp; 600-Employee Readiness
            </h3>
            <span className="px-2.5 py-0.5 rounded-full bg-vcamp-secondary text-vcamp-primary text-[11px] font-bold">
              Capacity Target: {cluster.target_employee_capacity} Concurrent Employees
            </span>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
              <span className="text-[11px] text-vcamp-muted block">LB Strategy</span>
              <span className="font-bold text-vcamp-text">{cluster.load_balancer_strategy}</span>
            </div>
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
              <span className="text-[11px] text-vcamp-muted block">Workers &amp; PID</span>
              <span className="font-bold text-vcamp-text">{cluster.configured_workers} workers (PID {cluster.worker_pid})</span>
            </div>
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
              <span className="text-[11px] text-vcamp-muted block">Registered / Active</span>
              <span className="font-bold text-vcamp-text">{cluster.registered_employees} users / {cluster.active_sessions} sessions</span>
            </div>
            <div className="p-3 rounded-xl bg-slate-50 border border-slate-200">
              <span className="text-[11px] text-vcamp-muted block">DB Engine &amp; RL Store</span>
              <span className="font-bold text-vcamp-text">
                {cluster.database_pool?.dialect || 'sqlite'} • Store: {perf?.worker?.rate_limit_backend || (cluster.redis_shared_rate_limit ? 'redis' : 'memory')}
              </span>
            </div>
          </div>
          {cluster.recommendations.length > 0 && (
            <div className="p-3 rounded-xl bg-blue-50 border border-blue-200 text-[11px] text-blue-900">
              {cluster.recommendations.join(' ')}
            </div>
          )}
        </div>
      )}

      {/* Gateway Config & Retention Controls */}
      <form onSubmit={handleSaveGatewayConfig} className="p-5 rounded-2xl bg-white border border-vcamp-border shadow-sm space-y-3 text-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-bold text-vcamp-text">API Gateway Timeout, Payload Size &amp; Storage</h3>
          <button
            type="button"
            onClick={() => void handleApplyRetention()}
            className="px-3 py-1.5 rounded-lg border border-vcamp-border bg-slate-50 hover:bg-slate-100 text-xs font-semibold"
          >
            Prune Old Telemetry &amp; Expired Keys
          </button>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-4 gap-3 items-end">
          <div>
            <label className="block font-semibold mb-1">Request Timeout (sec)</label>
            <input
              type="number"
              step="0.5"
              min={0.5}
              max={120}
              value={gatewayCfg.request_timeout_seconds}
              onChange={(e) => setGatewayCfg({ ...gatewayCfg, request_timeout_seconds: Number(e.target.value) })}
              className="w-full px-3 py-1.5 rounded-lg border border-vcamp-border"
            />
          </div>
          <div>
            <label className="block font-semibold mb-1">Max JSON Body (bytes)</label>
            <input
              type="number"
              min={1024}
              max={52428800}
              value={gatewayCfg.max_request_body_bytes}
              onChange={(e) => setGatewayCfg({ ...gatewayCfg, max_request_body_bytes: Number(e.target.value) })}
              className="w-full px-3 py-1.5 rounded-lg border border-vcamp-border"
            />
          </div>
          <label className="flex items-center gap-2 py-2 cursor-pointer">
            <input
              type="checkbox"
              checked={gatewayCfg.shared_db_rate_limiting}
              onChange={(e) => setGatewayCfg({ ...gatewayCfg, shared_db_rate_limiting: e.target.checked })}
            />
            <span>Shared DB Multi-Instance Store</span>
          </label>
          <button type="submit" className="px-4 py-1.5 rounded-lg bg-vcamp-primary text-white font-semibold">
            Save Gateway Config
          </button>
        </div>
      </form>

      {/* Multi-Dimensional Rate Limit Controls */}
      {perf && (
        <div className="p-5 rounded-2xl bg-white border border-vcamp-border shadow-sm space-y-4">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <h3 className="text-sm font-bold text-vcamp-text flex items-center gap-2">
              <Cpu className="w-4 h-4 text-vcamp-primary" /> Multi-Dimensional Sliding-Window Rate Limits (Global, Role, User, IP, Endpoint, Tier)
            </h3>
          </div>
          <form onSubmit={handleAddCustomRule} className="grid grid-cols-1 sm:grid-cols-6 gap-2 text-xs bg-slate-50 p-3 rounded-xl border border-slate-200">
            <select
              value={customRule.scope_type}
              onChange={(e) => setCustomRule({ ...customRule, scope_type: e.target.value })}
              className="px-2.5 py-1.5 rounded-lg border border-vcamp-border bg-white"
            >
              <option value="endpoint">Endpoint</option>
              <option value="ip">Client IP</option>
              <option value="user">Employee ID</option>
            </select>
            <input
              required
              value={customRule.scope_key}
              onChange={(e) => setCustomRule({ ...customRule, scope_key: e.target.value })}
              placeholder={customRule.scope_type === 'endpoint' ? 'GET:/api/employees' : 'key...'}
              className="sm:col-span-2 px-2.5 py-1.5 rounded-lg border border-vcamp-border bg-white"
            />
            <input
              type="number"
              min={1}
              value={customRule.max_requests}
              onChange={(e) => setCustomRule({ ...customRule, max_requests: Number(e.target.value) })}
              placeholder="RPM"
              className="px-2.5 py-1.5 rounded-lg border border-vcamp-border bg-white"
            />
            <input
              type="number"
              min={0}
              value={customRule.rps_limit}
              onChange={(e) => setCustomRule({ ...customRule, rps_limit: e.target.value })}
              placeholder="RPS burst (opt)"
              className="px-2.5 py-1.5 rounded-lg border border-vcamp-border bg-white"
            />
            <button type="submit" className="px-3 py-1.5 rounded-lg bg-vcamp-primary text-white font-semibold">
              Add Rule
            </button>
          </form>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-vcamp-muted">
                  <th className="py-2 pr-3">Scope</th>
                  <th className="py-2 pr-3">Target / Key</th>
                  <th className="py-2 pr-3">Description</th>
                  <th className="py-2 pr-3">RPM Limit</th>
                  <th className="py-2 pr-3">RPS Burst</th>
                  <th className="py-2 pr-3">Enabled</th>
                  <th className="py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(perf.rate_limits_all || perf.rate_limits).map((rl) => {
                  const sType = rl.scope_type || 'tier';
                  const sKey = rl.scope_key || rl.tier;
                  const rKey = `${sType}:${sKey}`;
                  const editState = editingLimits[rKey] || {
                    max_requests: rl.max_requests,
                    rps_limit: rl.rps_limit ? String(rl.rps_limit) : '',
                    is_enabled: rl.is_enabled ?? true,
                  };
                  const canDelete = sType === 'endpoint' || (sType === 'ip' && sKey !== 'default') || (sType === 'user' && sKey !== 'authenticated');
                  return (
                    <tr key={rKey}>
                      <td className="py-2 pr-3 font-mono uppercase text-[10px] text-vcamp-muted">{sType}</td>
                      <td className="py-2 pr-3 font-mono font-bold text-vcamp-primary">{sKey}</td>
                      <td className="py-2 pr-3 text-vcamp-muted">{rl.description}</td>
                      <td className="py-2 pr-3">
                        <input
                          type="number"
                          min={1}
                          max={100000}
                          value={editState.max_requests}
                          onChange={(e) =>
                            setEditingLimits((prev) => ({
                              ...prev,
                              [rKey]: { ...editState, max_requests: Number(e.target.value) },
                            }))
                          }
                          className="w-20 px-2 py-1 rounded-lg border border-vcamp-border text-xs outline-none focus:border-vcamp-primary"
                        />
                      </td>
                      <td className="py-2 pr-3">
                        <input
                          type="number"
                          min={0}
                          max={50000}
                          placeholder="—"
                          value={editState.rps_limit}
                          onChange={(e) =>
                            setEditingLimits((prev) => ({
                              ...prev,
                              [rKey]: { ...editState, rps_limit: e.target.value },
                            }))
                          }
                          className="w-16 px-2 py-1 rounded-lg border border-vcamp-border text-xs outline-none focus:border-vcamp-primary"
                        />
                      </td>
                      <td className="py-2 pr-3">
                        <input
                          type="checkbox"
                          checked={editState.is_enabled}
                          onChange={(e) =>
                            setEditingLimits((prev) => ({
                              ...prev,
                              [rKey]: { ...editState, is_enabled: e.target.checked },
                            }))
                          }
                        />
                      </td>
                      <td className="py-2 text-right space-x-1">
                        <button
                          type="button"
                          onClick={() => void handleUpdateLimit(sType, sKey, rl.tier)}
                          className="px-2.5 py-1 rounded-lg bg-vcamp-secondary text-vcamp-primary font-semibold hover:bg-blue-100"
                        >
                          Apply
                        </button>
                        {canDelete && (
                          <button
                            type="button"
                            onClick={() => void handleDeleteCustomRule(sType, sKey)}
                            className="px-2 py-1 rounded-lg bg-rose-50 text-rose-700 font-semibold hover:bg-rose-100"
                          >
                            Delete
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Recent 429 Rate Limit Events */}
      {perf && (perf.recent_rate_limit_events || []).length > 0 && (
        <div className="p-5 rounded-2xl bg-white border border-vcamp-border shadow-sm space-y-3">
          <h3 className="text-sm font-bold text-vcamp-text">Recent HTTP 429 Rate-Limit Events</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-vcamp-muted">
                  <th className="py-2 pr-3">Time</th>
                  <th className="py-2 pr-3">Scope</th>
                  <th className="py-2 pr-3">Endpoint</th>
                  <th className="py-2 pr-3">IP / User</th>
                  <th className="py-2 pr-3">Limit / Retry-After</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(perf.recent_rate_limit_events || []).map((ev, i) => (
                  <tr key={`${ev.request_id}-${i}`}>
                    <td className="py-2 pr-3 font-mono text-[11px] text-vcamp-muted">{ev.created_at.slice(11, 19)}</td>
                    <td className="py-2 pr-3 font-mono">{ev.scope_type}:{ev.scope_key}</td>
                    <td className="py-2 pr-3 font-mono text-[11px]">{ev.method} {ev.endpoint}</td>
                    <td className="py-2 pr-3">{ev.client_ip}</td>
                    <td className="py-2 pr-3 text-rose-700 font-semibold">{ev.limit_value} ({ev.retry_after_seconds}s)</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Top Endpoints Table */}
      {perf && perf.top_endpoints.length > 0 && (
        <div className="p-5 rounded-2xl bg-white border border-vcamp-border shadow-sm space-y-3">
          <h3 className="text-sm font-bold text-vcamp-text">Endpoint Traffic &amp; Latency Breakdown</h3>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-vcamp-muted">
                  <th className="py-2 pr-4">Endpoint</th>
                  <th className="py-2 pr-4">Requests</th>
                  <th className="py-2 pr-4">Avg (ms)</th>
                  <th className="py-2 pr-4">P95 (ms)</th>
                  <th className="py-2 pr-4">4xx / 5xx / 429</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {perf.top_endpoints.map((ep) => (
                  <tr key={ep.endpoint}>
                    <td className="py-2 pr-4 font-mono text-[11px] text-vcamp-text">{ep.endpoint}</td>
                    <td className="py-2 pr-4 font-semibold">{ep.count}</td>
                    <td className="py-2 pr-4">{ep.avg_ms}</td>
                    <td className="py-2 pr-4">{ep.p95_ms}</td>
                    <td className="py-2 pr-4 text-vcamp-muted">
                      {ep.errors_4xx} / {ep.errors_5xx} / {ep.rate_limited}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
