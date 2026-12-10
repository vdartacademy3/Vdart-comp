import React, { useEffect, useState } from 'react';
import {
  ArrowLeft,
  CheckCircle2,
  Download,
  ExternalLink,
  Loader2,
  Play,
  ShieldAlert,
} from 'lucide-react';
import { aiPlatformApi } from '../../services/aiPlatformApi';
import type { HFModelDetail, RegisteredAIModel } from './types';
import { formatBytes, formatTs, statusBadgeClass } from './formatters';

interface Props {
  repoId: string | null;
  registeredModel: RegisteredAIModel | null;
  onBack: () => void;
  onDownloadStarted: (jobUuid: string) => void;
  onRefreshRegistry: () => void;
}

export const ModelDetailsView: React.FC<Props> = ({
  repoId,
  registeredModel,
  onBack,
  onDownloadStarted,
  onRefreshRegistry,
}) => {
  const [hubDetail, setHubDetail] = useState<HFModelDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [revision, setRevision] = useState(registeredModel?.active_revision || 'main');

  const targetRepo = registeredModel?.repo_id || repoId;

  useEffect(() => {
    if (!targetRepo) return;
    if (registeredModel?.source_type === 'local_import') {
      setHubDetail(null);
      return;
    }
    setLoading(true);
    setError(null);
    aiPlatformApi
      .getHubModelDetail(targetRepo, revision)
      .then((d) => setHubDetail(d))
      .catch((err: any) => setError(err.message || 'Unable to fetch Hugging Face model details'))
      .finally(() => setLoading(false));
  }, [targetRepo, revision, registeredModel?.source_type]);

  if (!targetRepo) {
    return (
      <div className="rounded-xl border border-vcamp-border bg-white p-8 text-center text-xs text-vcamp-muted space-y-3">
        <p>Select a model from <strong>Model Discovery</strong> or <strong>Model Registry</strong> to view its full details, card, license, and files.</p>
        <button
          onClick={onBack}
          className="px-3 py-1.5 rounded-lg bg-vcamp-primary text-white text-xs font-semibold"
        >
          Back to Discovery
        </button>
      </div>
    );
  }

  const handleDownload = async () => {
    setBusy(true);
    setError(null);
    try {
      const job = await aiPlatformApi.startDownload({ repo_id: targetRepo, revision });
      onDownloadStarted(job.job_uuid);
    } catch (err: any) {
      setError(err.message || 'Download failed to start');
    } finally {
      setBusy(false);
    }
  };

  const handleActivateVersion = async (versionId: number) => {
    if (!registeredModel) return;
    setBusy(true);
    setError(null);
    try {
      await aiPlatformApi.updateModel(registeredModel.id, { active_version_id: versionId });
      setNotice('Active model version updated.');
      onRefreshRegistry();
    } catch (err: any) {
      setError(err.message || 'Failed to switch version');
    } finally {
      setBusy(false);
    }
  };

  const title = hubDetail?.repo_id || registeredModel?.repo_id || targetRepo;
  const tasks = hubDetail?.supported_tasks || registeredModel?.supported_tasks || [];
  const arch = hubDetail?.architecture || registeredModel?.architecture || '—';
  const lic = hubDetail?.license || registeredModel?.license || 'Unspecified';
  const reqs = hubDetail?.requirements || registeredModel?.metadata || {};

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <button
            onClick={onBack}
            className="p-1.5 rounded-lg border border-vcamp-border bg-white hover:bg-slate-50 text-vcamp-text"
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
          <div>
            <h3 className="text-sm font-bold text-vcamp-text font-mono flex items-center gap-2">
              {title}
              {registeredModel && (
                <span className={`px-2 py-0.5 rounded-full text-[10px] border font-sans ${statusBadgeClass(registeredModel.status)}`}>
                  {registeredModel.status}
                </span>
              )}
            </h3>
            <p className="text-xs text-vcamp-muted">
              Architecture: {arch} • License: {lic}
              {hubDetail?.commit_hash ? ` • Commit: ${hubDetail.commit_hash.slice(0, 12)}` : ''}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {hubDetail?.repository_url && (
            <a
              href={hubDetail.repository_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-vcamp-border bg-white text-xs font-semibold hover:bg-slate-50"
            >
              Hugging Face <ExternalLink className="w-3.5 h-3.5" />
            </a>
          )}
          {registeredModel?.source_type !== 'local_import' && (
            <button
              onClick={() => void handleDownload()}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-vcamp-primary hover:bg-vcamp-primaryHover text-white text-xs font-semibold disabled:opacity-50"
            >
              {busy ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Download className="w-3.5 h-3.5" />}
              Download & Install
            </button>
          )}
        </div>
      </div>

      {loading && (
        <div className="p-6 text-center text-xs text-vcamp-muted flex items-center justify-center gap-2">
          <Loader2 className="w-4 h-4 animate-spin" /> Fetching metadata from Hugging Face Hub...
        </div>
      )}
      {error && <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">{error}</div>}
      {notice && <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-700">{notice}</div>}

      {(hubDetail?.requires_trust_remote_code_warning || registeredModel?.requires_trust_remote_code) && (
        <div className="p-3 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-800 flex items-start gap-2">
          <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5" />
          <span>
            This repository includes custom Python files or <code>auto_map</code>. Automatic execution of untrusted repository code (<code>trust_remote_code</code>) is disabled by security policy.
          </span>
        </div>
      )}

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text">Supported Tasks & Requirements</div>
          <div className="flex flex-wrap gap-1.5">
            {tasks.length === 0 ? (
              <span className="text-xs text-vcamp-muted">No pipeline tasks reported</span>
            ) : (
              tasks.map((t) => (
                <span key={t} className="px-2 py-0.5 rounded-full text-[11px] bg-vcamp-secondary text-vcamp-primary border border-blue-200 font-semibold">
                  {t}
                </span>
              ))
            )}
          </div>
          <div className="text-xs text-vcamp-muted space-y-1 pt-2">
            <div>Library: <strong className="text-vcamp-text">{hubDetail?.library_name || registeredModel?.library_name || '—'}</strong></div>
            <div>Model Type: <strong className="text-vcamp-text">{reqs.model_type || '—'}</strong></div>
            <div>Max Context: <strong className="text-vcamp-text">{reqs.max_position_embeddings ?? '—'}</strong></div>
            <div>Estimated Disk: <strong className="text-vcamp-text">{formatBytes(hubDetail?.total_size_bytes ?? registeredModel?.total_size_bytes)}</strong></div>
            <div>Gated / Private: <strong className="text-vcamp-text">{(hubDetail?.gated || registeredModel?.is_gated) ? 'Gated' : 'Public'}</strong></div>
          </div>
        </div>

        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text">Intended Use & Overview</div>
          <p className="text-xs text-vcamp-muted whitespace-pre-wrap leading-relaxed max-h-48 overflow-y-auto">
            {hubDetail?.intended_use || registeredModel?.model_card_summary || 'No model card overview available from repository.'}
          </p>
        </div>
      </div>

      {/* Installed Versions */}
      {registeredModel && registeredModel.versions.length > 0 && (
        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text">Installed Versions</div>
          <div className="space-y-2">
            {registeredModel.versions.map((v) => (
              <div key={v.id} className="flex flex-wrap items-center justify-between gap-2 p-2.5 rounded-lg border border-vcamp-border bg-slate-50 text-xs">
                <div className="space-y-0.5">
                  <div className="font-mono font-semibold text-vcamp-text flex items-center gap-2">
                    {v.revision}
                    {v.is_active && (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] bg-emerald-50 text-emerald-700 border border-emerald-200 font-sans">
                        <CheckCircle2 className="w-3 h-3" /> Active
                      </span>
                    )}
                    {v.verified && (
                      <span className="text-[10px] text-blue-700 font-sans">Verified</span>
                    )}
                  </div>
                  <div className="text-[11px] text-vcamp-muted">
                    Commit: {v.commit_hash?.slice(0, 12) || '—'} • Size: {formatBytes(v.size_bytes)} • {formatTs(v.created_at)}
                  </div>
                </div>
                {!v.is_active && (
                  <button
                    onClick={() => void handleActivateVersion(v.id)}
                    disabled={busy}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-vcamp-border bg-white text-xs font-semibold hover:bg-slate-100"
                  >
                    <Play className="w-3 h-3" /> Set Active
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Repository Files */}
      {hubDetail && hubDetail.files.length > 0 && (
        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="flex items-center justify-between">
            <div className="text-xs font-bold text-vcamp-text">Repository Files ({hubDetail.files.length})</div>
            <div className="flex items-center gap-2 text-xs">
              <span className="text-vcamp-muted">Revision:</span>
              <input
                value={revision}
                onChange={(e) => setRevision(e.target.value)}
                className="px-2 py-1 rounded border border-vcamp-border font-mono text-xs w-28"
              />
            </div>
          </div>
          <div className="max-h-64 overflow-y-auto border border-vcamp-border rounded-lg">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 border-b border-vcamp-border text-[11px] text-vcamp-muted">
                <tr>
                  <th className="py-2 px-3">Filename</th>
                  <th className="py-2 px-3">Size</th>
                  <th className="py-2 px-3">SHA-256 (LFS)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-vcamp-border">
                {hubDetail.files.map((f) => (
                  <tr key={f.filename}>
                    <td className="py-1.5 px-3 font-mono text-[11px] text-vcamp-text">{f.filename}</td>
                    <td className="py-1.5 px-3 text-[11px] text-vcamp-muted">{formatBytes(f.size_bytes)}</td>
                    <td className="py-1.5 px-3 font-mono text-[10px] text-vcamp-muted">
                      {f.sha256 ? `${f.sha256.slice(0, 16)}...` : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Raw Model Card Preview */}
      {hubDetail?.model_card && (
        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text">README / Model Card</div>
          <pre className="text-[11px] text-vcamp-muted bg-slate-50 border border-vcamp-border rounded-lg p-3 max-h-64 overflow-auto whitespace-pre-wrap font-mono">
            {hubDetail.model_card}
          </pre>
        </div>
      )}
    </div>
  );
};
