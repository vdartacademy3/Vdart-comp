import { apiClient } from './apiClient';
import type {
  AIPlatformSettings,
  DownloadJob,
  HFConnectivityStatus,
  HFModelDetail,
  HFModelSummary,
  InferenceHistoryAnalytics,
  InferenceHistoryItem,
  ModelConfiguration,
  PlaygroundTestCase,
  RegisteredAIModel,
  ResourceMetricsPayload,
} from '../components/ai/types';

const inflightGets = new Map<string, Promise<any>>();

function dedupedGet<T>(endpoint: string, signal?: AbortSignal): Promise<T> {
  // Requests with an AbortSignal (e.g. debounced search) stay independent so aborting one doesn't cancel others
  if (signal) {
    return apiClient.get<T>(endpoint, signal);
  }
  const existing = inflightGets.get(endpoint);
  if (existing) {
    return existing as Promise<T>;
  }
  const p = apiClient.get<T>(endpoint).finally(() => {
    inflightGets.delete(endpoint);
  });
  inflightGets.set(endpoint, p);
  return p;
}

export const aiPlatformApi = {
  getOverview: () =>
    dedupedGet<{
      counts: {
        total_registered: number;
        installed_models: number;
        loaded_models: number;
        active_downloads: number;
        failed_models: number;
        inference_count_24h: number;
        inference_failures_24h: number;
      };
      connectivity: HFConnectivityStatus;
      resources: ResourceMetricsPayload;
      recent_failures: Array<{
        type: string;
        id: string;
        repo_id: string;
        task: string;
        error: string | null;
        timestamp: string;
      }>;
    }>('/ai/overview'),

  getConnectivity: (refresh = false) =>
    dedupedGet<HFConnectivityStatus>(`/ai/connectivity?refresh=${refresh ? 'true' : 'false'}`),

  searchHubModels: (
    params: {
      q?: string;
      task?: string;
      library?: string;
      framework?: string;
      tags?: string;
      sort?: string;
      limit?: number;
      page?: number;
    },
    signal?: AbortSignal
  ) => {
    const sp = new URLSearchParams();
    if (params.q?.trim()) sp.set('q', params.q.trim());
    if (params.task?.trim()) sp.set('task', params.task.trim());
    if (params.library?.trim()) sp.set('library', params.library.trim());
    if (params.framework?.trim()) sp.set('framework', params.framework.trim());
    if (params.tags?.trim()) sp.set('tags', params.tags.trim());
    if (params.sort) sp.set('sort', params.sort);
    sp.set('limit', String(params.limit ?? 15));
    sp.set('page', String(params.page ?? 1));
    return dedupedGet<{
      items: HFModelSummary[];
      page: number;
      limit: number;
      total_returned: number;
      cached: boolean;
      connectivity: HFConnectivityStatus;
    }>(`/ai/models/search?${sp.toString()}`, signal);
  },

  getHubModelDetail: (repoId: string, revision = 'main', signal?: AbortSignal) => {
    const [owner, repoName] = repoId.split('/', 2);
    return dedupedGet<HFModelDetail>(
      `/ai/models/hub/${encodeURIComponent(owner)}/${encodeURIComponent(repoName)}?revision=${encodeURIComponent(revision)}`,
      signal
    );
  },

  listModels: (params?: { status?: string; task?: string; search?: string }) => {
    const sp = new URLSearchParams();
    if (params?.status && params.status !== 'all') sp.set('status', params.status);
    if (params?.task && params.task !== 'all') sp.set('task', params.task);
    if (params?.search?.trim()) sp.set('search', params.search.trim());
    const qs = sp.toString();
    return dedupedGet<{ items: RegisteredAIModel[]; total: number }>(
      `/ai/models${qs ? `?${qs}` : ''}`
    );
  },

  listInstalledModels: (loadedOnly = false) =>
    dedupedGet<{ items: RegisteredAIModel[]; total: number }>(
      `/ai/models/installed?loaded_only=${loadedOnly ? 'true' : 'false'}`
    ),

  getModel: (modelId: number) =>
    dedupedGet<RegisteredAIModel & { runtime_live?: any }>(`/ai/models/${modelId}`),

  registerModel: (payload: {
    repo_id: string;
    revision?: string;
    runtime_engine?: string;
    sync_from_hub?: boolean;
  }) => apiClient.post<RegisteredAIModel>('/ai/models/register', payload),

  importLocalModel: (payload: {
    local_path: string;
    repo_id?: string;
    name?: string;
    pipeline_task?: string;
    runtime_engine?: string;
    revision?: string;
    copy_into_storage?: boolean;
  }) => apiClient.post<RegisteredAIModel>('/ai/models/import-local', payload),

  updateModel: (
    modelId: number,
    payload: {
      name?: string;
      pipeline_task?: string;
      supported_tasks?: string[];
      runtime_engine?: string;
      active_version_id?: number;
      sync_from_hub?: boolean;
    }
  ) => apiClient.patch<RegisteredAIModel>(`/ai/models/${modelId}`, payload),

  archiveModel: (modelId: number) =>
    apiClient.post<RegisteredAIModel>(`/ai/models/${modelId}/archive`),

  restoreModel: (modelId: number) =>
    apiClient.post<RegisteredAIModel>(`/ai/models/${modelId}/restore`),

  deleteModel: (modelId: number) =>
    apiClient.delete<{ deleted: boolean; model_id: number; repo_id: string }>(`/ai/models/${modelId}`),

  startDownload: (payload: { repo_id: string; revision?: string; runtime_engine?: string }) =>
    apiClient.post<DownloadJob>('/ai/models/download', payload),

  listDownloads: () => dedupedGet<{ items: DownloadJob[]; total: number }>('/ai/downloads'),

  getDownloadJob: (jobUuid: string) => dedupedGet<DownloadJob>(`/ai/downloads/${jobUuid}`),

  cancelDownload: (jobUuid: string) =>
    apiClient.post<DownloadJob>(`/ai/downloads/${jobUuid}/cancel`),

  retryDownload: (jobUuid: string) =>
    apiClient.post<DownloadJob>(`/ai/downloads/${jobUuid}/retry`),

  streamDownloadProgress: (
    jobUuid: string,
    onUpdate: (job: DownloadJob) => void,
    onDone?: () => void
  ): (() => void) => {
    const controller = new AbortController();
    const token = apiClient.getToken();
    const url = `${apiClient.getBaseUrl()}/ai/downloads/${encodeURIComponent(jobUuid)}/stream`;

    (async () => {
      try {
        const res = await fetch(url, {
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          signal: controller.signal,
        });
        if (!res.ok || !res.body) {
          onDone?.();
          return;
        }
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split('\n\n');
          buffer = frames.pop() || '';
          for (const frame of frames) {
            const dataLine = frame
              .split('\n')
              .find((l) => l.startsWith('data: '));
            if (dataLine) {
              try {
                const parsed = JSON.parse(dataLine.slice(6)) as DownloadJob;
                onUpdate(parsed);
              } catch {}
            }
          }
        }
      } catch {}
      onDone?.();
    })();

    return () => controller.abort();
  },

  updateModelConfig: (modelId: number, payload: Partial<ModelConfiguration>) =>
    apiClient.put<ModelConfiguration & { model_id: number }>(`/ai/models/${modelId}/config`, payload),

  loadModel: (
    modelId: number,
    payload?: { version_id?: number; device?: string; dtype?: string; runtime_engine?: string }
  ) => apiClient.post<any>(`/ai/models/${modelId}/load`, payload || {}),

  unloadModel: (modelId: number) => apiClient.post<any>(`/ai/models/${modelId}/unload`, {}),

  getModelStatus: (modelId: number) => dedupedGet<any>(`/ai/models/${modelId}/status`),

  runInference: (payload: {
    model_id?: number;
    repo_id?: string;
    task: string;
    text?: string;
    texts?: string[];
    inputs?: any;
    image_base64?: string;
    audio_base64?: string;
    parameters?: Record<string, any>;
    caller_module?: string;
    store_input?: boolean;
  }) => apiClient.post<any>('/ai/inference', payload),

  compareInference: (payload: {
    model_ids: number[];
    task: string;
    text?: string;
    texts?: string[];
    inputs?: any;
    parameters?: Record<string, any>;
    store_input?: boolean;
  }) =>
    apiClient.post<{
      task: string;
      total_models: number;
      success_count: number;
      failed_count: number;
      wall_time_ms: number;
      results: Array<{
        model_id: number;
        status: 'success' | 'failed';
        result: any | null;
        error: string | null;
      }>;
    }>('/ai/inference/compare', payload),

  runMediaInference: (modelId: number, task: string, file: File, parameters: Record<string, any>) => {
    const fd = new FormData();
    fd.append('model_id', String(modelId));
    fd.append('task', task);
    fd.append('parameters_json', JSON.stringify(parameters || {}));
    fd.append('file', file);
    return apiClient.upload<any>('/ai/inference/upload', fd);
  },

  getInferenceHistory: (params?: {
    model_id?: number;
    task?: string;
    status?: string;
    caller_module?: string;
    date_from?: string;
    date_to?: string;
    limit?: number;
    offset?: number;
  }) => {
    const sp = new URLSearchParams();
    if (params?.model_id) sp.set('model_id', String(params.model_id));
    if (params?.task && params.task !== 'all') sp.set('task', params.task);
    if (params?.status && params.status !== 'all') sp.set('status', params.status);
    if (params?.caller_module && params.caller_module !== 'all') sp.set('caller_module', params.caller_module);
    if (params?.date_from) sp.set('date_from', params.date_from);
    if (params?.date_to) sp.set('date_to', params.date_to);
    sp.set('limit', String(params?.limit ?? 50));
    sp.set('offset', String(params?.offset ?? 0));
    return dedupedGet<{
      total: number;
      analytics: InferenceHistoryAnalytics;
      items: InferenceHistoryItem[];
    }>(`/ai/inference/history?${sp.toString()}`);
  },

  listTestCases: (task?: string) =>
    dedupedGet<{ items: PlaygroundTestCase[] }>(
      `/ai/playground/test-cases${task ? `?task=${encodeURIComponent(task)}` : ''}`
    ),

  createTestCase: (payload: {
    name: string;
    model_id?: number;
    task: string;
    input_payload: Record<string, any>;
    params?: Record<string, any>;
    expected_label?: string;
  }) => apiClient.post<PlaygroundTestCase>('/ai/playground/test-cases', payload),

  deleteTestCase: (id: number) => apiClient.delete(`/ai/playground/test-cases/${id}`),

  getResources: (snapshot = false) =>
    dedupedGet<ResourceMetricsPayload>(
      `/ai/resources?snapshot=${snapshot ? 'true' : 'false'}&include_history=true`
    ),

  getSettings: () => dedupedGet<AIPlatformSettings>('/ai/settings'),

  updateSettings: (payload: {
    hf_token?: string;
    clear_hf_token?: boolean;
    ai_storage_dir?: string;
    max_loaded_models?: number;
    max_memory_ratio?: number;
    min_free_ram_mb?: number;
    max_concurrent_downloads?: number;
    inference_timeout_sec?: number;
  }) => apiClient.put<AIPlatformSettings>('/ai/settings', payload),
};
