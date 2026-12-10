import React from 'react';
import { Camera, Cpu, HardDrive, RefreshCw } from 'lucide-react';
import type { ResourceMetricsPayload } from './types';
import { formatTs } from './formatters';

interface Props {
  resources: ResourceMetricsPayload | null;
  loading: boolean;
  onRefresh: (snapshot?: boolean) => void;
}

export const ResourceMonitorTab: React.FC<Props> = ({ resources, loading, onRefresh }) => {
  const hw = resources?.hardware;
  const st = resources?.storage;
  const rt = resources?.runtime;
  const dl = resources?.downloads;
  const history = resources?.history || [];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-vcamp-text">Real-Time & Historical Resource Monitor</h3>
          <p className="text-xs text-vcamp-muted">
            Live psutil CPU/RAM/Disk telemetry, GPU status (when supported), and per-model runtime latency.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => onRefresh(true)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-blue-200 bg-vcamp-secondary text-vcamp-primary text-xs font-semibold"
          >
            <Camera className="w-3.5 h-3.5" /> Save Snapshot
          </button>
          <button
            onClick={() => onRefresh(false)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-vcamp-border bg-white text-xs font-semibold"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
          </button>
        </div>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
            <Cpu className="w-4 h-4 text-vcamp-primary" /> Host Compute
          </div>
          <div className="text-xs text-vcamp-muted">OS / Arch: <strong className="text-vcamp-text">{hw ? `${hw.os} (${hw.arch})` : '—'}</strong></div>
          <div className="text-xs text-vcamp-muted">CPU Usage: <strong className="text-vcamp-text">{hw ? `${hw.cpu_percent}%` : '—'}</strong></div>
          <div className="text-xs text-vcamp-muted">RAM Used: <strong className="text-vcamp-text">{hw ? `${hw.ram_used_mb} / ${hw.ram_total_mb} MB (${hw.ram_percent}%)` : '—'}</strong></div>
          <div className="text-xs text-vcamp-muted">RAM Free: <strong className="text-emerald-700">{hw ? `${hw.ram_available_mb} MB` : '—'}</strong></div>
        </div>

        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text">GPU & VRAM</div>
          <div className="text-xs text-vcamp-muted">
            Status: <strong className="text-vcamp-text">{hw?.gpu.gpu_available ? hw.gpu.gpu_name : 'Unavailable'}</strong>
          </div>
          <div className="text-xs text-vcamp-muted">
            GPU Utilization: <strong className="text-vcamp-text">{hw?.gpu.gpu_utilization_pct !== null && hw?.gpu.gpu_utilization_pct !== undefined ? `${hw.gpu.gpu_utilization_pct}%` : 'Unavailable'}</strong>
          </div>
          <div className="text-xs text-vcamp-muted">
            VRAM: <strong className="text-vcamp-text">{hw?.gpu.vram_total_mb ? `${hw.gpu.vram_used_mb ?? 0} / ${hw.gpu.vram_total_mb} MB` : 'Unavailable'}</strong>
          </div>
          <div className="text-[11px] text-vcamp-muted">{hw?.gpu.status_note}</div>
        </div>

        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
            <HardDrive className="w-4 h-4 text-vcamp-primary" /> Storage & Downloads
          </div>
          <div className="text-xs text-vcamp-muted">Disk Free: <strong className="text-vcamp-text">{st ? `${st.disk_free_gb} / ${st.disk_total_gb} GB` : '—'}</strong></div>
          <div className="text-xs text-vcamp-muted">Installed Models: <strong className="text-vcamp-text">{st?.installed_mb ?? 0} MB</strong></div>
          <div className="text-xs text-vcamp-muted">HF Download Cache: <strong className="text-vcamp-text">{st?.cache_mb ?? 0} MB</strong></div>
          <div className="text-xs text-vcamp-muted">Downloads (Active / Failed): <strong className="text-vcamp-text">{dl?.active_count ?? 0} / {dl?.failed_count ?? 0}</strong></div>
        </div>
      </div>

      {/* Loaded Model Runtime Table */}
      <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
        <div className="flex justify-between items-center">
          <div className="text-xs font-bold text-vcamp-text">Active Runtime Models</div>
          <div className="text-[11px] text-vcamp-muted">
            24h Requests: {rt?.inference_count_24h ?? 0} • Avg: {rt?.avg_inference_latency_ms ?? 0} ms • p95: {rt?.p95_inference_latency_ms ?? 0} ms
          </div>
        </div>
        {!rt || rt.loaded_models.length === 0 ? (
          <div className="text-xs text-vcamp-muted py-4 text-center">No models are currently loaded in memory.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 border-b border-vcamp-border text-[11px] text-vcamp-muted">
                <tr>
                  <th className="py-2 px-3">Model</th>
                  <th className="py-2 px-3">Device / Dtype</th>
                  <th className="py-2 px-3">Load Time</th>
                  <th className="py-2 px-3">Est. RAM</th>
                  <th className="py-2 px-3">Active / Total</th>
                  <th className="py-2 px-3">Avg / p95</th>
                  <th className="py-2 px-3">Failures</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-vcamp-border">
                {rt.loaded_models.map((m) => (
                  <tr key={m.model_id}>
                    <td className="py-2 px-3 font-mono font-semibold">{m.repo_id}</td>
                    <td className="py-2 px-3">{m.device} / {m.dtype}</td>
                    <td className="py-2 px-3">{m.load_duration_ms} ms</td>
                    <td className="py-2 px-3">{m.estimated_ram_mb} MB</td>
                    <td className="py-2 px-3">{m.active_requests} / {m.inference_count}</td>
                    <td className="py-2 px-3">{m.avg_latency_ms} / {m.p95_latency_ms} ms</td>
                    <td className="py-2 px-3">{m.failure_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Persisted Historical Snapshots */}
      <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
        <div className="text-xs font-bold text-vcamp-text">Persisted Resource Snapshots ({history.length})</div>
        {history.length === 0 ? (
          <div className="text-xs text-vcamp-muted py-4 text-center">
            No persisted snapshots collected yet. Click <strong>Save Snapshot</strong> or wait for the 30s sampler.
          </div>
        ) : (
          <div className="max-h-56 overflow-y-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 border-b border-vcamp-border text-[11px] text-vcamp-muted">
                <tr>
                  <th className="py-1.5 px-2.5">Captured</th>
                  <th className="py-1.5 px-2.5">CPU %</th>
                  <th className="py-1.5 px-2.5">RAM %</th>
                  <th className="py-1.5 px-2.5">Free RAM</th>
                  <th className="py-1.5 px-2.5">Model Storage</th>
                  <th className="py-1.5 px-2.5">Loaded</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-vcamp-border">
                {history.slice().reverse().map((s) => (
                  <tr key={s.id}>
                    <td className="py-1.5 px-2.5 text-[11px] text-vcamp-muted">{formatTs(s.captured_at)}</td>
                    <td className="py-1.5 px-2.5 font-mono">{s.cpu_percent}%</td>
                    <td className="py-1.5 px-2.5 font-mono">{s.ram_percent}%</td>
                    <td className="py-1.5 px-2.5 font-mono">{Math.round(s.ram_available_mb)} MB</td>
                    <td className="py-1.5 px-2.5 font-mono">{s.model_storage_mb} MB</td>
                    <td className="py-1.5 px-2.5">{s.loaded_models_count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
