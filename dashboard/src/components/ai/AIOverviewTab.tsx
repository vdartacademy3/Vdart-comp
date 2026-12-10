import React from 'react';
import {
  Activity,
  AlertTriangle,
  Cpu,
  Download,
  HardDrive,
  Layers,
  Play,
  RefreshCw,
  Wifi,
  WifiOff,
} from 'lucide-react';
import type { HFConnectivityStatus, ResourceMetricsPayload } from './types';
import { formatTs } from './formatters';

interface Props {
  counts: {
    total_registered: number;
    installed_models: number;
    loaded_models: number;
    active_downloads: number;
    failed_models: number;
    inference_count_24h: number;
    inference_failures_24h: number;
  } | null;
  connectivity: HFConnectivityStatus | null;
  resources: ResourceMetricsPayload | null;
  recentFailures: Array<{
    type: string;
    id: string;
    repo_id: string;
    task: string;
    error: string | null;
    timestamp: string;
  }>;
  loading: boolean;
  onRefresh: () => void;
  onNavigate: (tab: string) => void;
}

export const AIOverviewTab: React.FC<Props> = ({
  counts,
  connectivity,
  resources,
  recentFailures,
  loading,
  onRefresh,
  onNavigate,
}) => {
  const hw = resources?.hardware;
  const gpu = hw?.gpu;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-vcamp-text">AI Infrastructure Overview</h3>
          <p className="text-xs text-vcamp-muted">
            Live registry, runtime sessions, Hugging Face Hub status, and host hardware metrics.
          </p>
        </div>
        <button
          onClick={onRefresh}
          disabled={loading}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-vcamp-border bg-white hover:bg-slate-50 text-xs font-semibold text-vcamp-text disabled:opacity-50"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      {/* Connectivity Banner */}
      <div className="rounded-xl border border-vcamp-border bg-white p-3.5 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 text-xs">
          {connectivity?.connected ? (
            <Wifi className="w-4 h-4 text-emerald-600" />
          ) : (
            <WifiOff className="w-4 h-4 text-red-600" />
          )}
          <div>
            <span className="font-semibold text-vcamp-text">
              Hugging Face Hub: {connectivity?.connected ? 'Connected' : 'Disconnected'}
            </span>
            <span className="ml-2 text-vcamp-muted">
              {connectivity?.authenticated
                ? `Authenticated as ${connectivity.auth_username}`
                : connectivity?.token_configured
                ? `Token configured (${connectivity.token_masked})`
                : 'Public anonymous access'}
            </span>
            {connectivity?.network_error && (
              <div className="text-[11px] text-red-600 mt-0.5">{connectivity.network_error}</div>
            )}
          </div>
        </div>
        <div className="text-[11px] text-vcamp-muted">
          Last Sync: {formatTs(connectivity?.last_synced_at)}
        </div>
      </div>

      {/* KPI Cards */}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <button
          onClick={() => onNavigate('registry')}
          className="text-left rounded-xl border border-vcamp-border bg-white p-3.5 hover:border-blue-300 transition-colors"
        >
          <div className="flex items-center justify-between text-[11px] text-vcamp-muted font-medium">
            Registered Models <Layers className="w-3.5 h-3.5 text-vcamp-primary" />
          </div>
          <div className="text-xl font-bold text-vcamp-text mt-1">{counts?.total_registered ?? 0}</div>
        </button>

        <button
          onClick={() => onNavigate('registry')}
          className="text-left rounded-xl border border-vcamp-border bg-white p-3.5 hover:border-blue-300 transition-colors"
        >
          <div className="flex items-center justify-between text-[11px] text-vcamp-muted font-medium">
            Installed <HardDrive className="w-3.5 h-3.5 text-blue-600" />
          </div>
          <div className="text-xl font-bold text-vcamp-text mt-1">{counts?.installed_models ?? 0}</div>
        </button>

        <button
          onClick={() => onNavigate('runtime')}
          className="text-left rounded-xl border border-vcamp-border bg-white p-3.5 hover:border-blue-300 transition-colors"
        >
          <div className="flex items-center justify-between text-[11px] text-vcamp-muted font-medium">
            Loaded Runtime <Cpu className="w-3.5 h-3.5 text-emerald-600" />
          </div>
          <div className="text-xl font-bold text-emerald-700 mt-1">{counts?.loaded_models ?? 0}</div>
        </button>

        <button
          onClick={() => onNavigate('downloads')}
          className="text-left rounded-xl border border-vcamp-border bg-white p-3.5 hover:border-blue-300 transition-colors"
        >
          <div className="flex items-center justify-between text-[11px] text-vcamp-muted font-medium">
            Active Downloads <Download className="w-3.5 h-3.5 text-amber-600" />
          </div>
          <div className="text-xl font-bold text-amber-700 mt-1">{counts?.active_downloads ?? 0}</div>
        </button>

        <button
          onClick={() => onNavigate('history')}
          className="text-left rounded-xl border border-vcamp-border bg-white p-3.5 hover:border-blue-300 transition-colors"
        >
          <div className="flex items-center justify-between text-[11px] text-vcamp-muted font-medium">
            24h Inferences <Play className="w-3.5 h-3.5 text-indigo-600" />
          </div>
          <div className="text-xl font-bold text-vcamp-text mt-1">{counts?.inference_count_24h ?? 0}</div>
        </button>
      </div>

      {/* Hardware Metrics Summary */}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
            <Cpu className="w-4 h-4 text-vcamp-primary" /> CPU & Memory
          </div>
          <div className="text-xs text-vcamp-muted">
            CPU Utilization: <strong className="text-vcamp-text">{hw ? `${hw.cpu_percent}%` : '—'}</strong> ({hw?.cpu_cores_logical ?? '—'} logical cores)
          </div>
          <div className="text-xs text-vcamp-muted">
            RAM Used: <strong className="text-vcamp-text">{hw ? `${Math.round(hw.ram_used_mb)} / ${Math.round(hw.ram_total_mb)} MB (${hw.ram_percent}%)` : '—'}</strong>
          </div>
          <div className="text-xs text-vcamp-muted">
            Available RAM: <strong className="text-emerald-700">{hw ? `${Math.round(hw.ram_available_mb)} MB` : '—'}</strong>
          </div>
        </div>

        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
            <Activity className="w-4 h-4 text-vcamp-primary" /> GPU & Execution Engines
          </div>
          <div className="text-xs text-vcamp-muted">
            GPU: <strong className="text-vcamp-text">{gpu?.gpu_available ? gpu.gpu_name : 'Unavailable (CPU Execution)'}</strong>
          </div>
          {gpu?.gpu_available ? (
            <div className="text-xs text-vcamp-muted">
              VRAM: <strong className="text-vcamp-text">{gpu.vram_used_mb ?? 0} / {gpu.vram_total_mb ?? 0} MB</strong>
            </div>
          ) : (
            <div className="text-[11px] text-vcamp-muted">{gpu?.status_note || 'No CUDA GPU detected'}</div>
          )}
          <div className="text-xs text-vcamp-muted">
            Engines: <span className="font-mono text-[11px] text-vcamp-text">{hw?.available_engines?.join(', ') || 'None'}</span>
          </div>
        </div>

        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
            <HardDrive className="w-4 h-4 text-vcamp-primary" /> Storage & Latency
          </div>
          <div className="text-xs text-vcamp-muted">
            Model Storage: <strong className="text-vcamp-text">{resources?.storage.total_model_storage_mb ?? 0} MB</strong>
          </div>
          <div className="text-xs text-vcamp-muted">
            Disk Free: <strong className="text-vcamp-text">{resources?.storage.disk_free_gb ?? 0} / {resources?.storage.disk_total_gb ?? 0} GB</strong>
          </div>
          <div className="text-xs text-vcamp-muted">
            Avg / p95 Latency: <strong className="text-vcamp-text">{resources?.runtime.avg_inference_latency_ms ?? 0} / {resources?.runtime.p95_inference_latency_ms ?? 0} ms</strong>
          </div>
        </div>
      </div>

      {/* Recent Failures */}
      <div className="rounded-xl border border-vcamp-border bg-white p-4">
        <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5 mb-2.5">
          <AlertTriangle className="w-4 h-4 text-amber-600" /> Recent Failures
        </div>
        {recentFailures.length === 0 ? (
          <div className="text-xs text-vcamp-muted py-4 text-center">No recent download or inference failures recorded.</div>
        ) : (
          <div className="space-y-2">
            {recentFailures.map((f, idx) => (
              <div key={`${f.id}-${idx}`} className="text-xs p-2.5 rounded-lg bg-red-50 border border-red-200 flex flex-wrap justify-between gap-2">
                <div>
                  <span className="font-semibold text-red-800 uppercase text-[10px] mr-2">[{f.type}]</span>
                  <span className="font-mono font-semibold text-red-900">{f.repo_id}</span>
                  <span className="text-red-700 ml-2">{f.error || 'Unknown error'}</span>
                </div>
                <span className="text-[11px] text-red-600">{formatTs(f.timestamp)}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
};
