import React, { useEffect, useState } from 'react';
import { RefreshCw, RotateCcw, XCircle } from 'lucide-react';
import { aiPlatformApi } from '../../services/aiPlatformApi';
import type { DownloadJob } from './types';
import { formatBytes, formatTs, statusBadgeClass } from './formatters';

interface Props {
  jobs: DownloadJob[];
  activeJobUuid: string | null;
  onRefresh: () => void;
}

export const ModelDownloadsTab: React.FC<Props> = ({ jobs, activeJobUuid, onRefresh }) => {
  const [liveJobs, setLiveJobs] = useState<Record<string, DownloadJob>>({});
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const active = jobs.filter((j) => ['Queued', 'Downloading', 'Verifying'].includes(j.status));
    const watchIds = Array.from(new Set([...active.map((j) => j.job_uuid), ...(activeJobUuid ? [activeJobUuid] : [])]));
    if (watchIds.length === 0) return;

    const cleanups = watchIds.map((uuid) =>
      aiPlatformApi.streamDownloadProgress(
        uuid,
        (updated) => {
          setLiveJobs((prev) => ({ ...prev, [updated.job_uuid]: updated }));
          if (['Completed', 'Failed', 'Cancelled'].includes(updated.status)) {
            onRefresh();
          }
        },
        () => onRefresh()
      )
    );

    const timer = setInterval(() => onRefresh(), 3000);
    return () => {
      cleanups.forEach((c) => c());
      clearInterval(timer);
    };
  }, [jobs.map((j) => `${j.job_uuid}:${j.status}`).join(','), activeJobUuid]);

  const mergedJobs = jobs.map((j) => liveJobs[j.job_uuid] || j);

  const handleCancel = async (jobUuid: string) => {
    setError(null);
    try {
      const updated = await aiPlatformApi.cancelDownload(jobUuid);
      setLiveJobs((prev) => ({ ...prev, [jobUuid]: updated }));
      onRefresh();
    } catch (err: any) {
      setError(err.message || 'Failed to cancel download');
    }
  };

  const handleRetry = async (jobUuid: string) => {
    setError(null);
    try {
      const updated = await aiPlatformApi.retryDownload(jobUuid);
      setLiveJobs((prev) => ({ ...prev, [updated.job_uuid]: updated }));
      onRefresh();
    } catch (err: any) {
      setError(err.message || 'Failed to retry download');
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-vcamp-text">Model Downloads & Verification</h3>
          <p className="text-xs text-vcamp-muted">
            Background Hugging Face downloads with live progress streaming, disk checks, and SHA-256 verification.
          </p>
        </div>
        <button
          onClick={onRefresh}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-vcamp-border bg-white text-xs font-semibold hover:bg-slate-50"
        >
          <RefreshCw className="w-3.5 h-3.5" /> Refresh
        </button>
      </div>

      {error && <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">{error}</div>}

      {mergedJobs.length === 0 ? (
        <div className="rounded-xl border border-vcamp-border bg-white p-8 text-center text-xs text-vcamp-muted">
          No download jobs yet. Start a download from <strong>Model Discovery</strong>.
        </div>
      ) : (
        <div className="space-y-3">
          {mergedJobs.map((j) => {
            const isActive = ['Queued', 'Downloading', 'Verifying'].includes(j.status);
            return (
              <div key={j.job_uuid} className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs font-bold text-vcamp-text">{j.repo_id}</span>
                    <span className="text-[11px] text-vcamp-muted">({j.revision})</span>
                    <span className={`px-2 py-0.5 rounded-full text-[10px] border font-semibold ${statusBadgeClass(j.status)}`}>
                      {j.status}
                    </span>
                  </div>
                  <div className="flex items-center gap-2">
                    {isActive && (
                      <button
                        onClick={() => void handleCancel(j.job_uuid)}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-red-200 text-red-700 text-xs font-semibold hover:bg-red-50"
                      >
                        <XCircle className="w-3.5 h-3.5" /> Cancel
                      </button>
                    )}
                    {(j.status === 'Failed' || j.status === 'Cancelled') && (
                      <button
                        onClick={() => void handleRetry(j.job_uuid)}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-blue-200 bg-vcamp-secondary text-vcamp-primary text-xs font-semibold"
                      >
                        <RotateCcw className="w-3.5 h-3.5" /> Retry
                      </button>
                    )}
                  </div>
                </div>

                {/* Progress Bar */}
                <div className="w-full h-2 rounded-full bg-slate-100 overflow-hidden">
                  <div
                    className={`h-full transition-all duration-300 ${
                      j.status === 'Failed' ? 'bg-red-500' : j.status === 'Completed' ? 'bg-emerald-500' : 'bg-vcamp-primary'
                    }`}
                    style={{ width: `${Math.min(100, Math.max(0, j.progress_pct))}%` }}
                  />
                </div>

                <div className="flex flex-wrap justify-between gap-2 text-[11px] text-vcamp-muted">
                  <span>
                    {j.progress_pct.toFixed(1)}% • Files: {j.completed_files}/{j.total_files} •{' '}
                    {formatBytes(j.downloaded_bytes)} / {formatBytes(j.total_bytes)}
                    {j.current_file ? ` • Current: ${j.current_file}` : ''}
                  </span>
                  <span>
                    {j.duration_seconds ? `Duration: ${j.duration_seconds}s • ` : ''}
                    {formatTs(j.created_at)}
                  </span>
                </div>

                {j.error_message && (
                  <div className="text-[11px] text-red-700 bg-red-50 border border-red-200 rounded-lg px-2.5 py-1.5">
                    {j.error_message}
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
