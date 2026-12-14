import { create } from 'zustand';
import { apiClient } from '../services/apiClient';
import { isElectronApp } from '../services/desktopBridge';
import { useCompanionStore } from './companionStore';

export interface EmployeeUser {
  id: number;
  email: string;
  username: string;
  full_name: string;
  role: 'SUPER_ADMIN' | 'ADMIN' | 'HR' | 'EMPLOYEE';
  department: string;
  mode?: 'enterprise' | 'local';
}

const LOCAL_USER_KEY = 'vcamp_local_user_session';
const EXPLICIT_LOGOUT_KEY = 'vcamp_explicit_logout';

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

export const useAuthStore = create<AuthStore>((set) => ({
  isAuthenticated: false,
  employee: null,
  token: apiClient.getToken(),
  authMode: 'local',
  isLoading: false,
  error: null,

  login: async (loginStr, password) => {
    set({ isLoading: true, error: null });
    try {
      const data = await apiClient.post('/auth/login', { login: loginStr, password });
      apiClient.setToken(data.access_token);
      localStorage.removeItem(LOCAL_USER_KEY);
      localStorage.removeItem(EXPLICIT_LOGOUT_KEY);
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
      set({ isLoading: false, error: err.message || 'Unable to connect or invalid credentials' });
      return false;
    }
  },

  register: async (registerData) => {
    set({ isLoading: true, error: null });
    try {
      const data = await apiClient.post('/auth/register', registerData);
      apiClient.setToken(data.access_token);
      localStorage.removeItem(LOCAL_USER_KEY);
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
    try {
      localStorage.removeItem(EXPLICIT_LOGOUT_KEY);
      localStorage.setItem(LOCAL_USER_KEY, JSON.stringify(user));
    } catch {}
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
    try {
      localStorage.removeItem(LOCAL_USER_KEY);
      localStorage.setItem(EXPLICIT_LOGOUT_KEY, '1');
    } catch {}
    set({
      isAuthenticated: false,
      employee: null,
      token: null,
      error: null,
    });
  },

  checkAuth: async () => {
    const token = apiClient.getToken();
    if (token && token.startsWith('local_')) {
      try {
        const raw = localStorage.getItem(LOCAL_USER_KEY);
        if (raw) {
          const user = JSON.parse(raw) as EmployeeUser;
          set({ isAuthenticated: true, employee: user, token, authMode: 'local' });
          return true;
        }
      } catch {}
    }

    if (!token || token.startsWith('local_')) {
      // On first launch inside Electron desktop app, automatically start desktop companion session
      // so the 3D character (Sheru Bhai) and attendance monitoring initialize immediately without login friction.
      let explicitLogout = false;
      try {
        explicitLogout = localStorage.getItem(EXPLICIT_LOGOUT_KEY) === '1';
      } catch {}
      if (isElectronApp() && !explicitLogout) {
        const user: EmployeeUser = {
          id: 1,
          email: 'desktop@vcamp.local',
          username: 'vcamp_desktop_user',
          full_name: 'VDart Employee',
          role: 'EMPLOYEE',
          department: 'Engineering',
          mode: 'local',
        };
        const autoTok = `local_${Date.now()}`;
        apiClient.setToken(autoTok);
        try {
          localStorage.setItem(LOCAL_USER_KEY, JSON.stringify(user));
        } catch {}
        set({
          isAuthenticated: true,
          employee: user,
          token: autoTok,
          authMode: 'local',
          isLoading: false,
          error: null,
        });
        return true;
      }
      set({ isAuthenticated: false, employee: null });
      return false;
    }

    try {
      const user = await apiClient.get<EmployeeUser>('/auth/me');
      set({
        isAuthenticated: true,
        employee: { ...user, mode: 'enterprise' },
        token,
        authMode: 'enterprise',
      });
      void useCompanionStore.getState().syncFromBackendProfile();
      return true;
    } catch {
      apiClient.setToken(null);
      set({
        isAuthenticated: false,
        employee: null,
        token: null,
      });
      return false;
    }
  },

  clearError: () => set({ error: null }),
}));
