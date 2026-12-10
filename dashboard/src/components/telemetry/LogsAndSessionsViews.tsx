import React, { useEffect, useState } from 'react';
import {
  Activity,
  AlertCircle,
  CheckCircle2,
  Clock,
  Database,
  KeyRound,
  RefreshCw,
  Search,
  ServerCrash,
  ShieldAlert,
  Trash2,
} from 'lucide-react';
import {
  ApiRequestLogItem,
  EmployeeActivityLogItem,
  LogsOverviewResponse,
  ManagedSessionItem,
  RetentionStatusResponse,
  SystemErrorLogItem,
  telemetryApi,
} from '../../services/telemetryApi';

function fmtTs(iso: string | null | undefined): string {
  if (!iso) return '—';
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

const SectionLoader: React.FC = () => (
  <div className="p-8 rounded-2xl bg-white border border-vcamp-border text-center text-xs text-vcamp-muted animate-pulse">
    Loading telemetry records...
  </div>
);

const PaginationBar: React.FC<{
  total: number;
  limit: number;
  offset: number;
  onChange: (nextOffset: number) => void;
}> = ({ total, limit, offset, onChange }) => {
  const page = Math.floor(offset / limit) + 1;
  const totalPages = Math.max(1, Math.ceil(total / limit));
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 bg-slate-50 border-t border-vcamp-border text-xs text-vcamp-muted">
      <span>
        Showing {total === 0 ? 0 : offset + 1}–{Math.min(total, offset + limit)} of {total} records
      </span>
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          disabled={offset === 0}
          onClick={() => onChange(Math.max(0, offset - limit))}
          className="px-2.5 py-1 rounded-lg border border-vcamp-border bg-white disabled:opacity-40 font-semibold"
        >
          Prev
        </button>
        <span className="px-2 font-mono">
          {page} / {totalPages}
        </span>
        <button
          type="button"
          disabled={offset + limit >= total}
          onClick={() => onChange(offset + limit)}
          className="px-2.5 py-1 rounded-lg border border-vcamp-border bg-white disabled:opacity-40 font-semibold"
        >
          Next
        </button>
      </div>
    </div>
  );
};

/* ============================================================================
 * A. SYSTEM OVERVIEW
 * ============================================================================ */
export const SystemOverviewSection: React.FC<{
  onJumpToRequest: (requestId: string) => void;
}> = ({ onJumpToRequest }) => {
  const [overview, setOverview] = useState<LogsOverviewResponse | null>(null);
  const [retention, setRetention] = useState<RetentionStatusResponse | null>(null);
  const [hours, setHours] = useState(24);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [purgeMsg, setPurgeMsg] = useState<string | null>(null);

  const load = async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [ov, ret] = await Promise.all([
        telemetryApi.getOverview(hours, signal),
        telemetryApi.getRetention(signal),
      ]);
      setOverview(ov);
      setRetention(ret);
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        setError(err?.message || 'Failed to load logging system overview.');
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const ac = new AbortController();
    void load(ac.signal);
    return () => ac.abort();
  }, [hours]);

  const handleDryRunPurge = async () => {
    setPurgeMsg(null);
    try {
      const res = await telemetryApi.purgeLogs({ dry_run: true });
      const w = res.would_delete || {};
      setPurgeMsg(
        `Retention dry-run: ${w.api_request_logs || 0} request logs, ${w.employee_activity_logs || 0} activity logs, ${w.system_error_logs || 0} resolved errors, ${w.expired_sessions || 0} expired sessions eligible for cleanup.`
      );
    } catch (err: any) {
      setError(err?.message || 'Failed to inspect retention.');
    }
  };

  if (loading && !overview) return <SectionLoader />;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <select
            value={hours}
            onChange={(e) => setHours(Number(e.target.value))}
            className="px-3 py-1.5 rounded-xl border border-vcamp-border bg-white text-xs font-semibold"
          >
            <option value={1}>Last 1 Hour</option>
            <option value={24}>Last 24 Hours</option>
            <option value={168}>Last 7 Days</option>
          </select>
          <button
            type="button"
            onClick={() => void load()}
            className="px-3 py-1.5 rounded-xl border border-vcamp-border bg-white text-xs font-semibold flex items-center gap-1.5 hover:bg-slate-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
          </button>
        </div>

        <button
          type="button"
          onClick={() => void handleDryRunPurge()}
          className="px-3 py-1.5 rounded-xl border border-vcamp-border bg-white text-xs font-semibold flex items-center gap-1.5 hover:bg-slate-50"
        >
          <Trash2 className="w-3.5 h-3.5 text-vcamp-muted" /> Check Retention Cleanup
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-vcamp-error text-xs flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {purgeMsg && (
        <div className="p-3 rounded-xl bg-blue-50 border border-blue-200 text-vcamp-text text-xs">
          {purgeMsg}
        </div>
      )}

      {overview && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-6 gap-3">
            <div className="p-3.5 rounded-xl bg-white border border-vcamp-border">
              <div className="text-[11px] text-vcamp-muted">Total Requests</div>
              <div className="text-xl font-bold text-vcamp-text mt-0.5">{overview.summary.total_requests}</div>
            </div>
            <div className="p-3.5 rounded-xl bg-white border border-vcamp-border">
              <div className="text-[11px] text-vcamp-muted">Successful</div>
              <div className="text-xl font-bold text-emerald-600 mt-0.5">{overview.summary.successful_requests}</div>
            </div>
            <div className="p-3.5 rounded-xl bg-white border border-vcamp-border">
              <div className="text-[11px] text-vcamp-muted">Failed (4xx/5xx)</div>
              <div className="text-xl font-bold text-rose-600 mt-0.5">{overview.summary.failed_requests}</div>
            </div>
            <div className="p-3.5 rounded-xl bg-white border border-vcamp-border">
              <div className="text-[11px] text-vcamp-muted">Avg / p95 Latency</div>
              <div className="text-lg font-bold text-vcamp-primary mt-0.5">
                {overview.summary.avg_response_time_ms} / {overview.summary.p95_response_time_ms} ms
              </div>
            </div>
            <div className="p-3.5 rounded-xl bg-white border border-vcamp-border">
              <div className="text-[11px] text-vcamp-muted">Active Sessions</div>
              <div className="text-xl font-bold text-vcamp-primary mt-0.5">{overview.summary.active_sessions}</div>
            </div>
            <div className="p-3.5 rounded-xl bg-white border border-vcamp-border">
              <div className="text-[11px] text-vcamp-muted">Open Errors</div>
              <div className="text-xl font-bold text-amber-600 mt-0.5">{overview.summary.open_errors}</div>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
            <div className="p-4 rounded-2xl bg-white border border-vcamp-border space-y-2">
              <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
                <Activity className="w-4 h-4 text-vcamp-primary" /> Client Sources ({overview.window_hours}h)
              </div>
              {Object.keys(overview.client_breakdown).length === 0 ? (
                <div className="text-xs text-vcamp-muted py-3">No client traffic in selected window.</div>
              ) : (
                <div className="space-y-1.5 text-xs">
                  {Object.entries(overview.client_breakdown).map(([client, count]) => (
                    <div key={client} className="flex items-center justify-between py-1 border-b border-slate-100 last:border-0">
                      <span className="font-semibold uppercase text-[11px]">{client}</span>
                      <span className="font-mono font-bold text-vcamp-primary">{count}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="p-4 rounded-2xl bg-white border border-vcamp-border space-y-2">
              <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
                <Clock className="w-4 h-4 text-vcamp-primary" /> Top Active Modules
              </div>
              {overview.top_modules.length === 0 ? (
                <div className="text-xs text-vcamp-muted py-3">No module calls recorded yet.</div>
              ) : (
                <div className="space-y-1.5 text-xs">
                  {overview.top_modules.slice(0, 6).map((m) => (
                    <div key={m.module} className="flex items-center justify-between py-1 border-b border-slate-100 last:border-0">
                      <span className="font-medium text-vcamp-text">{m.module}</span>
                      <span className="font-mono text-vcamp-muted">{m.requests} reqs</span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="p-4 rounded-2xl bg-white border border-vcamp-border space-y-2">
              <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
                <Database className="w-4 h-4 text-vcamp-primary" /> Persistent Storage &amp; Retention
              </div>
              {retention ? (
                <div className="space-y-1.5 text-xs">
                  <div className="flex justify-between py-0.5">
                    <span className="text-vcamp-muted">API Request Logs ({retention.policy.request_logs_days}d):</span>
                    <span className="font-mono font-semibold">{retention.counts.api_request_logs}</span>
                  </div>
                  <div className="flex justify-between py-0.5">
                    <span className="text-vcamp-muted">Activity Logs ({retention.policy.activity_logs_days}d):</span>
                    <span className="font-mono font-semibold">{retention.counts.employee_activity_logs}</span>
                  </div>
                  <div className="flex justify-between py-0.5">
                    <span className="text-vcamp-muted">System Errors ({retention.policy.error_logs_days}d):</span>
                    <span className="font-mono font-semibold">{retention.counts.system_error_logs}</span>
                  </div>
                  <div className="flex justify-between py-0.5">
                    <span className="text-vcamp-muted">Stored Sessions (max {retention.policy.max_concurrent_sessions_per_user}/user):</span>
                    <span className="font-mono font-semibold">{retention.counts.employee_sessions}</span>
                  </div>
                </div>
              ) : null}
            </div>
          </div>

          <div className="bg-white border border-vcamp-border rounded-2xl overflow-hidden">
            <div className="px-4 py-3 border-b border-vcamp-border flex items-center justify-between">
              <span className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
                <ServerCrash className="w-4 h-4 text-rose-600" /> Recent System Errors
              </span>
              <span className="text-[11px] text-vcamp-muted">Click a Request ID to trace</span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 border-b border-vcamp-border text-vcamp-muted">
                  <tr>
                    <th className="py-2 px-3">Request ID</th>
                    <th className="py-2 px-3">Category</th>
                    <th className="py-2 px-3">Module / Endpoint</th>
                    <th className="py-2 px-3">Message</th>
                    <th className="py-2 px-3">Status</th>
                    <th className="py-2 px-3">Timestamp</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {overview.recent_errors.map((err) => (
                    <tr key={err.id} className="hover:bg-slate-50/70">
                      <td className="py-2 px-3 font-mono text-[11px]">
                        {err.request_id ? (
                          <button
                            type="button"
                            onClick={() => onJumpToRequest(err.request_id!)}
                            className="text-vcamp-primary hover:underline font-semibold"
                          >
                            {err.request_id}
                          </button>
                        ) : (
                          '—'
                        )}
                      </td>
                      <td className="py-2 px-3 font-semibold text-rose-700">{err.error_category}</td>
                      <td className="py-2 px-3 font-mono text-[11px] text-vcamp-muted">
                        {err.module_name} • {err.endpoint || '—'}
                      </td>
                      <td className="py-2 px-3 max-w-[260px] truncate" title={err.error_message}>
                        {err.error_message}
                      </td>
                      <td className="py-2 px-3 uppercase text-[10px] font-bold">{err.status}</td>
                      <td className="py-2 px-3 text-[11px] text-vcamp-muted">{fmtTs(err.created_at)}</td>
                    </tr>
                  ))}
                  {overview.recent_errors.length === 0 && (
                    <tr>
                      <td colSpan={6} className="py-6 text-center text-vcamp-muted">
                        No recent errors captured.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
};

/* ============================================================================
 * B. API REQUEST LOGS
 * ============================================================================ */
export const ApiRequestLogsSection: React.FC<{
  initialRequestId?: string;
}> = ({ initialRequestId }) => {
  const [items, setItems] = useState<ApiRequestLogItem[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const limit = 25;
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [search, setSearch] = useState(initialRequestId || '');
  const [moduleFilter, setModuleFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [clientFilter, setClientFilter] = useState('all');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [sortOrder, setSortOrder] = useState<'desc' | 'asc'>('desc');

  useEffect(() => {
    if (initialRequestId) {
      setSearch(initialRequestId);
      setOffset(0);
    }
  }, [initialRequestId]);

  const load = async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const res = await telemetryApi.getRequestLogs(
        {
          search,
          module: moduleFilter,
          status: statusFilter,
          client_type: clientFilter,
          date_from: dateFrom,
          date_to: dateTo,
          sort_order: sortOrder,
          limit,
          offset,
        },
        signal
      );
      setItems(res.items);
      setTotal(res.total);
    } catch (err: any) {
      if (err?.name !== 'AbortError') setError(err?.message || 'Failed to load API request logs.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const ac = new AbortController();
    void load(ac.signal);
    return () => ac.abort();
  }, [moduleFilter, statusFilter, clientFilter, dateFrom, dateTo, sortOrder, offset]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 bg-white p-3.5 rounded-2xl border border-vcamp-border">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-4 h-4 text-vcamp-muted absolute left-3 top-2.5" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && (setOffset(0), void load())}
            placeholder="Search Request ID, endpoint, IP, error category..."
            className="w-full pl-9 pr-3 py-2 rounded-xl border border-vcamp-border text-xs outline-none focus:border-vcamp-primary"
          />
        </div>
        <select
          value={moduleFilter}
          onChange={(e) => {
            setModuleFilter(e.target.value);
            setOffset(0);
          }}
          className="px-2.5 py-2 rounded-xl border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Modules</option>
          <option value="auth">auth</option>
          <option value="ai_console">ai_console</option>
          <option value="attendance">attendance</option>
          <option value="employees">employees</option>
          <option value="hr">hr</option>
          <option value="sessions">sessions</option>
          <option value="logs">logs</option>
          <option value="system">system</option>
        </select>
        <select
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value);
            setOffset(0);
          }}
          className="px-2.5 py-2 rounded-xl border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Statuses</option>
          <option value="success">Success (2xx/3xx)</option>
          <option value="client_error">Client Error (4xx)</option>
          <option value="server_error">Server Error (5xx)</option>
          <option value="rate_limited">Rate Limited (429)</option>
        </select>
        <select
          value={clientFilter}
          onChange={(e) => {
            setClientFilter(e.target.value);
            setOffset(0);
          }}
          className="px-2.5 py-2 rounded-xl border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Clients</option>
          <option value="dashboard">dashboard</option>
          <option value="desktop">desktop</option>
          <option value="api">api</option>
        </select>
        <input
          type="date"
          value={dateFrom}
          onChange={(e) => {
            setDateFrom(e.target.value);
            setOffset(0);
          }}
          className="px-2 py-1.5 rounded-xl border border-vcamp-border text-xs bg-white"
          title="From Date"
        />
        <input
          type="date"
          value={dateTo}
          onChange={(e) => {
            setDateTo(e.target.value);
            setOffset(0);
          }}
          className="px-2 py-1.5 rounded-xl border border-vcamp-border text-xs bg-white"
          title="To Date"
        />
        <button
          type="button"
          onClick={() => setSortOrder((s) => (s === 'desc' ? 'asc' : 'desc'))}
          className="px-2.5 py-2 rounded-xl border border-vcamp-border text-xs bg-white font-semibold"
        >
          {sortOrder === 'desc' ? 'Newest' : 'Oldest'}
        </button>
        <button
          type="button"
          onClick={() => {
            setOffset(0);
            void load();
          }}
          className="px-3.5 py-2 rounded-xl bg-vcamp-primary text-white text-xs font-semibold"
        >
          Search
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-vcamp-error text-xs">{error}</div>
      )}

      <div className="bg-white border border-vcamp-border rounded-2xl overflow-hidden shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 border-b border-vcamp-border text-vcamp-muted">
              <tr>
                <th className="py-2.5 px-3">Request ID</th>
                <th className="py-2.5 px-3">Method &amp; Endpoint</th>
                <th className="py-2.5 px-3">Module</th>
                <th className="py-2.5 px-3">Client / User</th>
                <th className="py-2.5 px-3">Status</th>
                <th className="py-2.5 px-3">Duration</th>
                <th className="py-2.5 px-3">Timestamp</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((r) => (
                <tr key={r.id} className="hover:bg-slate-50/70">
                  <td className="py-2 px-3 font-mono text-[11px] font-semibold text-vcamp-primary">{r.request_id}</td>
                  <td className="py-2 px-3 font-mono text-[11px]">
                    <span className="font-bold mr-1.5">{r.http_method}</span>
                    <span className="text-vcamp-text">{r.endpoint}</span>
                  </td>
                  <td className="py-2 px-3 text-[11px]">{r.module_name}</td>
                  <td className="py-2 px-3 text-[11px]">
                    <span className="px-1.5 py-0.5 rounded bg-slate-100 font-semibold uppercase text-[10px] mr-1">
                      {r.client_type}
                    </span>
                    <span className="text-vcamp-muted">{r.username || (r.user_id ? `#${r.user_id}` : 'anon')}</span>
                  </td>
                  <td className="py-2 px-3">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                        r.status_code >= 500
                          ? 'bg-rose-50 text-rose-700 border border-rose-200'
                          : r.status_code >= 400
                          ? 'bg-amber-50 text-amber-700 border border-amber-200'
                          : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                      }`}
                    >
                      {r.status_code}
                    </span>
                  </td>
                  <td className="py-2 px-3 font-mono text-[11px]">{r.duration_ms} ms</td>
                  <td className="py-2 px-3 text-[11px] text-vcamp-muted">{fmtTs(r.request_timestamp)}</td>
                </tr>
              ))}
              {!loading && items.length === 0 && (
                <tr>
                  <td colSpan={7} className="py-8 text-center text-vcamp-muted">
                    No matching API request logs found.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <PaginationBar total={total} limit={limit} offset={offset} onChange={setOffset} />
      </div>
    </div>
  );
};

/* ============================================================================
 * C. EMPLOYEE ACTIVITY
 * ============================================================================ */
export const EmployeeActivitySection: React.FC = () => {
  const [items, setItems] = useState<EmployeeActivityLogItem[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const limit = 25;
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [category, setCategory] = useState('all');
  const [actionStatus, setActionStatus] = useState('all');
  const [search, setSearch] = useState('');

  const load = async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const res = await telemetryApi.getActivityLogs(
        { activity_category: category, action_status: actionStatus, search, limit, offset },
        signal
      );
      setItems(res.items);
      setTotal(res.total);
    } catch (err: any) {
      if (err?.name !== 'AbortError') setError(err?.message || 'Failed to load employee activity logs.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const ac = new AbortController();
    void load(ac.signal);
    return () => ac.abort();
  }, [category, actionStatus, offset]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 bg-white p-3.5 rounded-2xl border border-vcamp-border">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-4 h-4 text-vcamp-muted absolute left-3 top-2.5" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && (setOffset(0), void load())}
            placeholder="Search activity type, module, request ID, summary..."
            className="w-full pl-9 pr-3 py-2 rounded-xl border border-vcamp-border text-xs outline-none focus:border-vcamp-primary"
          />
        </div>
        <select
          value={category}
          onChange={(e) => {
            setCategory(e.target.value);
            setOffset(0);
          }}
          className="px-3 py-2 rounded-xl border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Categories</option>
          <option value="auth">auth</option>
          <option value="ai_console">ai_console</option>
          <option value="attendance">attendance</option>
          <option value="dashboard">dashboard</option>
          <option value="profile">profile</option>
          <option value="admin">admin</option>
          <option value="security">security</option>
        </select>
        <select
          value={actionStatus}
          onChange={(e) => {
            setActionStatus(e.target.value);
            setOffset(0);
          }}
          className="px-3 py-2 rounded-xl border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Outcomes</option>
          <option value="success">Success</option>
          <option value="failed">Failed</option>
          <option value="denied">Denied (RBAC)</option>
        </select>
        <button
          type="button"
          onClick={() => {
            setOffset(0);
            void load();
          }}
          className="px-3.5 py-2 rounded-xl bg-vcamp-primary text-white text-xs font-semibold"
        >
          Search
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-vcamp-error text-xs">{error}</div>
      )}

      <div className="bg-white border border-vcamp-border rounded-2xl overflow-hidden shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 border-b border-vcamp-border text-vcamp-muted">
              <tr>
                <th className="py-2.5 px-3">Employee / Role</th>
                <th className="py-2.5 px-3">Activity</th>
                <th className="py-2.5 px-3">Module &amp; Source</th>
                <th className="py-2.5 px-3">Request ID</th>
                <th className="py-2.5 px-3">Outcome</th>
                <th className="py-2.5 px-3">Timestamp</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((a) => (
                <tr key={a.id} className="hover:bg-slate-50/70">
                  <td className="py-2 px-3">
                    <div className="font-semibold text-vcamp-text">
                      {a.email || a.username || (a.user_id ? `User #${a.user_id}` : 'Anonymous')}
                    </div>
                    <div className="text-[10px] text-vcamp-muted">
                      {a.user_role || '—'} {a.employee_code ? `• ${a.employee_code}` : ''}
                    </div>
                  </td>
                  <td className="py-2 px-3">
                    <div className="font-semibold text-vcamp-text">{a.activity_type}</div>
                    {a.summary && <div className="text-[10px] text-vcamp-muted truncate max-w-[260px]">{a.summary}</div>}
                  </td>
                  <td className="py-2 px-3 text-[11px]">
                    <span className="font-medium">{a.module_name}</span>
                    <span className="ml-1.5 px-1.5 py-0.5 rounded bg-slate-100 text-[10px] uppercase">{a.source_app}</span>
                  </td>
                  <td className="py-2 px-3 font-mono text-[11px] text-vcamp-muted">{a.request_id || '—'}</td>
                  <td className="py-2 px-3">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${
                        a.action_status === 'denied' || a.action_status === 'failed'
                          ? 'bg-rose-50 text-rose-700 border border-rose-200'
                          : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                      }`}
                    >
                      {a.action_status}
                    </span>
                  </td>
                  <td className="py-2 px-3 text-[11px] text-vcamp-muted">{fmtTs(a.created_at)}</td>
                </tr>
              ))}
              {!loading && items.length === 0 && (
                <tr>
                  <td colSpan={6} className="py-8 text-center text-vcamp-muted">
                    No activity events recorded for the current filter.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <PaginationBar total={total} limit={limit} offset={offset} onChange={setOffset} />
      </div>
    </div>
  );
};

/* ============================================================================
 * D. SESSION MANAGEMENT
 * ============================================================================ */
export const SessionManagementSection: React.FC = () => {
  const [items, setItems] = useState<ManagedSessionItem[]>([]);
  const [summary, setSummary] = useState<Record<string, number>>({});
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const limit = 25;
  const [statusFilter, setStatusFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const res = await telemetryApi.getSessions({ status: statusFilter, search, limit, offset }, signal);
      setItems(res.items);
      setTotal(res.total);
      setSummary(res.summary || {});
    } catch (err: any) {
      if (err?.name !== 'AbortError') setError(err?.message || 'Failed to load user sessions.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const ac = new AbortController();
    void load(ac.signal);
    return () => ac.abort();
  }, [statusFilter, offset]);

  const handleRevoke = async (sessionUuid: string | null) => {
    if (!sessionUuid) return;
    setError(null);
    setNotice(null);
    try {
      await telemetryApi.revokeSession(sessionUuid, 'admin_revoked');
      setNotice(`Session ${sessionUuid.slice(0, 12)}... revoked.`);
      await load();
    } catch (err: any) {
      setError(err?.message || 'Failed to revoke session.');
    }
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-3 gap-3">
        <div className="p-3.5 rounded-xl bg-white border border-vcamp-border">
          <div className="text-xs text-vcamp-muted">Active Sessions</div>
          <div className="text-xl font-bold text-emerald-600 mt-0.5">{summary.active ?? 0}</div>
        </div>
        <div className="p-3.5 rounded-xl bg-white border border-vcamp-border">
          <div className="text-xs text-vcamp-muted">Revoked Sessions</div>
          <div className="text-xl font-bold text-rose-600 mt-0.5">{summary.revoked ?? 0}</div>
        </div>
        <div className="p-3.5 rounded-xl bg-white border border-vcamp-border">
          <div className="text-xs text-vcamp-muted">Expired Sessions</div>
          <div className="text-xl font-bold text-vcamp-muted mt-0.5">{summary.expired ?? 0}</div>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 bg-white p-3.5 rounded-2xl border border-vcamp-border">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-4 h-4 text-vcamp-muted absolute left-3 top-2.5" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && (setOffset(0), void load())}
            placeholder="Search session UUID, email, employee code, IP..."
            className="w-full pl-9 pr-3 py-2 rounded-xl border border-vcamp-border text-xs outline-none focus:border-vcamp-primary"
          />
        </div>
        <select
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value);
            setOffset(0);
          }}
          className="px-3 py-2 rounded-xl border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Session States</option>
          <option value="active">Active</option>
          <option value="revoked">Revoked</option>
          <option value="expired">Expired</option>
        </select>
        <button
          type="button"
          onClick={() => {
            setOffset(0);
            void load();
          }}
          className="px-3.5 py-2 rounded-xl bg-vcamp-primary text-white text-xs font-semibold"
        >
          Search
        </button>
      </div>

      {notice && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-700 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 shrink-0" />
          <span>{notice}</span>
        </div>
      )}
      {error && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-vcamp-error text-xs">{error}</div>
      )}

      <div className="bg-white border border-vcamp-border rounded-2xl overflow-hidden shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 border-b border-vcamp-border text-vcamp-muted">
              <tr>
                <th className="py-2.5 px-3">User / Session</th>
                <th className="py-2.5 px-3">Client &amp; IP</th>
                <th className="py-2.5 px-3">Created</th>
                <th className="py-2.5 px-3">Last Activity</th>
                <th className="py-2.5 px-3">Expires</th>
                <th className="py-2.5 px-3">Status</th>
                <th className="py-2.5 px-3">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((s) => (
                <tr key={s.id} className="hover:bg-slate-50/70">
                  <td className="py-2 px-3">
                    <div className="font-semibold text-vcamp-text">{s.email || s.username || `#${s.employee_id}`}</div>
                    <div className="font-mono text-[10px] text-vcamp-muted">
                      {s.session_uuid ? `${s.session_uuid.slice(0, 14)}...` : '—'} • {s.role || '—'}
                    </div>
                  </td>
                  <td className="py-2 px-3 text-[11px]">
                    <div className="font-mono">{s.ip_address || '127.0.0.1'}</div>
                    <div className="text-[10px] text-vcamp-muted truncate max-w-[170px]">{s.device_info || '—'}</div>
                  </td>
                  <td className="py-2 px-3 text-[11px] text-vcamp-muted">{fmtTs(s.created_at)}</td>
                  <td className="py-2 px-3 text-[11px] text-vcamp-muted">{fmtTs(s.last_seen_at)}</td>
                  <td className="py-2 px-3 text-[11px] text-vcamp-muted">{fmtTs(s.expires_at)}</td>
                  <td className="py-2 px-3">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                        s.status === 'active'
                          ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                          : s.status === 'revoked'
                          ? 'bg-rose-50 text-rose-700 border border-rose-200'
                          : 'bg-slate-100 text-slate-600 border border-slate-200'
                      }`}
                    >
                      {s.status}
                    </span>
                    {s.logout_reason && (
                      <div className="text-[10px] text-vcamp-muted mt-0.5">{s.logout_reason}</div>
                    )}
                  </td>
                  <td className="py-2 px-3">
                    {s.status === 'active' && s.session_uuid ? (
                      <button
                        type="button"
                        onClick={() => void handleRevoke(s.session_uuid)}
                        className="px-2.5 py-1 rounded-lg bg-rose-50 hover:bg-rose-100 text-rose-700 border border-rose-200 text-[11px] font-semibold flex items-center gap-1"
                      >
                        <KeyRound className="w-3 h-3" /> Revoke
                      </button>
                    ) : (
                      <span className="text-[11px] text-vcamp-muted">—</span>
                    )}
                  </td>
                </tr>
              ))}
              {!loading && items.length === 0 && (
                <tr>
                  <td colSpan={7} className="py-8 text-center text-vcamp-muted">
                    No sessions found.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <PaginationBar total={total} limit={limit} offset={offset} onChange={setOffset} />
      </div>
    </div>
  );
};

/* ============================================================================
 * E. ERROR MONITORING
 * ============================================================================ */
export const ErrorMonitoringSection: React.FC<{
  onJumpToRequest: (requestId: string) => void;
}> = ({ onJumpToRequest }) => {
  const [items, setItems] = useState<SystemErrorLogItem[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const limit = 25;
  const [statusFilter, setStatusFilter] = useState('all');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const res = await telemetryApi.getErrorLogs(
        { status: statusFilter, error_category: categoryFilter, search, limit, offset },
        signal
      );
      setItems(res.items);
      setTotal(res.total);
    } catch (err: any) {
      if (err?.name !== 'AbortError') setError(err?.message || 'Failed to load system errors.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const ac = new AbortController();
    void load(ac.signal);
    return () => ac.abort();
  }, [statusFilter, categoryFilter, offset]);

  const handleStatusChange = async (errorId: number, status: 'open' | 'acknowledged' | 'resolved') => {
    try {
      await telemetryApi.updateErrorStatus(errorId, status);
      await load();
    } catch (err: any) {
      setError(err?.message || 'Failed to update error status.');
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 bg-white p-3.5 rounded-2xl border border-vcamp-border">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-4 h-4 text-vcamp-muted absolute left-3 top-2.5" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && (setOffset(0), void load())}
            placeholder="Search error message, endpoint, request ID..."
            className="w-full pl-9 pr-3 py-2 rounded-xl border border-vcamp-border text-xs outline-none focus:border-vcamp-primary"
          />
        </div>
        <select
          value={categoryFilter}
          onChange={(e) => {
            setCategoryFilter(e.target.value);
            setOffset(0);
          }}
          className="px-3 py-2 rounded-xl border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Categories</option>
          <option value="authentication_error">authentication_error</option>
          <option value="authorization_error">authorization_error</option>
          <option value="validation_error">validation_error</option>
          <option value="rate_limit_exceeded">rate_limit_exceeded</option>
          <option value="not_found">not_found</option>
          <option value="ai_runtime_error">ai_runtime_error</option>
          <option value="database_error">database_error</option>
          <option value="unhandled_exception">unhandled_exception</option>
          <option value="server_error">server_error</option>
        </select>
        <select
          value={statusFilter}
          onChange={(e) => {
            setStatusFilter(e.target.value);
            setOffset(0);
          }}
          className="px-3 py-2 rounded-xl border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Statuses</option>
          <option value="open">Open</option>
          <option value="acknowledged">Acknowledged</option>
          <option value="resolved">Resolved</option>
        </select>
        <button
          type="button"
          onClick={() => {
            setOffset(0);
            void load();
          }}
          className="px-3.5 py-2 rounded-xl bg-vcamp-primary text-white text-xs font-semibold"
        >
          Search
        </button>
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-vcamp-error text-xs">{error}</div>
      )}

      <div className="bg-white border border-vcamp-border rounded-2xl overflow-hidden shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 border-b border-vcamp-border text-vcamp-muted">
              <tr>
                <th className="py-2.5 px-3">Category &amp; HTTP</th>
                <th className="py-2.5 px-3">Request ID</th>
                <th className="py-2.5 px-3">Module &amp; Endpoint</th>
                <th className="py-2.5 px-3">Sanitized Error Message</th>
                <th className="py-2.5 px-3">Timestamp</th>
                <th className="py-2.5 px-3">Status</th>
                <th className="py-2.5 px-3">Workflow</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((e) => (
                <tr key={e.id} className="hover:bg-slate-50/70">
                  <td className="py-2 px-3">
                    <span className="inline-flex items-center gap-1 font-bold text-rose-700">
                      <ShieldAlert className="w-3.5 h-3.5" /> {e.error_category}
                    </span>
                    <div className="text-[10px] font-mono text-vcamp-muted">HTTP {e.http_status}</div>
                  </td>
                  <td className="py-2 px-3 font-mono text-[11px]">
                    {e.request_id ? (
                      <button
                        type="button"
                        onClick={() => onJumpToRequest(e.request_id!)}
                        className="text-vcamp-primary hover:underline font-semibold"
                      >
                        {e.request_id}
                      </button>
                    ) : (
                      '—'
                    )}
                  </td>
                  <td className="py-2 px-3 text-[11px]">
                    <div className="font-semibold">{e.module_name}</div>
                    <div className="font-mono text-[10px] text-vcamp-muted">{e.endpoint || '—'}</div>
                  </td>
                  <td className="py-2 px-3 max-w-[260px] truncate" title={e.error_message}>
                    {e.error_message}
                  </td>
                  <td className="py-2 px-3 text-[11px] text-vcamp-muted">{fmtTs(e.created_at)}</td>
                  <td className="py-2 px-3">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${
                        e.status === 'resolved'
                          ? 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                          : e.status === 'acknowledged'
                          ? 'bg-blue-50 text-blue-700 border border-blue-200'
                          : 'bg-rose-50 text-rose-700 border border-rose-200'
                      }`}
                    >
                      {e.status}
                    </span>
                  </td>
                  <td className="py-2 px-3 space-x-1 whitespace-nowrap">
                    {e.status === 'open' && (
                      <button
                        type="button"
                        onClick={() => void handleStatusChange(e.id, 'acknowledged')}
                        className="px-2 py-1 rounded bg-blue-50 text-blue-700 border border-blue-200 text-[10px] font-semibold"
                      >
                        Ack
                      </button>
                    )}
                    {e.status !== 'resolved' && (
                      <button
                        type="button"
                        onClick={() => void handleStatusChange(e.id, 'resolved')}
                        className="px-2 py-1 rounded bg-emerald-50 text-emerald-700 border border-emerald-200 text-[10px] font-semibold"
                      >
                        Resolve
                      </button>
                    )}
                  </td>
                </tr>
              ))}
              {!loading && items.length === 0 && (
                <tr>
                  <td colSpan={7} className="py-8 text-center text-vcamp-muted">
                    No matching system errors recorded.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <PaginationBar total={total} limit={limit} offset={offset} onChange={setOffset} />
      </div>
    </div>
  );
};
