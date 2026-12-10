import React, { useEffect, useRef, useState } from 'react';
import { Download, Eye, Loader2, PlusCircle, Search, ShieldAlert, Wifi, WifiOff } from 'lucide-react';
import { aiPlatformApi } from '../../services/aiPlatformApi';
import type { HFConnectivityStatus, HFModelSummary } from './types';
import { SUPPORTED_TASKS_LIST, statusBadgeClass } from './formatters';

interface Props {
  connectivity: HFConnectivityStatus | null;
  onInspectModel: (repoId: string) => void;
  onDownloadStarted: (jobUuid: string) => void;
  onRegistered: () => void;
}

export const ModelDiscoveryTab: React.FC<Props> = ({
  connectivity,
  onInspectModel,
  onDownloadStarted,
  onRegistered,
}) => {
  const [query, setQuery] = useState('distilbert');
  const [task, setTask] = useState('');
  const [library, setLibrary] = useState('transformers');
  const [framework, setFramework] = useState('');
  const [tags, setTags] = useState('');
  const [sort, setSort] = useState('downloads');
  const [page, setPage] = useState(1);
  const [items, setItems] = useState<HFModelSummary[]>([]);
  const [conn, setConn] = useState<HFConnectivityStatus | null>(connectivity);
  const [loading, setLoading] = useState(false);
  const [busyRepo, setBusyRepo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [hasSearched, setHasSearched] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const mountedRef = useRef(false);

  const runSearch = async (targetPage = page) => {
    if (abortRef.current) {
      abortRef.current.abort();
    }
    const controller = new AbortController();
    abortRef.current = controller;

    setLoading(true);
    setError(null);
    setNotice(null);
    try {
      const res = await aiPlatformApi.searchHubModels(
        {
          q: query,
          task: task || undefined,
          library: library || undefined,
          framework: framework || undefined,
          tags: tags || undefined,
          sort,
          limit: 12,
          page: targetPage,
        },
        controller.signal
      );
      if (controller.signal.aborted) return;
      setItems(res.items);
      setConn(res.connectivity);
      setPage(res.page);
      setHasSearched(true);
    } catch (err: any) {
      if (err?.name === 'AbortError') return;
      setError(err.message || 'Failed to search Hugging Face Hub');
    } finally {
      if (!controller.signal.aborted) {
        setLoading(false);
      }
    }
  };

  // 300ms debounced search when query/filters change after initial render
  useEffect(() => {
    if (!mountedRef.current) {
      mountedRef.current = true;
      return;
    }
    const timer = setTimeout(() => {
      void runSearch(1);
    }, 300);
    return () => clearTimeout(timer);
  }, [query, task, library, framework, tags, sort]);

  useEffect(() => {
    return () => abortRef.current?.abort();
  }, []);

  const handleRegister = async (repoId: string) => {
    setBusyRepo(repoId);
    setError(null);
    setNotice(null);
    try {
      await aiPlatformApi.registerModel({ repo_id: repoId, sync_from_hub: true });
      setNotice(`Registered '${repoId}' in Model Registry.`);
      onRegistered();
      await runSearch(page);
    } catch (err: any) {
      setError(err.message || `Failed to register ${repoId}`);
    } finally {
      setBusyRepo(null);
    }
  };

  const handleDownload = async (repoId: string) => {
    setBusyRepo(repoId);
    setError(null);
    setNotice(null);
    try {
      const job = await aiPlatformApi.startDownload({ repo_id: repoId, revision: 'main' });
      onDownloadStarted(job.job_uuid);
    } catch (err: any) {
      setError(err.message || `Failed to start download for ${repoId}`);
    } finally {
      setBusyRepo(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-vcamp-text">Hugging Face Model Discovery</h3>
          <p className="text-xs text-vcamp-muted">
            Debounced live search against Hugging Face Hub API with request cancellation and TTL caching.
          </p>
        </div>
        <div className="inline-flex items-center gap-1.5 text-xs px-2.5 py-1 rounded-full border border-vcamp-border bg-white">
          {(conn || connectivity)?.connected ? (
            <>
              <Wifi className="w-3.5 h-3.5 text-emerald-600" />
              <span className="text-emerald-700 font-semibold">Hub Online</span>
            </>
          ) : (
            <>
              <WifiOff className="w-3.5 h-3.5 text-red-600" />
              <span className="text-red-700 font-semibold">Hub Offline</span>
            </>
          )}
        </div>
      </div>

      {/* Search & Filter Controls */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void runSearch(1);
        }}
        className="rounded-xl border border-vcamp-border bg-white p-4 space-y-3"
      >
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <div className="md:col-span-2">
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Search Name or Keywords</label>
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="e.g. distilbert-base-uncased-finetuned-sst-2-english, gpt2, all-MiniLM"
              className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white focus:outline-none focus:border-vcamp-primary"
            />
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Task</label>
            <select
              value={task}
              onChange={(e) => setTask(e.target.value)}
              className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
            >
              <option value="">All Tasks</option>
              {SUPPORTED_TASKS_LIST.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Sort By</label>
            <select
              value={sort}
              onChange={(e) => setSort(e.target.value)}
              className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
            >
              <option value="downloads">Most Downloads</option>
              <option value="likes">Most Likes</option>
              <option value="lastModified">Recently Updated</option>
            </select>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-4 gap-3 items-end">
          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Library</label>
            <select
              value={library}
              onChange={(e) => setLibrary(e.target.value)}
              className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
            >
              <option value="">Any Library</option>
              <option value="transformers">transformers</option>
              <option value="sentence-transformers">sentence-transformers</option>
              <option value="diffusers">diffusers</option>
              <option value="timm">timm</option>
            </select>
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Framework</label>
            <select
              value={framework}
              onChange={(e) => setFramework(e.target.value)}
              className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
            >
              <option value="">Any Framework</option>
              <option value="pytorch">PyTorch</option>
              <option value="safetensors">Safetensors</option>
              <option value="onnx">ONNX</option>
            </select>
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Tags (comma-separated)</label>
            <input
              value={tags}
              onChange={(e) => setTags(e.target.value)}
              placeholder="en, sentiment, tiny"
              className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
            />
          </div>

          <button
            type="submit"
            disabled={loading}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg bg-vcamp-primary hover:bg-vcamp-primaryHover text-white text-xs font-semibold disabled:opacity-60"
          >
            {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Search className="w-3.5 h-3.5" />}
            Search Hub
          </button>
        </div>
      </form>

      {error && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">{error}</div>
      )}
      {notice && (
        <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-700">{notice}</div>
      )}

      {/* Results */}
      {loading && items.length === 0 ? (
        <div className="space-y-2.5 animate-pulse">
          {[1, 2, 3].map((k) => (
            <div key={k} className="h-16 rounded-xl border border-vcamp-border bg-white p-4" />
          ))}
        </div>
      ) : !hasSearched && items.length === 0 ? (
        <div className="rounded-xl border border-dashed border-vcamp-border bg-white p-8 text-center text-xs text-vcamp-muted">
          Enter a query or choose filters and click <strong>Search Hub</strong> to explore real models from Hugging Face.
        </div>
      ) : items.length === 0 && !loading ? (
        <div className="rounded-xl border border-vcamp-border bg-white p-8 text-center text-xs text-vcamp-muted">
          No matching repositories found for your current search filters.
        </div>
      ) : (
        <div className="space-y-2.5">
          {items.map((m) => (
            <div
              key={m.repo_id}
              className="rounded-xl border border-vcamp-border bg-white p-4 flex flex-col md:flex-row md:items-center justify-between gap-3"
            >
              <div className="space-y-1 min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <button
                    onClick={() => onInspectModel(m.repo_id)}
                    className="text-xs font-bold text-vcamp-primary hover:underline font-mono truncate"
                  >
                    {m.repo_id}
                  </button>
                  {m.pipeline_task && (
                    <span className="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-vcamp-secondary text-vcamp-primary border border-blue-200">
                      {m.pipeline_task}
                    </span>
                  )}
                  {m.library_name && (
                    <span className="px-2 py-0.5 rounded-full text-[10px] bg-slate-100 text-slate-700 border border-slate-200">
                      {m.library_name}
                    </span>
                  )}
                  {m.gated && (
                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] bg-amber-50 text-amber-700 border border-amber-200">
                      <ShieldAlert className="w-3 h-3" /> Gated
                    </span>
                  )}
                  {m.installed_status && (
                    <span className={`px-2 py-0.5 rounded-full text-[10px] border font-semibold ${statusBadgeClass(m.installed_status)}`}>
                      {m.installed_status}
                    </span>
                  )}
                </div>
                <div className="text-[11px] text-vcamp-muted flex flex-wrap gap-3">
                  <span>Publisher: {m.publisher || '—'}</span>
                  <span>Downloads: {m.downloads.toLocaleString()}</span>
                  <span>Likes: {m.likes.toLocaleString()}</span>
                  {m.license && <span>License: {m.license}</span>}
                  {m.architecture && <span>Arch: {m.architecture}</span>}
                </div>
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <button
                  onClick={() => onInspectModel(m.repo_id)}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-vcamp-border hover:bg-slate-50 text-xs font-semibold text-vcamp-text"
                >
                  <Eye className="w-3.5 h-3.5" /> Details
                </button>
                {!m.already_registered && (
                  <button
                    onClick={() => handleRegister(m.repo_id)}
                    disabled={busyRepo === m.repo_id}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-blue-200 bg-vcamp-secondary hover:bg-blue-100 text-xs font-semibold text-vcamp-primary disabled:opacity-50"
                  >
                    <PlusCircle className="w-3.5 h-3.5" /> Register
                  </button>
                )}
                <button
                  onClick={() => handleDownload(m.repo_id)}
                  disabled={busyRepo === m.repo_id}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-vcamp-primary hover:bg-vcamp-primaryHover text-white text-xs font-semibold disabled:opacity-50"
                >
                  {busyRepo === m.repo_id ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Download className="w-3.5 h-3.5" />
                  )}
                  Download
                </button>
              </div>
            </div>
          ))}

          <div className="flex items-center justify-between pt-2">
            <button
              disabled={page <= 1 || loading}
              onClick={() => void runSearch(page - 1)}
              className="px-3 py-1.5 rounded-lg border border-vcamp-border bg-white text-xs font-semibold disabled:opacity-40"
            >
              Previous
            </button>
            <span className="text-xs text-vcamp-muted">Page {page}</span>
            <button
              disabled={items.length < 12 || loading}
              onClick={() => void runSearch(page + 1)}
              className="px-3 py-1.5 rounded-lg border border-vcamp-border bg-white text-xs font-semibold disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
