import React, { useEffect, useState } from 'react';
import { apiClient } from '../services/apiClient';
import { useAuthStore } from '../stores/authStore';
import {
  AlertCircle,
  CheckCircle2,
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
    return () => {
      cancelled = true;
    };
  }, [isAuthenticated, employee?.id]);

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
    </div>
  );
};
