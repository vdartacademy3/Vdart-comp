import React, { useState } from 'react';
import { Cpu, Loader2, Play, RefreshCw, Save, Square } from 'lucide-react';
import { aiPlatformApi } from '../../services/aiPlatformApi';
import type { ModelConfiguration, RegisteredAIModel, ResourceMetricsPayload } from './types';
import { formatBytes, statusBadgeClass } from './formatters';

interface Props {
  models: RegisteredAIModel[];
  resources: ResourceMetricsPayload | null;
  onRefresh: () => void;
  onOpenPlayground: (modelId: number) => void;
}

export const RuntimeManagerTab: React.FC<Props> = ({
  models,
  resources,
  onRefresh,
  onOpenPlayground,
}) => {
  const [editingId, setEditingId] = useState<number | null>(null);
  const [form, setForm] = useState<Partial<ModelConfiguration>>({});
  const [busyId, setBusyId] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const runnableModels = models.filter((m) =>
    ['Installed', 'Loading', 'Loaded', 'Running', 'Unloading', 'Failed'].includes(m.status) && m.local_path
  );
  const hw = resources?.hardware;

  const startEdit = (m: RegisteredAIModel) => {
    setEditingId(m.id);
    setForm(
      m.configuration || {
        runtime_engine: m.runtime_engine || 'transformers',
        device: 'auto',
        dtype: 'auto',
        batch_size: 1,
        max_sequence_length: 512,
        max_new_tokens: 128,
        temperature: 0.7,
        top_p: 0.95,
        max_concurrency: 2,
      }
    );
  };

  const handleSaveConfig = async (modelId: number) => {
    setBusyId(modelId);
    setError(null);
    setNotice(null);
    try {
      await aiPlatformApi.updateModelConfig(modelId, form);
      setNotice('Runtime configuration saved.');
      setEditingId(null);
      onRefresh();
    } catch (err: any) {
      setError(err.message || 'Failed to update configuration');
    } finally {
      setBusyId(null);
    }
  };

  const handleLoad = async (m: RegisteredAIModel) => {
    setBusyId(m.id);
    setError(null);
    setNotice(null);
    try {
      const res = await aiPlatformApi.loadModel(m.id);
      setNotice(`Loaded '${m.repo_id}' on ${res.device} (${res.dtype}) in ${res.load_duration_ms} ms.`);
      onRefresh();
    } catch (err: any) {
      setError(err.message || `Failed to load ${m.repo_id}`);
    } finally {
      setBusyId(null);
    }
  };

  const handleUnload = async (m: RegisteredAIModel) => {
    setBusyId(m.id);
    setError(null);
    setNotice(null);
    try {
      await aiPlatformApi.unloadModel(m.id);
      setNotice(`Unloaded '${m.repo_id}' and released runtime resources.`);
      onRefresh();
    } catch (err: any) {
      setError(err.message || `Failed to unload ${m.repo_id}`);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-vcamp-text">Model Runtime & Lifecycle Manager</h3>
          <p className="text-xs text-vcamp-muted">
            Configure device, precision, sequence limits, and concurrency, and load or unload models safely.
          </p>
        </div>
        <button
          onClick={onRefresh}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-vcamp-border bg-white text-xs font-semibold hover:bg-slate-50"
        >
          <RefreshCw className="w-3.5 h-3.5" /> Refresh
        </button>
      </div>

      {/* Host Runtime Capabilities */}
      <div className="rounded-xl border border-vcamp-border bg-white p-3.5 flex flex-wrap items-center justify-between gap-3 text-xs">
        <div className="flex items-center gap-2">
          <Cpu className="w-4 h-4 text-vcamp-primary" />
          <span>
            Supported Devices: <strong className="font-mono">{hw?.supported_devices?.join(', ') || 'cpu'}</strong>
          </span>
          <span className="text-vcamp-muted">•</span>
          <span>
            Available RAM: <strong>{hw ? `${Math.round(hw.ram_available_mb)} MB` : '—'}</strong>
          </span>
        </div>
        <div className="text-[11px] text-vcamp-muted">
          Loaded Models: <strong>{resources?.runtime.loaded_models_count ?? 0}</strong>
        </div>
      </div>

      {error && <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">{error}</div>}
      {notice && <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-700">{notice}</div>}

      {runnableModels.length === 0 ? (
        <div className="rounded-xl border border-vcamp-border bg-white p-8 text-center text-xs text-vcamp-muted">
          No installed models ready to load yet. Download a model or import a local directory first.
        </div>
      ) : (
        <div className="space-y-3">
          {runnableModels.map((m) => {
            const isLoaded = Boolean(m.runtime) || ['Loaded', 'Running'].includes(m.status);
            const isEditing = editingId === m.id;
            return (
              <div key={m.id} className="rounded-xl border border-vcamp-border bg-white p-4 space-y-3">
                <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold text-vcamp-text">{m.repo_id}</span>
                      <span className={`px-2 py-0.5 rounded-full text-[10px] border font-semibold ${statusBadgeClass(m.status)}`}>
                        {m.status}
                      </span>
                      {m.pipeline_task && (
                        <span className="px-2 py-0.5 rounded-full text-[10px] bg-vcamp-secondary text-vcamp-primary border border-blue-200">
                          {m.pipeline_task}
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-vcamp-muted flex flex-wrap gap-3">
                      <span>Disk: {formatBytes(m.total_size_bytes)}</span>
                      <span>Engine: {m.configuration?.runtime_engine || m.runtime_engine}</span>
                      <span>Device: {m.runtime?.device || m.configuration?.device || 'auto'}</span>
                      <span>Dtype: {m.runtime?.dtype || m.configuration?.dtype || 'auto'}</span>
                      {m.runtime && (
                        <>
                          <span>Load: {m.runtime.load_duration_ms} ms</span>
                          <span>Inferences: {m.runtime.inference_count}</span>
                          <span>Est. RAM: {m.runtime.estimated_ram_mb} MB</span>
                        </>
                      )}
                    </div>
                  </div>

                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      onClick={() => (isEditing ? setEditingId(null) : startEdit(m))}
                      className="px-3 py-1.5 rounded-lg border border-vcamp-border text-xs font-semibold hover:bg-slate-50"
                    >
                      {isEditing ? 'Close Config' : 'Configure'}
                    </button>
                    {!isLoaded ? (
                      <button
                        onClick={() => void handleLoad(m)}
                        disabled={busyId === m.id}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold disabled:opacity-50"
                      >
                        {busyId === m.id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                        Load Model
                      </button>
                    ) : (
                      <>
                        <button
                          onClick={() => onOpenPlayground(m.id)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-vcamp-primary hover:bg-vcamp-primaryHover text-white text-xs font-semibold"
                        >
                          <Play className="w-3.5 h-3.5" /> Test in Playground
                        </button>
                        <button
                          onClick={() => void handleUnload(m)}
                          disabled={busyId === m.id}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-red-200 bg-red-50 hover:bg-red-100 text-red-700 text-xs font-semibold disabled:opacity-50"
                        >
                          {busyId === m.id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Square className="w-3.5 h-3.5" />}
                          Unload
                        </button>
                      </>
                    )}
                  </div>
                </div>

                {isEditing && (
                  <div className="pt-3 border-t border-vcamp-border grid grid-cols-2 md:grid-cols-4 gap-3">
                    <div>
                      <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Device</label>
                      <select
                        value={form.device || 'auto'}
                        onChange={(e) => setForm({ ...form, device: e.target.value })}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs bg-white"
                      >
                        <option value="auto">auto</option>
                        <option value="cpu">cpu</option>
                        {hw?.gpu?.gpu_available && <option value="cuda:0">cuda:0</option>}
                      </select>
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Data Type</label>
                      <select
                        value={form.dtype || 'auto'}
                        onChange={(e) => setForm({ ...form, dtype: e.target.value })}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs bg-white"
                      >
                        <option value="auto">auto</option>
                        <option value="float32">float32</option>
                        <option value="bfloat16">bfloat16</option>
                        {hw?.gpu?.gpu_available && <option value="float16">float16</option>}
                      </select>
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Batch Size</label>
                      <input
                        type="number"
                        min={1}
                        max={64}
                        value={form.batch_size ?? 1}
                        onChange={(e) => setForm({ ...form, batch_size: Number(e.target.value) })}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Max Concurrency</label>
                      <input
                        type="number"
                        min={1}
                        max={16}
                        value={form.max_concurrency ?? 2}
                        onChange={(e) => setForm({ ...form, max_concurrency: Number(e.target.value) })}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Max Seq Length</label>
                      <input
                        type="number"
                        min={16}
                        max={32768}
                        value={form.max_sequence_length ?? 512}
                        onChange={(e) => setForm({ ...form, max_sequence_length: Number(e.target.value) })}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Max New Tokens</label>
                      <input
                        type="number"
                        min={1}
                        max={4096}
                        value={form.max_new_tokens ?? 128}
                        onChange={(e) => setForm({ ...form, max_new_tokens: Number(e.target.value) })}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
                      />
                    </div>
                    <div>
                      <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Temperature</label>
                      <input
                        type="number"
                        step="0.05"
                        min={0}
                        max={2}
                        value={form.temperature ?? 0.7}
                        onChange={(e) => setForm({ ...form, temperature: Number(e.target.value) })}
                        className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
                      />
                    </div>
                    <div className="flex items-end">
                      <button
                        onClick={() => void handleSaveConfig(m.id)}
                        disabled={busyId === m.id}
                        className="w-full inline-flex items-center justify-center gap-1.5 px-3 py-1.5 rounded-lg bg-vcamp-primary text-white text-xs font-semibold"
                      >
                        <Save className="w-3.5 h-3.5" /> Save Config
                      </button>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};
