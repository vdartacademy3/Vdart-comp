/// <reference types="vite/client" />
import { getBundledBackendUrl } from './desktopBridge';

const _metaEnv = (import.meta as { env?: Record<string, any> }).env || {};
const CONFIGURED_URL = (
  (_metaEnv.VCAMP_API_BASE_URL as string | undefined) ||
  _metaEnv.VITE_API_BASE_URL ||
  _metaEnv.VITE_BACKEND_URL ||
  ''
)
  .trim()
  .replace(/\/+$/, '');
const DEFAULT_BACKEND_URL =
  CONFIGURED_URL || (_metaEnv.PROD ? '' : 'http://127.0.0.1:8000/api');

const BACKEND_URL_KEY = 'vcamp_backend_url';
const TOKEN_KEY = 'vcamp_auth_token';

class ApiClient {
  private token: string | null = null;

  constructor() {
    try {
      this.token = localStorage.getItem(TOKEN_KEY);
    } catch {
      this.token = null;
    }
  }

  public getBaseUrl(): string {
    const bundledUrl = getBundledBackendUrl();
    try {
      const stored = (localStorage.getItem(BACKEND_URL_KEY) || '').trim().replace(/\/+$/, '');
      if (stored && (!bundledUrl || (!stored.includes('127.0.0.1') && !stored.includes('localhost')))) {
        return stored;
      }
      if (bundledUrl) return bundledUrl;
      return (stored || DEFAULT_BACKEND_URL).replace(/\/+$/, '');
    } catch {
      return bundledUrl || DEFAULT_BACKEND_URL;
    }
  }

  public setBaseUrl(url: string): void {
    const clean = (url || DEFAULT_BACKEND_URL).trim().replace(/\/+$/, '');
    try {
      localStorage.setItem(BACKEND_URL_KEY, clean);
    } catch {}
  }

  public setToken(token: string | null) {
    this.token = token;
    try {
      if (token) {
        localStorage.setItem(TOKEN_KEY, token);
      } else {
        localStorage.removeItem(TOKEN_KEY);
      }
    } catch {}
  }

  public getToken(): string | null {
    if (!this.token) {
      try {
        this.token = localStorage.getItem(TOKEN_KEY);
      } catch {
        this.token = null;
      }
    }
    return this.token;
  }

  public isLocalSession(): boolean {
    const tok = this.getToken();
    return !tok || tok.startsWith('local_');
  }

  public async request<T = any>(endpoint: string, options: RequestInit = {}): Promise<T> {
    const headers: Record<string, string> = {
      ...(options.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...((options.headers as Record<string, string>) || {}),
    };

    const token = this.getToken();
    if (token && !token.startsWith('local_')) {
      headers['Authorization'] = `Bearer ${token}`;
    }

    const base = this.getBaseUrl();
    if (!base) {
      throw new Error(
        'Backend API URL is not configured for production. Set VITE_API_BASE_URL when building or configure Server URL in Settings.'
      );
    }
    const url = `${base}${endpoint.startsWith('/') ? endpoint : `/${endpoint}`}`;
    const response = await fetch(url, {
      ...options,
      headers,
    });

    if (response.status === 401) {
      this.setToken(null);
      window.dispatchEvent(new CustomEvent('vcamp:auth-unauthorized'));
    }

    if (!response.ok) {
      let errorMsg = `HTTP Error ${response.status}`;
      try {
        const errorData = await response.json();
        errorMsg = errorData.detail || errorData.message || errorMsg;
      } catch {}
      throw new Error(errorMsg);
    }

    return response.json();
  }

  public get<T = any>(endpoint: string) {
    return this.request<T>(endpoint, { method: 'GET' });
  }

  public post<T = any>(endpoint: string, data?: any) {
    return this.request<T>(endpoint, {
      method: 'POST',
      body: data ? JSON.stringify(data) : undefined,
    });
  }

  public put<T = any>(endpoint: string, data?: any) {
    return this.request<T>(endpoint, {
      method: 'PUT',
      body: data ? JSON.stringify(data) : undefined,
    });
  }

  public delete<T = any>(endpoint: string) {
    return this.request<T>(endpoint, { method: 'DELETE' });
  }
}

export const apiClient = new ApiClient();
