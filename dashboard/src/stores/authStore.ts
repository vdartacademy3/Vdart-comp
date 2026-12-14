import { create } from 'zustand';
import { apiClient } from '../services/apiClient';

export interface EmployeeUser {
  id: number;
  employee_code?: string | null;
  email: string;
  username: string;
  full_name: string;
  role: 'SUPER_ADMIN' | 'ADMIN' | 'HR' | 'EMPLOYEE';
  dashboard_target?: 'admin' | 'hr' | 'employee';
  session_uuid?: string | null;
  department: string;
  team?: string | null;
  project?: string | null;
}

interface AuthStore {
  isAuthenticated: boolean;
  employee: EmployeeUser | null;
  token: string | null;
  isLoading: boolean;
  error: string | null;

  login: (loginStr: string, password: string, expectedRole?: 'admin' | 'hr' | 'employee') => Promise<boolean>;
  logout: () => Promise<void>;
  checkAuth: () => Promise<boolean>;
  clearError: () => void;
}

export const useAuthStore = create<AuthStore>((set, get) => ({
  isAuthenticated: false,
  employee: null,
  token: localStorage.getItem('vcamp_dashboard_token'),
  isLoading: false,
  error: null,

  login: async (loginStr, password, expectedRole) => {
    set({ isLoading: true, error: null });
    try {
      const payload: Record<string, string> = { login: loginStr, password };
      if (expectedRole) {
        payload.expected_role = expectedRole;
      }
      const data = await apiClient.post('/auth/login', payload);
      apiClient.setToken(data.access_token);
      const user: EmployeeUser = {
        id: data.employee_id,
        employee_code: data.employee_code,
        email: data.email,
        username: data.username,
        full_name: data.full_name,
        role: data.role,
        dashboard_target: data.dashboard_target,
        session_uuid: data.session_uuid,
        department: data.department,
        team: data.team,
        project: data.project,
      };
      set({
        isAuthenticated: true,
        employee: user,
        token: data.access_token,
        isLoading: false,
        error: null,
      });
      return true;
    } catch (err: any) {
      set({ isLoading: false, error: err.message || 'Login failed' });
      return false;
    }
  },

  logout: async () => {
    try {
      await apiClient.post('/auth/logout');
    } catch {}
    apiClient.setToken(null);
    if (typeof window !== 'undefined' && window.location.pathname !== '/') {
      window.history.replaceState(null, '', '/');
    }
    set({
      isAuthenticated: false,
      employee: null,
      token: null,
      error: null,
    });
  },

  checkAuth: async () => {
    const token = apiClient.getToken();
    if (!token) {
      set({ isAuthenticated: false, employee: null });
      return false;
    }

    try {
      const me = await apiClient.get('/auth/me');
      const user: EmployeeUser = {
        id: me.id,
        employee_code: me.employee_code,
        email: me.email,
        username: me.username,
        full_name: me.full_name,
        role: me.role,
        dashboard_target: me.dashboard_target,
        department: me.department,
        team: me.team,
        project: me.project,
      };
      set({
        isAuthenticated: true,
        employee: user,
        token,
      });
      return true;
    } catch (e) {
      apiClient.setToken(null);
      set({ isAuthenticated: false, employee: null, token: null });
      return false;
    }
  },

  clearError: () => set({ error: null }),
}));
