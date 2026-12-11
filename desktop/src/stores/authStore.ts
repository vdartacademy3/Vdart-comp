import { create } from 'zustand';
import { apiClient } from '../services/apiClient';
import { useCompanionStore } from './companionStore';

export interface EmployeeUser {
  id: number;
  email: string;
  username: string;
  full_name: string;
  role: 'SUPER_ADMIN' | 'ADMIN' | 'EMPLOYEE';
  department: string;
  mode?: 'enterprise' | 'local';
}

interface AuthStore {
  isAuthenticated: boolean;
  employee: EmployeeUser | null;
  token: string | null;
  authMode: 'enterprise' | 'local';
  isLoading: boolean;
  error: string | null;

  login: (loginStr: string, password: string) => Promise<boolean>;
  register: (data: {
    email: string;
    username: string;
    full_name: string;
    password: string;
    department?: string;
  }) => Promise<boolean>;
  startLocalSession: (data: { full_name: string; department?: string; email?: string }) => void;
  logout: () => Promise<void>;
  checkAuth: () => Promise<boolean>;
  clearError: () => void;
}

let boundUnauthorizedListener = false;

export const useAuthStore = create<AuthStore>((set) => {
  if (typeof window !== 'undefined' && !boundUnauthorizedListener) {
    boundUnauthorizedListener = true;
    window.addEventListener('vcamp:auth-unauthorized', () => {
      apiClient.setToken(null);
      set({
        isAuthenticated: false,
        employee: null,
        token: null,
        authMode: 'enterprise',
        error: 'Session expired. Please sign in again.',
      });
    });
  }

  return {
    isAuthenticated: false,
    employee: null,
    token: apiClient.getToken(),
    authMode: 'enterprise',
    isLoading: false,
    error: null,

    login: async (loginStr, password) => {
      set({ isLoading: true, error: null });
      try {
        const data = await apiClient.post('/auth/login', { login: loginStr, password });
        apiClient.setToken(data.access_token);
        const user: EmployeeUser = {
          id: data.employee_id,
          email: data.email,
          username: data.username,
          full_name: data.full_name,
          role: data.role,
          department: data.department,
          mode: 'enterprise',
        };
        set({
          isAuthenticated: true,
          employee: user,
          token: data.access_token,
          authMode: 'enterprise',
          isLoading: false,
          error: null,
        });
        void useCompanionStore.getState().syncFromBackendProfile();
        return true;
      } catch (err: any) {
        set({
          isLoading: false,
          error: err.message || 'Invalid credentials or unable to connect to VCamp cloud server.',
        });
        return false;
      }
    },

    register: async (registerData) => {
      set({ isLoading: true, error: null });
      try {
        const data = await apiClient.post('/auth/register', registerData);
        apiClient.setToken(data.access_token);
        const user: EmployeeUser = {
          id: data.employee_id,
          email: data.email,
          username: data.username,
          full_name: data.full_name,
          role: data.role,
          department: data.department,
          mode: 'enterprise',
        };
        set({
          isAuthenticated: true,
          employee: user,
          token: data.access_token,
          authMode: 'enterprise',
          isLoading: false,
          error: null,
        });
        void useCompanionStore.getState().syncFromBackendProfile();
        return true;
      } catch (err: any) {
        set({ isLoading: false, error: err.message || 'Registration failed' });
        return false;
      }
    },

    // Kept solely as a fallback for browser UI tests when no server is running
    startLocalSession: (data) => {
      const cleanName = data.full_name.trim() || 'Desktop User';
      const user: EmployeeUser = {
        id: 1,
        email: (data.email || 'local@vcamp.desktop').trim(),
        username: cleanName.toLowerCase().replace(/[^a-z0-9]+/g, '_') || 'desktop_user',
        full_name: cleanName,
        role: 'EMPLOYEE',
        department: (data.department || 'General').trim(),
        mode: 'local',
      };
      const localTok = `local_${Date.now()}`;
      apiClient.setToken(localTok);
      set({
        isAuthenticated: true,
        employee: user,
        token: localTok,
        authMode: 'local',
        isLoading: false,
        error: null,
      });
    },

    logout: async () => {
      const token = apiClient.getToken();
      if (token && !token.startsWith('local_')) {
        try {
          await apiClient.post('/auth/logout');
        } catch {}
      }
      apiClient.setToken(null);
      set({
        isAuthenticated: false,
        employee: null,
        token: null,
        authMode: 'enterprise',
        error: null,
      });
    },

    checkAuth: async () => {
      const token = await apiClient.hydrateToken();
      if (!token || token.startsWith('local_')) {
        set({
          isAuthenticated: false,
          employee: null,
          token: null,
          authMode: 'enterprise',
        });
        return false;
      }

      try {
        const user = await apiClient.get<EmployeeUser>('/auth/me');
        set({
          isAuthenticated: true,
          employee: { ...user, mode: 'enterprise' },
          token,
          authMode: 'enterprise',
          error: null,
        });
        void useCompanionStore.getState().syncFromBackendProfile();
        return true;
      } catch (err: any) {
        const msg = String(err?.message || '');
        const isNetworkDrop = /network|timed out|unable to reach/i.test(msg);
        if (!isNetworkDrop) {
          apiClient.setToken(null);
        }
        set({
          isAuthenticated: false,
          employee: null,
          token: isNetworkDrop ? token : null,
          authMode: 'enterprise',
          error: isNetworkDrop ? msg : 'Session expired. Please sign in again.',
        });
        return false;
      }
    },

    clearError: () => set({ error: null }),
  };
});
