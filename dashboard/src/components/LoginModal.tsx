import React, { useEffect, useState } from 'react';
import { useAuthStore } from '../stores/authStore';
import {
  ShieldCheck,
  Briefcase,
  Sparkles,
  Lock,
  User,
  AlertCircle,
  Loader2,
  ArrowLeft,
  ChevronRight,
} from 'lucide-react';

type LoginPortalRole = 'admin' | 'hr' | 'employee';

interface LoginModalProps {
  isOpen: boolean;
  onSuccess?: () => void;
}

const PORTAL_OPTIONS: Array<{
  id: LoginPortalRole;
  title: string;
  subtitle: string;
  placeholder: string;
  icon: React.ComponentType<{ className?: string }>;
  badgeClass: string;
}> = [
  {
    id: 'admin',
    title: 'Admin Login',
    subtitle: 'System administration, RBAC, RPM telemetry, load balancing & session logs',
    placeholder: 'admin',
    icon: ShieldCheck,
    badgeClass: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  },
  {
    id: 'hr',
    title: 'HR Login',
    subtitle: 'Attendance, wellbeing monitoring, employee filters & team management',
    placeholder: 'hr',
    icon: Briefcase,
    badgeClass: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  },
  {
    id: 'employee',
    title: 'Employee Login',
    subtitle: 'Session sign-in, sign-out & 3D companion character customization',
    placeholder: 'employe',
    icon: Sparkles,
    badgeClass: 'bg-[#EAF3FF] text-[#1769D2] border-blue-200',
  },
];

export const LoginModal: React.FC<LoginModalProps> = ({ isOpen, onSuccess }) => {
  const { login, isLoading, error, clearError } = useAuthStore();
  const [selectedPortal, setSelectedPortal] = useState<LoginPortalRole | null>(null);
  const [loginInput, setLoginInput] = useState('');
  const [password, setPassword] = useState('');
  const [localError, setLocalError] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) {
      setSelectedPortal(null);
      setLoginInput('');
      setPassword('');
      setLocalError(null);
    }
  }, [isOpen]);

  if (!isOpen) return null;

  const activeOption = PORTAL_OPTIONS.find((opt) => opt.id === selectedPortal) || null;

  const handleSelectPortal = (portal: LoginPortalRole) => {
    setSelectedPortal(portal);
    setLoginInput('');
    setPassword('');
    setLocalError(null);
    clearError();
  };

  const handleBackToPortals = () => {
    setSelectedPortal(null);
    setLoginInput('');
    setPassword('');
    setLocalError(null);
    clearError();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedPortal) return;
    if (!loginInput.trim() || !password.trim()) {
      setLocalError('Please enter both username and password.');
      return;
    }
    setLocalError(null);
    const ok = await login(loginInput.trim(), password, selectedPortal);
    if (ok && onSuccess) {
      onSuccess();
    }
  };

  const displayError = localError || error;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/35 backdrop-blur-sm p-4">
      <div className="w-full max-w-md bg-white border border-vcamp-border rounded-2xl shadow-xl p-6 sm:p-8 space-y-6">
        <div className="text-center space-y-2">
          <div className="inline-flex p-3 rounded-2xl bg-vcamp-secondary border border-blue-200 text-vcamp-primary mb-1">
            {activeOption ? <activeOption.icon className="w-8 h-8" /> : <ShieldCheck className="w-8 h-8" />}
          </div>
          <h2 className="text-xl font-bold text-vcamp-text">
            {activeOption ? activeOption.title : 'VDart Companion Enterprise Login'}
          </h2>
          <p className="text-xs text-vcamp-muted">
            {activeOption
              ? activeOption.subtitle
              : 'Select your role portal below to sign in to your authorized dashboard.'}
          </p>
        </div>

        {!activeOption ? (
          <div className="space-y-3" data-testid="login-role-selector">
            {PORTAL_OPTIONS.map((option) => {
              const Icon = option.icon;
              return (
                <button
                  key={option.id}
                  type="button"
                  data-testid={`login-option-${option.id}`}
                  onClick={() => handleSelectPortal(option.id)}
                  className="w-full p-4 rounded-xl border border-vcamp-border bg-white hover:border-vcamp-primary hover:bg-slate-50/70 transition-all text-left flex items-center justify-between gap-3 group"
                >
                  <div className="flex items-start gap-3">
                    <div className={`p-2.5 rounded-xl border shrink-0 ${option.badgeClass}`}>
                      <Icon className="w-5 h-5" />
                    </div>
                    <div>
                      <div className="text-sm font-bold text-vcamp-text group-hover:text-vcamp-primary transition-colors">
                        {option.title}
                      </div>
                      <div className="text-[11px] text-vcamp-muted leading-snug mt-0.5">
                        {option.subtitle}
                      </div>
                    </div>
                  </div>
                  <ChevronRight className="w-4 h-4 text-vcamp-muted group-hover:text-vcamp-primary shrink-0" />
                </button>
              );
            })}
          </div>
        ) : (
          <div className="space-y-4">
            <div className="flex items-center justify-between">
              <button
                type="button"
                onClick={handleBackToPortals}
                data-testid="login-back-btn"
                className="inline-flex items-center gap-1.5 text-xs font-semibold text-vcamp-muted hover:text-vcamp-primary transition-colors"
              >
                <ArrowLeft className="w-3.5 h-3.5" /> Switch Login Option
              </button>
              <span className={`px-2.5 py-0.5 rounded-full border text-[10px] font-bold uppercase ${activeOption.badgeClass}`}>
                {activeOption.id} portal
              </span>
            </div>

            {displayError && (
              <div
                data-testid="login-error-banner"
                className="flex items-center gap-2.5 p-3 rounded-xl bg-red-50 border border-red-200 text-vcamp-error text-xs"
              >
                <AlertCircle className="w-4 h-4 shrink-0" />
                <span>{displayError}</span>
              </div>
            )}

            <form onSubmit={handleSubmit} className="space-y-4" data-testid={`login-form-${activeOption.id}`}>
              <div>
                <label className="block text-xs font-semibold text-vcamp-text mb-1.5">
                  Username or Email
                </label>
                <div className="relative">
                  <User className="w-4 h-4 text-vcamp-muted absolute left-3.5 top-3" />
                  <input
                    type="text"
                    required
                    value={loginInput}
                    onChange={(e) => {
                      setLoginInput(e.target.value);
                      setLocalError(null);
                      clearError();
                    }}
                    placeholder={activeOption.placeholder}
                    className="w-full pl-10 pr-3.5 py-2.5 rounded-xl bg-white border border-vcamp-border focus:border-vcamp-primary text-xs text-vcamp-text placeholder-vcamp-muted outline-none"
                  />
                </div>
              </div>

              <div>
                <label className="block text-xs font-semibold text-vcamp-text mb-1.5">
                  Password
                </label>
                <div className="relative">
                  <Lock className="w-4 h-4 text-vcamp-muted absolute left-3.5 top-3" />
                  <input
                    type="password"
                    required
                    value={password}
                    onChange={(e) => {
                      setPassword(e.target.value);
                      setLocalError(null);
                      clearError();
                    }}
                    placeholder="Enter your password"
                    className="w-full pl-10 pr-3.5 py-2.5 rounded-xl bg-white border border-vcamp-border focus:border-vcamp-primary text-xs text-vcamp-text placeholder-vcamp-muted outline-none"
                  />
                </div>
              </div>

              <button
                type="submit"
                disabled={isLoading}
                data-testid="login-submit-btn"
                className="w-full py-2.5 rounded-xl bg-vcamp-primary hover:bg-vcamp-primaryHover text-white font-semibold text-xs transition-colors flex items-center justify-center gap-2 disabled:opacity-50"
              >
                {isLoading ? <Loader2 className="w-4 h-4 animate-spin" /> : `Sign In to ${activeOption.title}`}
              </button>
            </form>
          </div>
        )}
      </div>
    </div>
  );
};
