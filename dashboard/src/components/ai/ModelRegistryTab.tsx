import React, { useState } from 'react';
import { Archive, ArchiveRestore, Download, Eye, FolderInput, Loader2, Play, RefreshCw, Trash2 } from 'lucide-react';
import { aiPlatformApi } from '../../services/aiPlatformApi';
import type { RegisteredAIModel } from './types';
import { SUPPORTED_TASKS_LIST, formatBytes, formatTs, statusBadgeClass } from './formatters';

interface Props {
  models: RegisteredAIModel[];
  loading: boolean;
  onRefresh: () => void;
  onSelectModel: (model: RegisteredAIModel) => void;
  onGoToRuntime: () => void;
  onDownloadStarted: (jobUuid: string) => void;
}

export const ModelRegistryTab: React.FC<Props> = ({
  models,
  loading,
  onRefresh,
  onSelectModel,
  onGoToRuntime,
  onDownloadStarted,
}) => {
  const [statusFilter, setStatusFilter] = useState('all');
  const [search, setSearch] = useState('');
  const [showImport, setShowImport] = useState(false);
  const [localPath, setLocalPath] = useState('');
  const [localRepoId, setLocalRepoId] = useState('');
  const [localTask, setLocalTask] = useState('text-classification');
  const [copyToStorage, setCopyToStorage] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<RegisteredAIModel | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const filtered = models.filter((m) => {
    if (statusFilter !== 'all' && m.status !== statusFilter) return false;
    if (search.trim()) {
      const q = search.trim().toLowerCase();
      if (
        !m.repo_id.toLowerCase().includes(q) &&
        !m.name.toLowerCase().includes(q) &&
        !(m.pipeline_task || '').toLowerCase().includes(q)
      ) {
        return false;
      }
    }
    return true;
  });

  const handleImportLocal = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    try {
      const res = await aiPlatformApi.importLocalModel({
        local_path: localPath,
        repo_id: localRepoId.trim() || undefined,
        pipeline_task: localTask,
        copy_into_storage: copyToStorage,
      });
      setNotice(`Imported local model '${res.repo_id}'.`);
      setShowImport(false);
      setLocalPath('');
      setLocalRepoId('');
      onRefresh();
    } catch (err: any) {
      setError(err.message || 'Failed to import local model');
    }
  };

  const handleDelete = async (m: RegisteredAIModel) => {
    setBusyId(m.id);
    setError(null);
    try {
      await aiPlatformApi.deleteModel(m.id);
      setConfirmDelete(null);
      setNotice(`Deleted '${m.repo_id}' from registry.`);
      onRefresh();
    } catch (err: any) {
      setError(err.message || 'Delete failed');
    } finally {
      setBusyId(null);
    }
  };

  const handleQuickLoad = async (m: RegisteredAIModel) => {
    setBusyId(m.id);
    setError(null);
    try {
      await aiPlatformApi.loadModel(m.id);
      setNotice(`Loaded '${m.repo_id}' into runtime.`);
      onRefresh();
      onGoToRuntime();
    } catch (err: any) {
      setError(err.message || 'Failed to load model');
    } finally {
      setBusyId(null);
    }
  };

  const handleDownloadMissing = async (m: RegisteredAIModel) => {
    setBusyId(m.id);
    setError(null);
    try {
      const job = await aiPlatformApi.startDownload({
        repo_id: m.repo_id,
        revision: m.active_revision || 'main',
      });
      onDownloadStarted(job.job_uuid);
    } catch (err: any) {
      setError(err.message || 'Failed to start download');
    } finally {
      setBusyId(null);
    }
  };

  const handleArchive = async (m: RegisteredAIModel) => {
    setBusyId(m.id);
    setError(null);
    setNotice(null);
    try {
      await aiPlatformApi.archiveModel(m.id);
      setNotice(`Archived '${m.repo_id}'.`);
      onRefresh();
    } catch (err: any) {
      setError(err.message || 'Archive failed');
    } finally {
      setBusyId(null);
    }
  };

  const handleRestore = async (m: RegisteredAIModel) => {
    setBusyId(m.id);
    setError(null);
    setNotice(null);
    try {
      await aiPlatformApi.restoreModel(m.id);
      setNotice(`Restored '${m.repo_id}'.`);
      onRefresh();
    } catch (err: any) {
      setError(err.message || 'Restore failed');
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-vcamp-text">Universal Model Registry</h3>
          <p className="text-xs text-vcamp-muted">
            Manage Hugging Face & local models, versions, storage consumption, and lifecycle states.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={() => setShowImport((v) => !v)}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-blue-200 bg-vcamp-secondary text-vcamp-primary text-xs font-semibold hover:bg-blue-100"
          >
            <FolderInput className="w-3.5 h-3.5" /> Import Local Model
          </button>
          <button
            onClick={onRefresh}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-vcamp-border bg-white text-xs font-semibold hover:bg-slate-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
          </button>
        </div>
      </div>

      {showImport && (
        <form
          onSubmit={handleImportLocal}
          className="rounded-xl border border-blue-200 bg-white p-4 space-y-3"
        >
          <div className="text-xs font-bold text-vcamp-text">Import Local Model Directory</div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="md:col-span-2">
              <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Local Directory Path</label>
              <input
                required
                value={localPath}
                onChange={(e) => setLocalPath(e.target.value)}
                placeholder="C:\models\my-distilbert"
                className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Primary Task</label>
              <select
                value={localTask}
                onChange={(e) => setLocalTask(e.target.value)}
                className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
              >
                {SUPPORTED_TASKS_LIST.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3 items-center">
            <div>
              <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Registry ID (optional)</label>
              <input
                value={localRepoId}
                onChange={(e) => setLocalRepoId(e.target.value)}
                placeholder="local/my-model"
                className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs"
              />
            </div>
            <label className="flex items-center gap-2 text-xs text-vcamp-text pt-4">
              <input
                type="checkbox"
                checked={copyToStorage}
                onChange={(e) => setCopyToStorage(e.target.checked)}
              />
              Copy files into managed AI storage directory
            </label>
          </div>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setShowImport(false)}
              className="px-3 py-1.5 rounded-lg border border-vcamp-border text-xs font-semibold"
            >
              Cancel
            </button>
            <button
              type="submit"
              className="px-4 py-1.5 rounded-lg bg-vcamp-primary text-white text-xs font-semibold"
            >
              Import & Verify
            </button>
          </div>
        </form>
      )}

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3">
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Filter registered models..."
          className="flex-1 min-w-[200px] px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
        />
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
        >
          <option value="all">All Statuses</option>
          {['Discovered', 'Queued', 'Downloading', 'Verifying', 'Installed', 'Loaded', 'Running', 'Archived', 'Failed', 'Unavailable'].map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
      </div>

      {error && <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">{error}</div>}
      {notice && <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-700">{notice}</div>}

      {/* Confirmation Dialog */}
      {confirmDelete && (
        <div className="p-4 rounded-xl bg-red-50 border border-red-200 flex flex-wrap items-center justify-between gap-3">
          <div className="text-xs text-red-800">
            Delete <strong>{confirmDelete.repo_id}</strong> and its installed weights from disk?
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => setConfirmDelete(null)}
              className="px-3 py-1.5 rounded-lg border border-red-200 bg-white text-xs font-semibold"
            >
              Cancel
            </button>
            <button
              onClick={() => void handleDelete(confirmDelete)}
              disabled={busyId === confirmDelete.id}
              className="px-3 py-1.5 rounded-lg bg-red-600 text-white text-xs font-semibold"
            >
              Confirm Delete
            </button>
          </div>
        </div>
      )}

      {filtered.length === 0 ? (
        <div className="rounded-xl border border-vcamp-border bg-white p-8 text-center text-xs text-vcamp-muted">
          No models match your filter. Use <strong>Model Discovery</strong> or <strong>Import Local Model</strong> to add one.
        </div>
      ) : (
        <div className="space-y-2.5">
          {filtered.map((m) => (
            <div
              key={m.id}
              className="rounded-xl border border-vcamp-border bg-white p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3"
            >
              <div className="space-y-1 min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    onClick={() => onSelectModel(m)}
                    className="text-xs font-bold text-vcamp-primary hover:underline font-mono"
                  >
                    {m.repo_id}
                  </button>
                  <span className={`px-2 py-0.5 rounded-full text-[10px] border font-semibold ${statusBadgeClass(m.status)}`}>
                    {m.status}
                  </span>
                  {m.pipeline_task && (
                    <span className="px-2 py-0.5 rounded-full text-[10px] bg-slate-100 text-slate-700 border border-slate-200">
                      {m.pipeline_task}
                    </span>
                  )}
                  <span className="px-2 py-0.5 rounded-full text-[10px] bg-slate-50 text-vcamp-muted border border-vcamp-border">
                    {m.runtime_engine}
                  </span>
                </div>
                <div className="text-[11px] text-vcamp-muted flex flex-wrap gap-3">
                  <span>Source: {m.source_type}</span>
                  <span>Revision: {m.active_revision || 'main'}</span>
                  <span>Size: {formatBytes(m.total_size_bytes)}</span>
                  <span>Versions: {m.versions.length}</span>
                  <span>Updated: {formatTs(m.updated_at)}</span>
                </div>
                {m.last_error && (
                  <div className="text-[11px] text-red-600">{m.last_error}</div>
                )}
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <button
                  onClick={() => onSelectModel(m)}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs font-semibold hover:bg-slate-50"
                >
                  <Eye className="w-3.5 h-3.5" /> Inspect
                </button>
                {(m.status === 'Discovered' || m.status === 'Failed') && m.provider === 'huggingface' && (
                  <button
                    onClick={() => void handleDownloadMissing(m)}
                    disabled={busyId === m.id}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-vcamp-primary text-white text-xs font-semibold"
                  >
                    <Download className="w-3.5 h-3.5" /> Download
                  </button>
                )}
                {m.status === 'Installed' && (
                  <button
                    onClick={() => void handleQuickLoad(m)}
                    disabled={busyId === m.id}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold disabled:opacity-50"
                  >
                    {busyId === m.id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
                    Load
                  </button>
                )}
                {m.status === 'Archived' ? (
                  <button
                    onClick={() => void handleRestore(m)}
                    disabled={busyId === m.id}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-blue-200 bg-vcamp-secondary text-vcamp-primary text-xs font-semibold"
                    title="Restore archived model"
                  >
                    <ArchiveRestore className="w-3.5 h-3.5" /> Restore
                  </button>
                ) : (
                  <button
                    onClick={() => void handleArchive(m)}
                    disabled={busyId === m.id || m.status === 'Loaded' || m.status === 'Running' || m.status === 'Downloading'}
                    className="p-1.5 rounded-lg border border-vcamp-border text-vcamp-muted hover:text-amber-700 hover:border-amber-200 disabled:opacity-30"
                    title="Archive model"
                  >
                    <Archive className="w-3.5 h-3.5" />
                  </button>
                )}
                <button
                  onClick={() => setConfirmDelete(m)}
                  disabled={m.status === 'Loaded' || m.status === 'Running' || m.status === 'Downloading'}
                  className="p-1.5 rounded-lg border border-vcamp-border text-vcamp-muted hover:text-red-600 hover:border-red-200 disabled:opacity-30"
                  title="Delete model"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
