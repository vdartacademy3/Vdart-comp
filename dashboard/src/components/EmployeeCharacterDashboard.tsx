import React, { useEffect, useState } from 'react';
import { apiClient } from '../services/apiClient';
import { useAuthStore } from '../stores/authStore';
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  HeartHandshake,
  Loader2,
  LogOut,
  ShieldCheck,
  Sparkles,
  UserCheck,
} from 'lucide-react';

const COMPANION_CHARACTERS = [
  {
    id: 'sheru_bhai',
    name: 'Sheru Bhai',
    subtitle: 'Default Desktop Companion (6 Actions)',
    description: 'Stylized VDart 3D companion with Mixamo skeletal animations.',
    badge: 'Default',
  },
  {
    id: 'athletic_women',
    name: 'Athletic Women',
    subtitle: 'Rigged 3D Humanoid (13 Actions)',
    description: 'Athletic female 164-bone humanoid GLB avatar with natural gestures.',
    badge: '3D GLB',
  },
  {
    id: 'athletic_man',
    name: 'Athletic Man',
    subtitle: 'Rigged 3D Humanoid (13 Actions)',
    description: 'Realistic 164-bone humanoid GLB avatar with natural animations.',
    badge: '3D GLB',
  },
  {
    id: 'vcamp_robot',
    name: 'VCamp Robot',
    subtitle: 'Procedural PBR Companion',
    description: 'Clean white & Technology Blue robotics companion with digital visor.',
    badge: 'Procedural',
  },
];

const DEFAULT_CHARACTER_ID = 'sheru_bhai';

export const EmployeeCharacterDashboard: React.FC = () => {
  const { employee, isAuthenticated, logout } = useAuthStore();
  const [selectedCharacter, setSelectedCharacter] = useState<string>(DEFAULT_CHARACTER_ID);
  const [loading, setLoading] = useState(false);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [myHistory, setMyHistory] = useState<any[]>([]);
  const [myCorrections, setMyCorrections] = useState<any[]>([]);
  const [myCheckins, setMyCheckins] = useState<any[]>([]);
  const [assistance, setAssistance] = useState<any>(null);
  const [checkActionBusy, setCheckActionBusy] = useState(false);
  const [corrForm, setCorrForm] = useState({
    attendance_date: new Date().toISOString().slice(0, 10),
    requested_status: 'Present',
    requested_working_minutes: 480,
    reason: '',
  });
  const [wbForm, setWbForm] = useState({
    mood_score: 4,
    workload_level: 3,
    stress_level: 2,
    energy_level: 4,
    optional_feedback: '',
    wants_hr_followup: false,
    is_anonymous: false,
  });

  const loadSelfServiceData = async () => {
    if (!isAuthenticated) return;
    try {
      const [hist, corrs, chk, eap] = await Promise.all([
        apiClient.get<any[]>('/attendance/my-history?limit=10').catch(() => []),
        apiClient.get<any[]>('/attendance/my-correction-requests').catch(() => []),
        apiClient.get<any>('/hr/wellbeing/my-checkins').catch(() => ({ items: [] })),
        apiClient.get('/hr/wellbeing/assistance').catch(() => null),
      ]);
      setMyHistory(Array.isArray(hist) ? hist : []);
      setMyCorrections(Array.isArray(corrs) ? corrs : []);
      setMyCheckins(Array.isArray(chk?.items) ? chk.items : []);
      if (eap) setAssistance(eap);
    } catch {}
  };

  useEffect(() => {
    if (!isAuthenticated) return;
    let cancelled = false;
    const load = async () => {
      setLoading(true);
      setError(null);
      try {
        const profile = await apiClient.get<{
          selected_character_id?: string;
          selected_avatar?: string;
        }>('/companion/profile');
        if (cancelled) return;
        const nextId = profile.selected_avatar || profile.selected_character_id || DEFAULT_CHARACTER_ID;
        setSelectedCharacter(
          COMPANION_CHARACTERS.some((c) => c.id === nextId) ? nextId : DEFAULT_CHARACTER_ID
        );
      } catch (err: any) {
        if (!cancelled) setError(err.message || 'Could not load your companion character preference.');
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    void load();
    void loadSelfServiceData();
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated, employee?.id]);

  const handleClockAction = async (mode: 'check-in' | 'check-out') => {
    setCheckActionBusy(true);
    setError(null);
    try {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
      const res = await apiClient.post(`/attendance/${mode}`, { timezone: tz });
      setNotice(
        mode === 'check-in'
          ? `Checked in at ${res.check_in_local || res.check_in_utc} (${res.timezone})`
          : `Checked out at ${res.check_out_local || res.check_out_utc} (${res.working_minutes} min worked)`
      );
      setTimeout(() => setNotice(null), 4000);
      await loadSelfServiceData();
    } catch (err: any) {
      setError(err.message || `Failed to ${mode}`);
    } finally {
      setCheckActionBusy(false);
    }
  };

  const handleSubmitCorrection = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
      await apiClient.post('/attendance/correction-requests', {
        ...corrForm,
        timezone_name: tz,
      });
      setCorrForm({ ...corrForm, reason: '' });
      setNotice('Attendance correction request submitted to HR.');
      setTimeout(() => setNotice(null), 3500);
      await loadSelfServiceData();
    } catch (err: any) {
      setError(err.message || 'Failed to submit correction request');
    }
  };

  const handleSubmitWellbeingCheckin = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await apiClient.post('/hr/wellbeing/checkins', wbForm);
      setWbForm({ ...wbForm, optional_feedback: '', wants_hr_followup: false });
      setNotice('Wellbeing check-in submitted securely.');
      setTimeout(() => setNotice(null), 3500);
      await loadSelfServiceData();
    } catch (err: any) {
      setError(err.message || 'Failed to submit wellbeing check-in');
    }
  };

  const handleSelectCharacter = async (characterId: string) => {
    setSavingId(characterId);
    setError(null);
    setNotice(null);
    try {
      await apiClient.put('/companion/profile', {
        selected_avatar: characterId,
        selected_character_id: characterId,
      });
      setSelectedCharacter(characterId);
      const label = COMPANION_CHARACTERS.find((c) => c.id === characterId)?.name || characterId;
      setNotice(`Companion character updated to "${label}".`);
      setTimeout(() => setNotice(null), 3500);
    } catch (err: any) {
      setError(err.message || 'Failed to save companion character.');
    } finally {
      setSavingId(null);
    }
  };

  const activeChar =
    COMPANION_CHARACTERS.find((c) => c.id === selectedCharacter) || COMPANION_CHARACTERS[0];

  return (
    <div className="max-w-4xl mx-auto space-y-6" data-testid="employee-minimal-dashboard">
      {/* Session Status & Logout Card */}
      <div className="bg-white border border-vcamp-border rounded-2xl p-5 shadow-sm flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-center gap-3.5">
          <div className="w-11 h-11 rounded-xl bg-vcamp-secondary border border-blue-200 flex items-center justify-center text-vcamp-primary">
            <UserCheck className="w-5 h-5" />
          </div>
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <h2 className="text-base font-bold text-vcamp-text">{employee?.full_name || 'Employee'}</h2>
              <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-700 text-[11px] font-semibold">
                <ShieldCheck className="w-3 h-3" /> Signed In
              </span>
            </div>
            <p className="text-xs text-vcamp-muted mt-0.5">
              {employee?.email} {employee?.employee_code ? `• ${employee.employee_code}` : ''} • Active Character:{' '}
              <span className="font-semibold text-vcamp-primary">{activeChar.name}</span>
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => logout()}
          data-testid="employee-logout-btn"
          className="px-4 py-2 rounded-xl bg-red-50 hover:bg-red-100 text-vcamp-error border border-red-200 text-xs font-semibold flex items-center gap-2 transition-colors"
        >
          <LogOut className="w-4 h-4" />
          <span>Logout</span>
        </button>
      </div>

      {notice && (
        <div className="p-3.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs flex items-center gap-2">
          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0" />
          <span>{notice}</span>
        </div>
      )}

      {error && (
        <div className="p-3.5 rounded-xl bg-red-50 border border-red-200 text-vcamp-error text-xs flex items-center gap-2">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Companion Character Selection */}
      <div className="bg-white border border-vcamp-border rounded-2xl p-5 sm:p-6 shadow-sm space-y-4">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <div>
            <h3 className="text-base font-bold text-vcamp-text flex items-center gap-2">
              <Sparkles className="w-5 h-5 text-vcamp-primary" />
              Companion Character Selection
            </h3>
            <p className="text-xs text-vcamp-muted mt-0.5">
              Choose your 3D companion character. Your selection syncs automatically with your desktop companion.
            </p>
          </div>
          {loading && (
            <span className="inline-flex items-center gap-1.5 text-xs text-vcamp-muted">
              <Loader2 className="w-3.5 h-3.5 animate-spin" /> Loading...
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
          {COMPANION_CHARACTERS.map((char) => {
            const isSelected = selectedCharacter === char.id;
            const isSaving = savingId === char.id;
            return (
              <div
                key={char.id}
                data-testid={`character-card-${char.id}`}
                className={`p-5 rounded-2xl border transition-all flex flex-col justify-between gap-4 ${
                  isSelected
                    ? 'border-vcamp-primary bg-vcamp-secondary/40 ring-1 ring-vcamp-primary/20'
                    : 'border-vcamp-border bg-white hover:border-blue-300'
                }`}
              >
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-sm font-bold text-vcamp-text">{char.name}</span>
                    <span
                      className={`px-2.5 py-0.5 rounded-full text-[10px] font-bold ${
                        isSelected
                          ? 'bg-vcamp-primary text-white'
                          : 'bg-slate-100 text-slate-600'
                      }`}
                    >
                      {isSelected ? 'Active Character' : char.badge}
                    </span>
                  </div>
                  <p className="text-xs font-medium text-vcamp-primary">{char.subtitle}</p>
                  <p className="text-xs text-vcamp-muted leading-relaxed">{char.description}</p>
                </div>

                <button
                  type="button"
                  disabled={loading || isSaving || isSelected}
                  onClick={() => handleSelectCharacter(char.id)}
                  data-testid={`select-character-${char.id}`}
                  className={`w-full py-2.5 rounded-xl text-xs font-semibold transition-colors flex items-center justify-center gap-2 ${
                    isSelected
                      ? 'bg-vcamp-secondary text-vcamp-primary border border-blue-200 cursor-default'
                      : 'bg-vcamp-primary hover:bg-vcamp-primaryHover text-white disabled:opacity-50'
                  }`}
                >
                  {isSaving && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  {isSelected ? 'Selected' : isSaving ? 'Saving...' : 'Switch to Character'}
                </button>
              </div>
            );
          })}
        </div>
      </div>

      {/* Employee Attendance & Correction Self-Service */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white border border-vcamp-border rounded-2xl p-6 shadow-sm space-y-4">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-base font-bold text-vcamp-text flex items-center gap-2">
                <Clock className="w-4 h-4 text-vcamp-primary" /> Daily Attendance &amp; History
              </h3>
              <p className="text-xs text-vcamp-muted">Record check-in/out using your configured timezone and review history.</p>
            </div>
            <div className="flex gap-2 shrink-0">
              <button
                type="button"
                disabled={checkActionBusy}
                onClick={() => void handleClockAction('check-in')}
                className="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold whitespace-nowrap"
              >
                Check In
              </button>
              <button
                type="button"
                disabled={checkActionBusy}
                onClick={() => void handleClockAction('check-out')}
                className="px-3 py-1.5 rounded-xl bg-vcamp-primary hover:bg-vcamp-primaryHover text-white text-xs font-semibold whitespace-nowrap"
              >
                Check Out
              </button>
            </div>
          </div>

          <div className="max-h-44 overflow-y-auto border border-slate-200 rounded-xl divide-y divide-slate-100 text-xs">
            {myHistory.map((item) => (
              <div key={item.id} className="px-3 py-2 flex items-center justify-between">
                <span className="font-mono font-medium">{item.attendance_date}</span>
                <span className="px-2 py-0.5 rounded-full bg-slate-100 text-[11px] font-semibold">{item.status}</span>
                <span className="text-vcamp-muted">{item.working_minutes} min</span>
              </div>
            ))}
            {myHistory.length === 0 && (
              <div className="p-4 text-center text-vcamp-muted">No attendance records logged yet.</div>
            )}
          </div>

          <form onSubmit={handleSubmitCorrection} className="pt-2 border-t border-slate-100 space-y-2 text-xs">
            <div className="font-bold text-vcamp-text">Request Attendance Correction ({myCorrections.length} submitted)</div>
            <div className="grid grid-cols-3 gap-2">
              <input
                type="date"
                required
                value={corrForm.attendance_date}
                onChange={(e) => setCorrForm({ ...corrForm, attendance_date: e.target.value })}
                className="px-2.5 py-1.5 rounded-lg border border-vcamp-border"
              />
              <select
                value={corrForm.requested_status}
                onChange={(e) => setCorrForm({ ...corrForm, requested_status: e.target.value })}
                className="px-2.5 py-1.5 rounded-lg border border-vcamp-border"
              >
                <option value="Present">Present</option>
                <option value="Late">Late</option>
                <option value="Half Day">Half Day</option>
                <option value="On Leave">On Leave</option>
              </select>
              <input
                type="number"
                min={0}
                max={1440}
                value={corrForm.requested_working_minutes}
                onChange={(e) => setCorrForm({ ...corrForm, requested_working_minutes: Number(e.target.value) })}
                className="px-2.5 py-1.5 rounded-lg border border-vcamp-border"
                placeholder="Minutes"
              />
            </div>
            <div className="flex gap-2">
              <input
                required
                minLength={3}
                value={corrForm.reason}
                onChange={(e) => setCorrForm({ ...corrForm, reason: e.target.value })}
                placeholder="Reason for correction (e.g. missed check-in badge sync)..."
                className="flex-1 px-2.5 py-1.5 rounded-lg border border-vcamp-border"
              />
              <button type="submit" className="px-3 py-1.5 rounded-lg bg-vcamp-primary text-white font-semibold">
                Submit Request
              </button>
            </div>
          </form>
        </div>

        {/* Employee Wellbeing Check-in & Assistance */}
        <div className="bg-white border border-vcamp-border rounded-2xl p-6 shadow-sm space-y-4">
          <div>
            <h3 className="text-base font-bold text-vcamp-text flex items-center gap-2">
              <HeartHandshake className="w-4 h-4 text-emerald-600" /> Wellbeing Check-In &amp; Support
            </h3>
            <p className="text-xs text-vcamp-muted">
              {assistance?.disclaimer || 'Self-reported check-ins support workplace wellness. Scores are not medical diagnoses.'}
            </p>
          </div>
          <form onSubmit={handleSubmitWellbeingCheckin} className="space-y-3 text-xs">
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
              {[
                { key: 'mood_score', label: 'Mood (1-5)' },
                { key: 'workload_level', label: 'Workload (1-5)' },
                { key: 'stress_level', label: 'Stress (1-5)' },
                { key: 'energy_level', label: 'Energy (1-5)' },
              ].map((f) => (
                <div key={f.key}>
                  <label className="block text-[11px] font-semibold mb-1">{f.label}</label>
                  <select
                    value={(wbForm as any)[f.key]}
                    onChange={(e) => setWbForm({ ...wbForm, [f.key]: Number(e.target.value) })}
                    className="w-full px-2 py-1.5 rounded-lg border border-vcamp-border"
                  >
                    {[1, 2, 3, 4, 5].map((n) => (
                      <option key={n} value={n}>{n}</option>
                    ))}
                  </select>
                </div>
              ))}
            </div>
            <textarea
              rows={2}
              value={wbForm.optional_feedback}
              onChange={(e) => setWbForm({ ...wbForm, optional_feedback: e.target.value })}
              placeholder="Optional feedback on workload, blockers, or support needed..."
              className="w-full px-3 py-2 rounded-lg border border-vcamp-border"
            />
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-4">
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={wbForm.is_anonymous}
                    onChange={(e) => setWbForm({
                      ...wbForm,
                      is_anonymous: e.target.checked,
                      wants_hr_followup: e.target.checked ? false : wbForm.wants_hr_followup,
                    })}
                  />
                  Submit Anonymously
                </label>
                <label className="flex items-center gap-1.5 cursor-pointer">
                  <input
                    type="checkbox"
                    disabled={wbForm.is_anonymous}
                    checked={wbForm.wants_hr_followup}
                    onChange={(e) => setWbForm({ ...wbForm, wants_hr_followup: e.target.checked })}
                  />
                  Request HR Follow-up
                </label>
              </div>
              <button type="submit" className="px-4 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-semibold">
                Save Check-In
              </button>
            </div>
          </form>
          {assistance?.support_channels && (
            <div className="p-3 rounded-xl bg-amber-50 border border-amber-200 text-[11px] text-amber-900 space-y-1">
              <div className="font-bold">Employee Assistance Program (EAP) Resources</div>
              {assistance.support_channels.map((c: any) => (
                <div key={c.title}>
                  <strong>{c.title}</strong>: {c.contact} ({c.availability})
                </div>
              ))}
            </div>
          )}
          <div className="pt-2 border-t border-slate-100 space-y-1.5 text-xs">
            <div className="font-semibold text-vcamp-text">My Wellbeing History ({myCheckins.length})</div>
            <div className="max-h-28 overflow-y-auto space-y-1">
              {myCheckins.length === 0 ? (
                <div className="text-[11px] text-vcamp-muted">No wellbeing check-ins logged yet.</div>
              ) : (
                myCheckins.map((item) => (
                  <div key={item.id} className="px-2.5 py-1.5 rounded-lg bg-slate-50 border border-slate-200 flex items-center justify-between text-[11px]">
                    <span className="font-mono">{item.checkin_date}</span>
                    <span>Mood {item.mood_score}/5 • Workload {item.workload_level}/5</span>
                    <span className="text-vcamp-muted">{item.is_anonymous ? 'Anonymous' : 'Named'}</span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
