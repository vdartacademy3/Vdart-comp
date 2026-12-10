import { apiClient } from './apiClient';

const inFlightGets = new Map<string, Promise<unknown>>();

function dedupedGet<T>(url: string, signal?: AbortSignal): Promise<T> {
  if (signal) {
    return apiClient.get<T>(url, signal);
  }
  const existing = inFlightGets.get(url);
  if (existing) {
    return existing as Promise<T>;
  }
  const p = apiClient.get<T>(url).finally(() => {
    inFlightGets.delete(url);
  });
  inFlightGets.set(url, p);
  return p;
}

export interface LogsOverviewResponse {
  window_hours: number;
  summary: {
    total_requests: number;
    successful_requests: number;
    failed_requests: number;
    avg_response_time_ms: number;
    p95_response_time_ms: number;
    active_sessions: number;
    open_errors: number;
    recent_errors_count: number;
    activities_count: number;
  };
  client_breakdown: Record<string, number>;
  top_modules: Array<{ module: string; requests: number }>;
  recent_errors: SystemErrorLogItem[];
  retention_policy: {
    request_logs_days: number;
    activity_logs_days: number;
    error_logs_days: number;
    session_logs_days: number;
  };
}

export interface ApiRequestLogItem {
  id: number;
  request_id: string;
  user_id: number | null;
  username: string | null;
  employee_code: string | null;
  session_uuid: string | null;
  http_method: string;
  endpoint: string;
  module_name: string;
  status_code: number;
  processing_status: string;
  error_category: string | null;
  client_type: string;
  ip_address: string;
  duration_ms: number;
  request_timestamp: string | null;
  response_timestamp: string | null;
}

export interface EmployeeActivityLogItem {
  id: number;
  activity_uuid: string;
  user_id: number | null;
  username: string | null;
  email: string | null;
  employee_code: string | null;
  user_role: string | null;
  activity_type: string;
  activity_category: string;
  module_name: string;
  source_app: string;
  action_status: string;
  request_id: string | null;
  session_uuid: string | null;
  summary: string | null;
  metadata: Record<string, any> | null;
  created_at: string | null;
}

export interface ManagedSessionItem {
  id: number;
  session_uuid: string | null;
  employee_id: number;
  employee_code: string | null;
  username: string | null;
  email: string | null;
  full_name: string | null;
  role: string | null;
  device_info: string | null;
  ip_address: string | null;
  user_agent: string | null;
  status: 'active' | 'revoked' | 'expired';
  is_revoked: boolean;
  created_at: string | null;
  last_seen_at: string | null;
  expires_at: string | null;
  logout_at: string | null;
  logout_reason: string | null;
}

export interface SystemErrorLogItem {
  id: number;
  error_uuid: string;
  request_id: string | null;
  user_id?: number | null;
  module_name: string;
  endpoint: string | null;
  http_method?: string | null;
  http_status: number;
  error_category: string;
  error_message: string;
  detail_summary?: string | null;
  client_type?: string;
  status: string;
  resolved_by?: number | null;
  resolved_at?: string | null;
  created_at: string | null;
}

export interface RetentionStatusResponse {
  policy: {
    request_logs_days: number;
    activity_logs_days: number;
    error_logs_days: number;
    session_logs_days: number;
    queue_enabled: boolean;
    json_log_enabled: boolean;
    max_concurrent_sessions_per_user: number;
  };
  counts: {
    api_request_logs: number;
    employee_activity_logs: number;
    system_error_logs: number;
    employee_sessions: number;
  };
}

export interface PaginatedResult<T> {
  total: number;
  limit: number;
  offset: number;
  items: T[];
  summary?: Record<string, number>;
}

function buildQuery(params: Record<string, string | number | undefined | null>): string {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v).trim() !== '' && String(v).trim() !== 'all') {
      sp.set(k, String(v).trim());
    }
  });
  const q = sp.toString();
  return q ? `?${q}` : '';
}

export const telemetryApi = {
  getOverview(hours = 24, signal?: AbortSignal) {
    return dedupedGet<LogsOverviewResponse>(`/logs/overview${buildQuery({ hours })}`, signal);
  },

  getRetention(signal?: AbortSignal) {
    return dedupedGet<RetentionStatusResponse>('/logs/retention', signal);
  },

  purgeLogs(payload: { dry_run: boolean; request_days?: number; error_days?: number }) {
    return apiClient.post('/logs/maintenance/purge', payload);
  },

  getRequestLogs(
    params: {
      request_id?: string;
      module?: string;
      http_method?: string;
      status?: string;
      client_type?: string;
      date_from?: string;
      date_to?: string;
      search?: string;
      sort_by?: string;
      sort_order?: string;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal
  ) {
    return dedupedGet<PaginatedResult<ApiRequestLogItem>>(`/logs/requests${buildQuery(params)}`, signal);
  },

  getActivityLogs(
    params: {
      activity_category?: string;
      module?: string;
      action_status?: string;
      source_app?: string;
      request_id?: string;
      date_from?: string;
      date_to?: string;
      search?: string;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal
  ) {
    return dedupedGet<PaginatedResult<EmployeeActivityLogItem>>(`/logs/activity${buildQuery(params)}`, signal);
  },

  getSessions(
    params: {
      status?: string;
      search?: string;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal
  ) {
    return dedupedGet<PaginatedResult<ManagedSessionItem>>(`/sessions${buildQuery(params)}`, signal);
  },

  revokeSession(sessionUuid: string, reason = 'admin_revoked') {
    return apiClient.post(`/sessions/${encodeURIComponent(sessionUuid)}/revoke`, { reason });
  },

  getErrorLogs(
    params: {
      error_category?: string;
      module?: string;
      status?: string;
      request_id?: string;
      date_from?: string;
      date_to?: string;
      search?: string;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal
  ) {
    return dedupedGet<PaginatedResult<SystemErrorLogItem>>(`/logs/errors${buildQuery(params)}`, signal);
  },

  updateErrorStatus(errorId: number, status: 'open' | 'acknowledged' | 'resolved') {
    return apiClient.patch(`/logs/errors/${errorId}/status`, { status });
  },
};
