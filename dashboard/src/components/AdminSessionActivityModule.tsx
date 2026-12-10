import React, { Suspense, lazy, useEffect, useState } from 'react';
import { apiClient } from '../services/apiClient';
import {
  Activity,
  AlertCircle,
  BarChart3,
  Download,
  FileSearch,
  Info,
  KeyRound,
  RefreshCw,
  Search,
  ServerCrash,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react';

const SystemOverviewSection = lazy(() =>
  import('./telemetry/LogsAndSessionsViews').then((m) => ({ default: m.SystemOverviewSection }))
);
const ApiRequestLogsSection = lazy(() =>
  import('./telemetry/LogsAndSessionsViews').then((m) => ({ default: m.ApiRequestLogsSection }))
);
const EmployeeActivitySection = lazy(() =>
  import('./telemetry/LogsAndSessionsViews').then((m) => ({ default: m.EmployeeActivitySection }))
);
const SessionManagementSection = lazy(() =>
  import('./telemetry/LogsAndSessionsViews').then((m) => ({ default: m.SessionManagementSection }))
);
const ErrorMonitoringSection = lazy(() =>
  import('./telemetry/LogsAndSessionsViews').then((m) => ({ default: m.ErrorMonitoringSection }))
);

interface SessionActivityItem {
  id: number;
  session_uuid: string | null;
  employee_id: number | null;
  employee_code: string | null;
  email: string | null;
  username: string | null;
  role: string | null;
  event_type: string;
  status: string;
  failure_reason: string | null;
  ip_address: string | null;
  user_agent: string | null;
  device_info: string | null;
  auth_method: string;
  login_timestamp: string | null;
  logout_timestamp: string | null;
  duration_seconds: number | null;
  created_at: string | null;
}

interface SessionActivitiesResponse {
  capture_boundary: {
    telemetry_scope: string;
    packet_capture_enabled: boolean;
    captured_fields: string[];
    excluded_from_capture: string[];
    distinction_note: string;
  };
  summary: {
    total_matching_events: number;
    active_sessions: number;
    logins_last_24h: number;
    failed_logins_last_24h: number;
    avg_session_duration_seconds: number;
  };
  items: SessionActivityItem[];
}

function formatTs(iso: string | null): string {
  if (!iso) return '—';
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

function formatDuration(sec: number | null): string {
  if (sec === null || sec === undefined) return '—';
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}m ${s}s`;
}

export const AdminSessionActivityModule: React.FC = () => {
  const [subTab, setSubTab] = useState<'overview' | 'requests' | 'activity' | 'sessions' | 'errors' | 'auth-history'>('overview');
  const [traceRequestId, setTraceRequestId] = useState<string>('');
  const [data, setData] = useState<SessionActivitiesResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [eventFilter, setEventFilter] = useState('all');
  const [roleFilter, setRoleFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [search, setSearch] = useState('');

  const loadActivities = async () => {
    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams();
      if (eventFilter !== 'all') params.set('event_type', eventFilter);
      if (roleFilter !== 'all') params.set('role', roleFilter);
      if (statusFilter !== 'all') params.set('status', statusFilter);
      if (search.trim()) params.set('search', search.trim());
      params.set('limit', '100');

      const res = await apiClient.get<SessionActivitiesResponse>(
        `/system/session-activities?${params.toString()}`
      );
      setData(res);
    } catch (err: any) {
      setError(err.message || 'Failed to load structured session activity logs.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (subTab === 'auth-history') {
      void loadActivities();
    }
  }, [subTab, eventFilter, roleFilter, statusFilter]);

  const handleExportCsv = async () => {
    try {
      const token = apiClient.getToken();
      const url = `${apiClient.getBaseUrl()}/system/session-activities/export`;
      const resp = await fetch(url, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!resp.ok) throw new Error('Export failed');
      const blob = await resp.blob();
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = 'vcamp_session_activity_logs.csv';
      link.click();
    } catch (err: any) {
      setError(err.message || 'CSV export failed.');
    }
  };

  const handleJumpToRequest = (reqId: string) => {
    setTraceRequestId(reqId);
    setSubTab('requests');
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-vcamp-text flex items-center gap-2">
            <ShieldCheck className="w-5 h-5 text-vcamp-primary" /> Packet Data, Centralized Logging &amp; Session Management
          </h2>
          <p className="text-xs text-vcamp-muted">
            Correlated request tracing, employee activity logs, active session lifecycle management &amp; error monitoring.
          </p>
        </div>

        {subTab === 'auth-history' && (
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleExportCsv}
              className="px-3.5 py-2 rounded-xl bg-white border border-vcamp-border hover:bg-slate-50 text-xs font-semibold flex items-center gap-1.5"
            >
              <Download className="w-4 h-4 text-vcamp-primary" /> Export CSV
            </button>
            <button
              type="button"
              onClick={() => void loadActivities()}
              disabled={loading}
              className="p-2 rounded-xl bg-white border border-vcamp-border hover:bg-slate-50 text-vcamp-muted"
              title="Refresh Logs"
            >
              <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
            </button>
          </div>
        )}
      </div>

      {/* Unified Sub-Tab Bar */}
      <div className="flex flex-wrap items-center gap-1.5 bg-white p-1.5 rounded-2xl border border-vcamp-border">
        {[
          { id: 'overview', label: 'System Overview', icon: BarChart3 },
          { id: 'requests', label: 'API Request Logs', icon: FileSearch },
          { id: 'activity', label: 'Employee Activity', icon: Activity },
          { id: 'sessions', label: 'Session Management', icon: KeyRound },
          { id: 'errors', label: 'Error Monitoring', icon: ServerCrash },
          { id: 'auth-history', label: 'Auth Telemetry & Boundary', icon: ShieldCheck },
        ].map((tab) => {
          const Icon = tab.icon;
          const active = subTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              onClick={() => setSubTab(tab.id as any)}
              className={`px-3 py-2 rounded-xl text-xs font-semibold flex items-center gap-1.5 transition-all ${
                active
                  ? 'bg-vcamp-primary text-white shadow-sm'
                  : 'text-vcamp-muted hover:text-vcamp-text hover:bg-slate-50'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              <span>{tab.label}</span>
            </button>
          );
        })}
      </div>

      <Suspense
        fallback={
          <div className="p-8 rounded-2xl bg-white border border-vcamp-border text-center text-xs text-vcamp-muted animate-pulse">
            Loading monitoring view...
          </div>
        }
      >
        {subTab === 'overview' && <SystemOverviewSection onJumpToRequest={handleJumpToRequest} />}
        {subTab === 'requests' && <ApiRequestLogsSection initialRequestId={traceRequestId} />}
        {subTab === 'activity' && <EmployeeActivitySection />}
        {subTab === 'sessions' && <SessionManagementSection />}
        {subTab === 'errors' && <ErrorMonitoringSection onJumpToRequest={handleJumpToRequest} />}
      </Suspense>

      {subTab === 'auth-history' && (
        <div className="space-y-6">

      {/* Packet Capture Distinction Banner */}
      {data?.capture_boundary && (
        <div
          className="p-4 rounded-2xl bg-[#EAF3FF] border border-blue-200 space-y-2 text-xs"
          data-testid="packet-capture-boundary-banner"
        >
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <span className="font-bold text-[#172B4D] flex items-center gap-2">
              <Info className="w-4 h-4 text-vcamp-primary shrink-0" />
              Telemetry Boundary: Application Session Activity vs. Network Packet Capture
            </span>
            <span className="px-2.5 py-0.5 rounded-full bg-white border border-blue-200 text-vcamp-primary font-bold text-[10px]">
              Packet Capture (PCAP): {data.capture_boundary.packet_capture_enabled ? 'ENABLED' : 'DISABLED'}
            </span>
          </div>
          <p className="text-[#172B4D] leading-relaxed">{data.capture_boundary.distinction_note}</p>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1 text-[11px]">
            <div className="p-2.5 rounded-xl bg-white/80 border border-blue-100">
              <div className="font-bold text-emerald-700 mb-1">Captured (Application Activity Logs)</div>
              <ul className="list-disc list-inside text-slate-700 space-y-0.5">
                {data.capture_boundary.captured_fields.map((f) => (
                  <li key={f}>{f}</li>
                ))}
              </ul>
            </div>
            <div className="p-2.5 rounded-xl bg-white/80 border border-blue-100">
              <div className="font-bold text-slate-700 mb-1">Never Captured (Out of Scope)</div>
              <ul className="list-disc list-inside text-slate-600 space-y-0.5">
                {data.capture_boundary.excluded_from_capture.map((f) => (
                  <li key={f}>{f}</li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      )}

      {error && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-vcamp-error text-xs flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Summary KPIs */}
      {data?.summary && (
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="text-xs text-vcamp-muted">Active Sessions</div>
            <div className="text-2xl font-bold text-vcamp-primary mt-1">{data.summary.active_sessions}</div>
          </div>
          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="text-xs text-vcamp-muted">Logins (24h)</div>
            <div className="text-2xl font-bold text-emerald-600 mt-1">{data.summary.logins_last_24h}</div>
          </div>
          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="text-xs text-vcamp-muted">Failed Logins (24h)</div>
            <div className="text-2xl font-bold text-rose-600 mt-1">{data.summary.failed_logins_last_24h}</div>
          </div>
          <div className="p-4 rounded-xl bg-white border border-vcamp-border shadow-sm">
            <div className="text-xs text-vcamp-muted">Avg Session Duration</div>
            <div className="text-2xl font-bold text-vcamp-text mt-1">
              {formatDuration(Math.round(data.summary.avg_session_duration_seconds))}
            </div>
          </div>
        </div>
      )}

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2.5 bg-white p-3.5 rounded-2xl border border-vcamp-border">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="w-4 h-4 text-vcamp-muted absolute left-3 top-2.5" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && void loadActivities()}
            placeholder="Search email, Employee ID, session UUID, or IP..."
            className="w-full pl-9 pr-3 py-2 rounded-xl border border-vcamp-border text-xs outline-none focus:border-vcamp-primary"
          />
        </div>
        <select
          value={eventFilter}
          onChange={(e) => setEventFilter(e.target.value)}
          className="px-3 py-2 rounded-xl border border-vcamp-border text-xs bg-white outline-none"
        >
          <option value="all">All Events</option>
          <option value="LOGIN_SUCCESS">LOGIN_SUCCESS</option>
          <option value="LOGIN_FAILED">LOGIN_FAILED</option>
          <option value="LOGOUT">LOGOUT</option>
          <option value="REGISTER">REGISTER</option>
          <option value="PASSWORD_RESET">PASSWORD_RESET</option>
        </select>
        <select
          value={roleFilter}
          onChange={(e) => setRoleFilter(e.target.value)}
          className="px-3 py-2 rounded-xl border border-vcamp-border text-xs bg-white outline-none"
        >
          <option value="all">All Roles</option>
          <option value="SUPER_ADMIN">SUPER_ADMIN</option>
          <option value="ADMIN">ADMIN</option>
          <option value="HR">HR</option>
          <option value="EMPLOYEE">EMPLOYEE</option>
        </select>
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="px-3 py-2 rounded-xl border border-vcamp-border text-xs bg-white outline-none"
        >
          <option value="all">All Statuses</option>
          <option value="success">Success</option>
          <option value="failed">Failed</option>
        </select>
        <button
          type="button"
          onClick={() => void loadActivities()}
          className="px-3.5 py-2 rounded-xl bg-vcamp-primary text-white text-xs font-semibold"
        >
          Search
        </button>
      </div>

      {/* Table */}
      <div className="bg-white border border-vcamp-border rounded-2xl overflow-hidden shadow-sm">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 border-b border-vcamp-border text-vcamp-muted">
              <tr>
                <th className="py-2.5 px-3">Event</th>
                <th className="py-2.5 px-3">User / Role</th>
                <th className="py-2.5 px-3">Session UUID</th>
                <th className="py-2.5 px-3">IP &amp; Device</th>
                <th className="py-2.5 px-3">Login / Logout Timestamps</th>
                <th className="py-2.5 px-3">Duration</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data?.items || []).map((item) => (
                <tr key={item.id} className="hover:bg-slate-50/70">
                  <td className="py-2.5 px-3">
                    <span
                      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-bold ${
                        item.status === 'failed'
                          ? 'bg-rose-50 text-rose-700 border border-rose-200'
                          : item.event_type === 'LOGOUT'
                          ? 'bg-slate-100 text-slate-700 border border-slate-200'
                          : 'bg-emerald-50 text-emerald-700 border border-emerald-200'
                      }`}
                    >
                      {item.status === 'failed' && <ShieldAlert className="w-3 h-3" />}
                      {item.event_type}
                    </span>
                    {item.failure_reason && (
                      <div className="text-[10px] text-rose-600 mt-0.5">{item.failure_reason}</div>
                    )}
                  </td>
                  <td className="py-2.5 px-3">
                    <div className="font-semibold text-vcamp-text">{item.email || item.username || 'Unknown'}</div>
                    <div className="text-[10px] text-vcamp-muted">
                      {item.role || '—'} {item.employee_code ? `• ${item.employee_code}` : ''}
                    </div>
                  </td>
                  <td className="py-2.5 px-3 font-mono text-[10px] text-vcamp-muted">
                    {item.session_uuid ? `${item.session_uuid.slice(0, 12)}...` : '—'}
                  </td>
                  <td className="py-2.5 px-3">
                    <div className="font-mono text-[11px] text-vcamp-text">{item.ip_address || '127.0.0.1'}</div>
                    <div className="text-[10px] text-vcamp-muted truncate max-w-[180px]" title={item.user_agent || ''}>
                      {item.device_info || item.user_agent || '—'}
                    </div>
                  </td>
                  <td className="py-2.5 px-3 text-[11px]">
                    {item.login_timestamp && <div>In: {formatTs(item.login_timestamp)}</div>}
                    {item.logout_timestamp && <div>Out: {formatTs(item.logout_timestamp)}</div>}
                    {!item.login_timestamp && !item.logout_timestamp && <div>{formatTs(item.created_at)}</div>}
                  </td>
                  <td className="py-2.5 px-3 font-mono text-[11px]">
                    {formatDuration(item.duration_seconds)}
                  </td>
                </tr>
              ))}
              {(!data || data.items.length === 0) && (
                <tr>
                  <td colSpan={6} className="py-8 text-center text-vcamp-muted">
                    No matching session activity logs recorded yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
        </div>
      )}
    </div>
  );
};
