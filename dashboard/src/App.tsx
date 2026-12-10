import React, { Suspense, lazy, useEffect, useMemo, useState } from 'react';
import { useAuthStore } from './stores/authStore';
import { LoginModal } from './components/LoginModal';
import {
  Users,
  HeartHandshake,
  HelpCircle,
  Bell,
  Clock,
  LogOut,
  Briefcase,
  Gauge,
  ShieldCheck,
  Cpu,
} from 'lucide-react';

const EmployeeManagementModule = lazy(() =>
  import('./components/EmployeeManagementModule').then((m) => ({ default: m.EmployeeManagementModule }))
);
const HRAttendanceModule = lazy(() =>
  import('./components/HRAttendanceModule').then((m) => ({ default: m.HRAttendanceModule }))
);
const HRTeamManagementModule = lazy(() =>
  import('./components/HRTeamManagementModule').then((m) => ({ default: m.HRTeamManagementModule }))
);
const QuestionManagementModule = lazy(() =>
  import('./components/QuestionManagementModule').then((m) => ({ default: m.QuestionManagementModule }))
);
const SentimentAnalyticsModule = lazy(() =>
  import('./components/SentimentAnalyticsModule').then((m) => ({ default: m.SentimentAnalyticsModule }))
);
const RemindersManagementModule = lazy(() =>
  import('./components/RemindersManagementModule').then((m) => ({ default: m.RemindersManagementModule }))
);
const AdminTelemetryModule = lazy(() =>
  import('./components/AdminTelemetryModule').then((m) => ({ default: m.AdminTelemetryModule }))
);
const AdminSessionActivityModule = lazy(() =>
  import('./components/AdminSessionActivityModule').then((m) => ({ default: m.AdminSessionActivityModule }))
);
const AIModelConsoleModule = lazy(() =>
  import('./components/AIModelConsoleModule').then((m) => ({ default: m.AIModelConsoleModule }))
);
const EmployeeCharacterDashboard = lazy(() =>
  import('./components/EmployeeCharacterDashboard').then((m) => ({ default: m.EmployeeCharacterDashboard }))
);

const ModuleFallback: React.FC = () => (
  <div className="py-16 flex flex-col items-center justify-center gap-3 text-xs text-vcamp-muted">
    <div className="w-7 h-7 rounded-full border-2 border-vcamp-primary border-t-transparent animate-spin" />
    <span>Loading module...</span>
  </div>
);

export const App: React.FC = () => {
  const { isAuthenticated, employee, logout, checkAuth } = useAuthStore();
  const isAdmin = employee?.role === 'ADMIN' || employee?.role === 'SUPER_ADMIN';
  const isHR = employee?.role === 'HR';
  const dashboardMode: 'admin' | 'hr' | 'employee' = isAdmin ? 'admin' : isHR ? 'hr' : 'employee';

  const [activeTab, setActiveTab] = useState<string>('telemetry');
  const [showLoginModal, setShowLoginModal] = useState(false);

  useEffect(() => {
    checkAuth().then((authed) => {
      if (!authed) {
        setShowLoginModal(true);
      }
    });

    const handleUnauthorized = () => {
      setShowLoginModal(true);
    };
    window.addEventListener('vcamp:dashboard-unauthorized', handleUnauthorized);
    return () => window.removeEventListener('vcamp:dashboard-unauthorized', handleUnauthorized);
  }, []);

  // Enforce strict role-based URL redirection (/admin, /hr, /employee)
  useEffect(() => {
    if (!isAuthenticated || !employee) return;
    const targetPath = `/${dashboardMode}`;
    if (window.location.pathname !== targetPath) {
      window.history.replaceState(null, '', targetPath);
    }
  }, [isAuthenticated, employee, dashboardMode]);

  const navItems = useMemo(() => {
    if (dashboardMode === 'admin') {
      return [
        { id: 'telemetry', label: 'RPM, Rate Limits & Scaling', icon: Gauge },
        { id: 'ai-platform', label: 'AI Model Console', icon: Cpu },
        { id: 'sessions', label: 'Packet Logs & Sessions', icon: ShieldCheck },
        { id: 'employees', label: 'User & Role Management', icon: Users },
        { id: 'hr-teams', label: 'Team Management', icon: Briefcase },
        { id: 'attendance', label: 'Attendance & Overtime', icon: Clock },
        { id: 'sentiment', label: 'Wellbeing Monitoring', icon: HeartHandshake },
        { id: 'questions', label: 'AI Question Management', icon: HelpCircle },
        { id: 'reminders', label: 'Reminders & Alerts', icon: Bell },
      ];
    }
    if (dashboardMode === 'hr') {
      return [
        { id: 'hr-teams', label: 'HR Overview & Teams', icon: Briefcase },
        { id: 'employees', label: 'Employee Filters & Directory', icon: Users },
        { id: 'attendance', label: 'Attendance & Overtime', icon: Clock },
        { id: 'sentiment', label: 'Wellbeing Monitoring', icon: HeartHandshake },
        { id: 'questions', label: 'AI Question Management', icon: HelpCircle },
        { id: 'reminders', label: 'Reminders & Alerts', icon: Bell },
      ];
    }
    return [];
  }, [dashboardMode]);

  useEffect(() => {
    if (navItems.length > 0) {
      const validIds = new Set(navItems.map((i) => i.id));
      if (!validIds.has(activeTab)) {
        setActiveTab(navItems[0].id);
      }
    }
  }, [navItems, activeTab]);

  const portalTitle =
    dashboardMode === 'admin'
      ? 'VDart Companion (VCamp) Admin Console'
      : dashboardMode === 'hr'
      ? 'VDart Companion (VCamp) HR Console'
      : 'VDart Companion (VCamp) Employee Portal';

  const portalBadge =
    dashboardMode === 'admin' ? 'Admin Portal' : dashboardMode === 'hr' ? 'HR Portal' : 'Employee Portal';

  const portalSubtitle =
    dashboardMode === 'admin'
      ? 'RBAC Administration, Load Balancing, RPM Telemetry & Structured Session Activity'
      : dashboardMode === 'hr'
      ? 'Attendance Tracking, Wellbeing Monitoring, Employee Filters & Team Management'
      : 'Sign In, Sign Out & Companion Character Customization';

  return (
    <div className="min-h-screen bg-white text-vcamp-text flex flex-col font-sans">
      {/* Login Gate Modal */}
      <LoginModal
        isOpen={showLoginModal || !isAuthenticated}
        onSuccess={() => setShowLoginModal(false)}
      />

      {/* Top Corporate Header */}
      <header className="border-b border-vcamp-border bg-white px-6 py-3.5 flex flex-wrap items-center justify-between gap-4 relative z-10">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 rounded-xl bg-vcamp-primary flex items-center justify-center text-white font-extrabold text-lg shadow-sm">
            V
          </div>
          <div>
            <h1 className="text-base font-bold text-vcamp-text flex items-center gap-2">
              {portalTitle}
              <span className="px-2 py-0.5 rounded-full text-[10px] bg-vcamp-secondary text-vcamp-primary border border-blue-200 font-semibold uppercase tracking-wider">
                {portalBadge}
              </span>
            </h1>
            <p className="text-[11px] text-vcamp-muted">{portalSubtitle}</p>
          </div>
        </div>

        {/* User Badge & Actions */}
        <div className="flex items-center gap-3">
          {isAuthenticated && employee ? (
            <div className="flex items-center gap-2.5 bg-slate-50 border border-vcamp-border rounded-xl px-3 py-1.5 text-xs">
              <div className="w-7 h-7 rounded-lg bg-vcamp-secondary border border-blue-200 flex items-center justify-center text-vcamp-primary font-bold">
                {employee.full_name?.charAt(0) || 'U'}
              </div>
              <div className="hidden sm:block">
                <div className="font-semibold text-vcamp-text leading-tight">{employee.full_name}</div>
                <div className="text-[10px] text-vcamp-primary font-mono leading-tight">
                  {employee.employee_code ? `${employee.employee_code} • ` : ''}
                  {employee.role}
                </div>
              </div>
              <button
                onClick={() => logout()}
                className="ml-2 p-1.5 text-vcamp-muted hover:text-vcamp-error transition-colors rounded-lg hover:bg-red-50"
                title="Logout"
              >
                <LogOut className="w-4 h-4" />
              </button>
            </div>
          ) : (
            <button
              onClick={() => setShowLoginModal(true)}
              className="px-4 py-2 rounded-xl bg-vcamp-primary hover:bg-vcamp-primaryHover text-white font-semibold text-xs"
            >
              Sign In
            </button>
          )}
        </div>
      </header>

      {/* Main Layout Container */}
      {dashboardMode === 'employee' ? (
        <main className="flex-1 max-w-5xl w-full mx-auto p-4 sm:p-6">
          <Suspense fallback={<ModuleFallback />}>
            {isAuthenticated && <EmployeeCharacterDashboard />}
          </Suspense>
        </main>
      ) : (
        <div className="flex-1 max-w-7xl w-full mx-auto p-4 sm:p-6 grid grid-cols-12 gap-6">
          {/* Role-Based Navigation Sidebar */}
          <nav className="col-span-12 lg:col-span-3 flex flex-col justify-between space-y-4">
            <div className="space-y-1">
              <div className="text-[11px] font-bold text-vcamp-muted uppercase tracking-wider px-3 mb-2">
                {dashboardMode === 'admin' ? 'Admin & Platform Modules' : 'HR Modules'}
              </div>

              {navItems.map((item) => {
                const Icon = item.icon;
                const isActive = activeTab === item.id;
                return (
                  <button
                    key={item.id}
                    onClick={() => setActiveTab(item.id)}
                    className={`w-full flex items-center gap-3 px-3.5 py-2.5 rounded-xl text-xs font-semibold transition-all ${
                      isActive
                        ? 'bg-vcamp-secondary text-vcamp-primary border border-blue-200'
                        : 'text-vcamp-muted hover:text-vcamp-text hover:bg-slate-50'
                    }`}
                  >
                    <Icon className="w-4 h-4 shrink-0" />
                    <span className="truncate">{item.label}</span>
                  </button>
                );
              })}
            </div>
          </nav>

          {/* Strict Role-Gated Content Viewport */}
          <main className="col-span-12 lg:col-span-9 bg-slate-50 border border-vcamp-border rounded-2xl p-6 min-w-0">
            <Suspense fallback={<ModuleFallback />}>
              {dashboardMode === 'admin' && activeTab === 'telemetry' && <AdminTelemetryModule />}
              {dashboardMode === 'admin' && activeTab === 'ai-platform' && <AIModelConsoleModule />}
              {dashboardMode === 'admin' && activeTab === 'sessions' && <AdminSessionActivityModule />}
              {activeTab === 'employees' && <EmployeeManagementModule />}
              {activeTab === 'hr-teams' && <HRTeamManagementModule />}
              {activeTab === 'attendance' && <HRAttendanceModule />}
              {activeTab === 'sentiment' && <SentimentAnalyticsModule />}
              {activeTab === 'questions' && <QuestionManagementModule />}
              {activeTab === 'reminders' && <RemindersManagementModule />}
            </Suspense>
          </main>
        </div>
      )}
    </div>
  );
};
export default App;
