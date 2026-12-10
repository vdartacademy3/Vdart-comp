import React, { useEffect, useState } from 'react';
import { RefreshCw, Shield } from 'lucide-react';
import { aiPlatformApi } from '../../services/aiPlatformApi';
import type { InferenceHistoryAnalytics, InferenceHistoryItem } from './types';
import { SUPPORTED_TASKS_LIST, formatTs, statusBadgeClass } from './formatters';

export const ExecutionHistoryTab: React.FC = () => {
  const [items, setItems] = useState<InferenceHistoryItem[]>([]);
  const [analytics, setAnalytics] = useState<InferenceHistoryAnalytics | null>(null);
  const [total, setTotal] = useState(0);
  const [taskFilter, setTaskFilter] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [callerFilter, setCallerFilter] = useState('all');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadHistory = async (nextOffset = offset) => {
    setLoading(true);
    setError(null);
    try {
      const res = await aiPlatformApi.getInferenceHistory({
        task: taskFilter,
        status: statusFilter,
        caller_module: callerFilter,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        limit: 25,
        offset: nextOffset,
      });
      setItems(res.items);
      setAnalytics(res.analytics || null);
      setTotal(res.total);
      setOffset(nextOffset);
    } catch (err: any) {
      setError(err.message || 'Failed to load inference history');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadHistory(0);
  }, [taskFilter, statusFilter, callerFilter, dateFrom, dateTo]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-vcamp-text">Model Execution History & Analytics</h3>
          <p className="text-xs text-vcamp-muted">
            Audit trail of inference executions with accurate success/failure isolation and date-range filtering.
          </p>
        </div>
        <button
          onClick={() => void loadHistory(offset)}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-vcamp-border bg-white text-xs font-semibold"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
        </button>
      </div>

      {/* Analytics KPI Strip */}
      {analytics && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
          <div className="rounded-xl border border-vcamp-border bg-white p-3">
            <div className="text-[11px] text-vcamp-muted">Total Matching</div>
            <div className="text-lg font-bold text-vcamp-text">{analytics.total}</div>
          </div>
          <div className="rounded-xl border border-vcamp-border bg-white p-3">
            <div className="text-[11px] text-vcamp-muted">Succeeded</div>
            <div className="text-lg font-bold text-emerald-700">{analytics.success_count}</div>
          </div>
          <div className="rounded-xl border border-vcamp-border bg-white p-3">
            <div className="text-[11px] text-vcamp-muted">Failed</div>
            <div className="text-lg font-bold text-red-600">{analytics.failed_count}</div>
          </div>
          <div className="rounded-xl border border-vcamp-border bg-white p-3">
            <div className="text-[11px] text-vcamp-muted">Success Rate</div>
            <div className="text-lg font-bold text-vcamp-primary">{analytics.success_rate_pct}%</div>
          </div>
          <div className="rounded-xl border border-vcamp-border bg-white p-3">
            <div className="text-[11px] text-vcamp-muted">Avg / p95 Latency</div>
            <div className="text-sm font-bold text-vcamp-text mt-1">
              {analytics.avg_latency_ms} / {analytics.p95_latency_ms} ms
            </div>
          </div>
        </div>
      )}

      {/* Filters including Date Range */}
      <div className="flex flex-wrap items-center gap-2.5">
        <select
          value={taskFilter}
          onChange={(e) => setTaskFilter(e.target.value)}
          className="px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Tasks</option>
          {SUPPORTED_TASKS_LIST.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>

        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Statuses</option>
          <option value="success">Success</option>
          <option value="failed">Failed</option>
        </select>

        <select
          value={callerFilter}
          onChange={(e) => setCallerFilter(e.target.value)}
          className="px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Callers</option>
          <option value="playground">playground</option>
          <option value="playground_compare">playground_compare</option>
          <option value="playground_upload">playground_upload</option>
          <option value="api">api</option>
        </select>

        <input
          type="date"
          value={dateFrom}
          onChange={(e) => setDateFrom(e.target.value)}
          className="px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs bg-white"
          title="From Date"
        />
        <input
          type="date"
          value={dateTo}
          onChange={(e) => setDateTo(e.target.value)}
          className="px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs bg-white"
          title="To Date"
        />

        <div className="inline-flex items-center gap-1 text-[11px] text-vcamp-muted ml-auto">
          <Shield className="w-3.5 h-3.5 text-vcamp-primary" /> Total Records: {total}
        </div>
      </div>

      {error && <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">{error}</div>}

      {items.length === 0 ? (
        <div className="rounded-xl border border-vcamp-border bg-white p-8 text-center text-xs text-vcamp-muted">
          No inference execution records found.
        </div>
      ) : (
        <div className="rounded-xl border border-vcamp-border bg-white overflow-hidden">
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 border-b border-vcamp-border text-[11px] text-vcamp-muted">
                <tr>
                  <th className="py-2 px-3">Timestamp</th>
                  <th className="py-2 px-3">Model</th>
                  <th className="py-2 px-3">Task</th>
                  <th className="py-2 px-3">Caller</th>
                  <th className="py-2 px-3">Device</th>
                  <th className="py-2 px-3">Duration</th>
                  <th className="py-2 px-3">Status</th>
                  <th className="py-2 px-3">Output / Privacy</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-vcamp-border">
                {items.map((r) => (
                  <tr key={r.request_id}>
                    <td className="py-2 px-3 text-[11px] text-vcamp-muted whitespace-nowrap">{formatTs(r.created_at)}</td>
                    <td className="py-2 px-3 font-mono text-[11px] font-semibold">{r.repo_id}</td>
                    <td className="py-2 px-3 text-[11px]">{r.task}</td>
                    <td className="py-2 px-3 text-[11px] text-vcamp-muted">{r.caller_module}</td>
                    <td className="py-2 px-3 text-[11px]">{r.device}</td>
                    <td className="py-2 px-3 font-mono text-[11px]">{r.duration_ms} ms</td>
                    <td className="py-2 px-3">
                      <span className={`px-2 py-0.5 rounded-full text-[10px] border font-semibold ${statusBadgeClass(r.status)}`}>
                        {r.status}
                      </span>
                    </td>
                    <td className="py-2 px-3 text-[11px] max-w-xs truncate">
                      {r.error_message ? (
                        <span className="text-red-600">{r.error_message}</span>
                      ) : (
                        <span className="font-mono text-vcamp-muted">
                          {r.confidence !== null && r.confidence !== undefined
                            ? `conf=${(r.confidence * 100).toFixed(1)}% • `
                            : ''}
                          chars={r.input_char_count}
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="p-3 border-t border-vcamp-border flex items-center justify-between bg-slate-50">
            <button
              disabled={offset === 0}
              onClick={() => void loadHistory(Math.max(0, offset - 25))}
              className="px-3 py-1 rounded border border-vcamp-border bg-white text-xs font-semibold disabled:opacity-40"
            >
              Previous
            </button>
            <span className="text-[11px] text-vcamp-muted">
              Showing {offset + 1}–{Math.min(total, offset + items.length)} of {total}
            </span>
            <button
              disabled={offset + 25 >= total}
              onClick={() => void loadHistory(offset + 25)}
              className="px-3 py-1 rounded border border-vcamp-border bg-white text-xs font-semibold disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
