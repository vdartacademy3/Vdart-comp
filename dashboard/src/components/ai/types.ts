export interface HFConnectivityStatus {
  connected: boolean;
  api_available: boolean;
  authenticated: boolean;
  auth_username: string | null;
  token_configured: boolean;
  token_masked: string;
  network_error: string | null;
  last_synced_at: string | null;
}

export interface HFModelFileInfo {
  filename: string;
  size_bytes: number | null;
  sha256: string | null;
  is_lfs: boolean;
}

export interface HFModelSummary {
  repo_id: string;
  name: string;
  publisher: string | null;
  pipeline_task: string | null;
  library_name: string | null;
  architecture: string | null;
  license: string | null;
  downloads: number;
  likes: number;
  tags: string[];
  gated: boolean;
  private: boolean;
  last_modified: string | null;
  supported_tasks: string[];
  already_registered: boolean;
  installed_status: string | null;
}

export interface HFModelDetail {
  repo_id: string;
  name: string;
  publisher: string | null;
  pipeline_task: string | null;
  supported_tasks: string[];
  library_name: string | null;
  architecture: string | null;
  license: string | null;
  downloads: number;
  likes: number;
  tags: string[];
  gated: boolean;
  private: boolean;
  revision: string;
  commit_hash: string | null;
  last_modified: string | null;
  model_card: string | null;
  intended_use: string | null;
  requirements: Record<string, any>;
  files: HFModelFileInfo[];
  total_size_bytes: number;
  repository_url: string;
  requires_trust_remote_code_warning: boolean;
  registered_model_id: number | null;
  registered_status: string | null;
}

export interface AIModelVersion {
  id: number;
  version_label: string;
  revision: string;
  commit_hash: string | null;
  local_path: string | null;
  size_bytes: number;
  checksum_sha256: string | null;
  verified: boolean;
  status: string;
  is_active: boolean;
  created_at: string | null;
}

export interface ModelConfiguration {
  runtime_engine: string;
  device: string;
  dtype: string;
  batch_size: number;
  max_sequence_length: number;
  max_new_tokens: number;
  temperature: number;
  top_p: number;
  max_concurrency: number;
}

export interface RegisteredAIModel {
  id: number;
  repo_id: string;
  provider: string;
  name: string;
  publisher: string | null;
  architecture: string | null;
  pipeline_task: string | null;
  supported_tasks: string[];
  library_name: string | null;
  runtime_engine: string;
  license: string | null;
  tags: string[];
  downloads_count: number;
  likes_count: number;
  is_gated: boolean;
  is_private: boolean;
  source_type: string;
  status: string;
  active_version_id: number | null;
  active_revision: string | null;
  local_path: string | null;
  total_size_bytes: number;
  total_size_mb: number;
  requires_trust_remote_code: boolean;
  dependencies: Record<string, any>;
  metadata: Record<string, any>;
  model_card_summary: string | null;
  last_error: string | null;
  last_synced_at: string | null;
  created_at: string | null;
  updated_at: string | null;
  versions: AIModelVersion[];
  configuration: ModelConfiguration | null;
  runtime: {
    session_uuid: string;
    status: string;
    device: string;
    dtype: string;
    runtime_engine: string;
    load_duration_ms: number | null;
    estimated_ram_mb: number | null;
    active_requests: number;
    inference_count: number;
    failure_count: number;
    loaded_at: string | null;
  } | null;
}

export interface DownloadJob {
  id: number;
  job_uuid: string;
  model_id: number;
  repo_id: string;
  revision: string;
  commit_hash: string | null;
  status: string;
  total_files: number;
  completed_files: number;
  total_bytes: number;
  downloaded_bytes: number;
  progress_pct: number;
  current_file: string | null;
  target_dir: string | null;
  error_message: string | null;
  retry_count: number;
  cancel_requested: boolean;
  started_at: string | null;
  completed_at: string | null;
  duration_seconds: number | null;
  created_at: string | null;
}

export interface ResourceMetricsPayload {
  timestamp: string;
  hardware: {
    os: string;
    arch: string;
    cpu_cores_logical: number;
    cpu_cores_physical: number;
    cpu_percent: number;
    ram_total_mb: number;
    ram_used_mb: number;
    ram_available_mb: number;
    ram_percent: number;
    gpu: {
      gpu_available: boolean;
      gpu_name: string | null;
      gpu_utilization_pct: number | null;
      vram_total_mb: number | null;
      vram_used_mb: number | null;
      status_note: string;
    };
    supported_devices: string[];
    available_engines: string[];
    torch_available: boolean;
    torch_error: string | null;
    transformers_available: boolean;
    asr_dependencies_installed: boolean;
  };
  storage: {
    root_dir: string;
    cache_dir: string;
    installed_dir: string;
    tmp_dir: string;
    metadata_dir: string;
    logs_dir: string;
    disk_total_gb: number;
    disk_free_gb: number;
    installed_mb: number;
    cache_mb: number;
    tmp_mb: number;
    total_model_storage_mb: number;
  };
  runtime: {
    loaded_models_count: number;
    active_inference_requests: number;
    inference_count_24h: number;
    inference_failures_24h: number;
    avg_inference_latency_ms: number;
    p95_inference_latency_ms: number;
    loaded_models: Array<{
      model_id: number;
      repo_id: string;
      device: string;
      dtype: string;
      runtime_engine: string;
      load_duration_ms: number;
      estimated_ram_mb: number;
      active_requests: number;
      inference_count: number;
      failure_count: number;
      avg_latency_ms: number;
      p95_latency_ms: number;
    }>;
  };
  downloads: {
    active_count: number;
    failed_count: number;
    total_jobs: number;
    active_jobs: Array<{
      job_uuid: string;
      repo_id: string;
      status: string;
      progress_pct: number;
      current_file: string | null;
    }>;
  };
  history?: Array<{
    id: number;
    cpu_percent: number;
    ram_used_mb: number;
    ram_available_mb: number;
    ram_percent: number;
    gpu_available: boolean;
    gpu_utilization_pct: number | null;
    vram_used_mb: number | null;
    disk_free_gb: number;
    model_storage_mb: number;
    loaded_models_count: number;
    active_downloads_count: number;
    active_inferences_count: number;
    captured_at: string;
  }>;
}

export interface InferenceHistoryAnalytics {
  total: number;
  success_count: number;
  failed_count: number;
  success_rate_pct: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  per_model_usage: Array<{
    repo_id: string;
    total: number;
    success: number;
    failed: number;
  }>;
}

export interface InferenceHistoryItem {
  id: number;
  request_id: string;
  model_id: number;
  repo_id: string;
  revision: string | null;
  runtime_engine: string;
  device: string;
  task: string;
  caller_module: string;
  employee_id: number | null;
  status: string;
  duration_ms: number;
  batch_size: number;
  input_char_count: number;
  input_sha256: string | null;
  input_preview: string | null;
  output_summary: any;
  confidence: number | null;
  error_message: string | null;
  created_at: string;
}

export interface AIPlatformSettings {
  hf_token_configured: boolean;
  hf_token_masked: string;
  ai_storage_dir: string;
  storage_layout: ResourceMetricsPayload['storage'];
  max_loaded_models: number;
  max_memory_ratio: number;
  min_free_ram_mb: number;
  max_concurrent_downloads: number;
  inference_timeout_sec: number;
  trust_remote_code_allowed: boolean;
}

export interface PlaygroundTestCase {
  id: number;
  name: string;
  model_id: number | null;
  task: string;
  input_payload: Record<string, any>;
  params: Record<string, any>;
  expected_label: string | null;
  created_at: string;
}
