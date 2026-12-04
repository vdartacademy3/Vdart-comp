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
  };
  traffic: {
    active_requests: number;
    total_requests: number;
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
    max_requests: number;
    window_seconds: number;
    description: string;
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
  const [editingLimits, setEditingLimits] = useState<Record<string, number>>({});

  const loadTelemetry = async () => {
    setLoading(true);
    setError(null);
    try {
      const [p, c] = await Promise.all([
        apiClient.get<PerformanceData>('/system/performance'),
        apiClient.get<ClusterStatus>('/system/cluster-status'),
      ]);
      setPerf(p);
      setCluster(c);
      setEditingLimits((prev) => {
        const next = { ...prev };
        for (const r of p.rate_limits || []) {
          if (next[r.tier] === undefined) next[r.tier] = r.max_requests;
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

  const handleUpdateLimit = async (tier: string) => {
    const val = editingLimits[tier];
    if (!val || val < 1) return;
    setError(null);
    try {
      await apiClient.put('/system/rate-limits', { tier, max_requests: Number(val) });
      setNotice(`Updated rate limit for "${tier}" to ${val} req/min.`);
      setTimeout(() => setNotice(null), 3000);
      await loadTelemetry();
    } catch (err: any) {
      setError(err.message || 'Failed to update rate limit.');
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
              Avg: {perf.latency_ms.avg} ms • Max: {perf.latency_ms.max} ms
            </div>
          </div>

          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="flex items-center justify-between text-xs text-vcamp-muted">
              <span>Errors &amp; Rate Limits</span>
              <Shield className="w-4 h-4 text-amber-600" />
            </div>
            <div className="text-2xl font-bold text-vcamp-text mt-1">{perf.traffic.error_rate_pct}%</div>
            <div className="text-[11px] text-vcamp-muted mt-0.5">
              429s: {perf.traffic.rate_limited_429} • 4xx: {perf.traffic.errors_4xx} • 5xx: {perf.traffic.errors_5xx}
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
              <span className="text-[11px] text-vcamp-muted block">DB Engine &amp; Redis RL</span>
              <span className="font-bold text-vcamp-text">
                {cluster.database_pool?.dialect || 'sqlite'} • Redis {cluster.redis_shared_rate_limit ? 'Connected' : 'In-Memory'}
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

      {/* Tiered Rate Limit Controls */}
      {perf && (
        <div className="p-5 rounded-2xl bg-white border border-vcamp-border shadow-sm space-y-3">
          <h3 className="text-sm font-bold text-vcamp-text flex items-center gap-2">
            <Cpu className="w-4 h-4 text-vcamp-primary" /> Sliding-Window Rate Limit Rules
          </h3>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-200 text-vcamp-muted">
                  <th className="py-2 pr-4">Tier</th>
                  <th className="py-2 pr-4">Description</th>
                  <th className="py-2 pr-4">Window</th>
                  <th className="py-2 pr-4">Max Requests</th>
                  <th className="py-2 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {perf.rate_limits.map((rl) => (
                  <tr key={rl.tier}>
                    <td className="py-2.5 pr-4 font-mono font-bold text-vcamp-primary">{rl.tier}</td>
                    <td className="py-2.5 pr-4 text-vcamp-muted">{rl.description}</td>
                    <td className="py-2.5 pr-4">{rl.window_seconds}s</td>
                    <td className="py-2.5 pr-4">
                      <input
                        type="number"
                        min={1}
                        max={50000}
                        value={editingLimits[rl.tier] ?? rl.max_requests}
                        onChange={(e) =>
                          setEditingLimits((prev) => ({ ...prev, [rl.tier]: Number(e.target.value) }))
                        }
                        className="w-24 px-2.5 py-1 rounded-lg border border-vcamp-border text-xs outline-none focus:border-vcamp-primary"
                      />
                    </td>
                    <td className="py-2.5 text-right">
                      <button
                        type="button"
                        onClick={() => void handleUpdateLimit(rl.tier)}
                        className="px-3 py-1 rounded-lg bg-vcamp-secondary text-vcamp-primary font-semibold hover:bg-blue-100"
                      >
                        Apply
                      </button>
                    </td>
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
