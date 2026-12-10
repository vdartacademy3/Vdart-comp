export function formatBytes(bytes?: number | null): string {
  if (bytes === null || bytes === undefined || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  const mb = kb / 1024;
  if (mb < 1024) return `${mb.toFixed(1)} MB`;
  return `${(mb / 1024).toFixed(2)} GB`;
}

export function formatTs(iso?: string | null): string {
  if (!iso) return '—';
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export function statusBadgeClass(status?: string | null): string {
  switch ((status || '').toLowerCase()) {
    case 'loaded':
    case 'running':
    case 'completed':
    case 'success':
      return 'bg-emerald-50 text-emerald-700 border-emerald-200';
    case 'installed':
      return 'bg-blue-50 text-blue-700 border-blue-200';
    case 'downloading':
    case 'verifying':
    case 'loading':
    case 'queued':
      return 'bg-amber-50 text-amber-700 border-amber-200';
    case 'failed':
    case 'unavailable':
    case 'cancelled':
      return 'bg-red-50 text-red-700 border-red-200';
    default:
      return 'bg-slate-100 text-slate-700 border-slate-200';
  }
}

export const SUPPORTED_TASKS_LIST = [
  'text-classification',
  'sentiment-analysis',
  'text-generation',
  'summarization',
  'feature-extraction',
  'text-embeddings',
  'image-classification',
  'automatic-speech-recognition',
] as const;
