import React, { useEffect, useState } from 'react';
import { KeyRound, Loader2, Save, ShieldCheck, Trash2 } from 'lucide-react';
import { aiPlatformApi } from '../../services/aiPlatformApi';
import type { AIPlatformSettings } from './types';

interface Props {
  onUpdated: () => void;
}

export const AISettingsTab: React.FC<Props> = ({ onUpdated }) => {
  const [settingsData, setSettingsData] = useState<AIPlatformSettings | null>(null);
  const [hfToken, setHfToken] = useState('');
  const [storageDir, setStorageDir] = useState('');
  const [maxLoaded, setMaxLoaded] = useState(3);
  const [maxMemRatio, setMaxMemRatio] = useState(0.95);
  const [minFreeRam, setMinFreeRam] = useState(256);
  const [maxConcurrentDl, setMaxConcurrentDl] = useState(2);
  const [infTimeout, setInfTimeout] = useState(60);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadSettings = () => {
    aiPlatformApi
      .getSettings()
      .then((s) => {
        setSettingsData(s);
        setStorageDir(s.ai_storage_dir);
        setMaxLoaded(s.max_loaded_models);
        setMaxMemRatio(s.max_memory_ratio);
        setMinFreeRam(s.min_free_ram_mb);
        setMaxConcurrentDl(s.max_concurrent_downloads);
        setInfTimeout(s.inference_timeout_sec);
      })
      .catch((err: any) => setError(err.message || 'Failed to load AI settings'));
  };

  useEffect(() => {
    loadSettings();
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await aiPlatformApi.updateSettings({
        hf_token: hfToken.trim() || undefined,
        ai_storage_dir: storageDir.trim() || undefined,
        max_loaded_models: maxLoaded,
        max_memory_ratio: maxMemRatio,
        min_free_ram_mb: minFreeRam,
        max_concurrent_downloads: maxConcurrentDl,
        inference_timeout_sec: infTimeout,
      });
      setSettingsData(updated);
      setHfToken('');
      setNotice('AI platform settings saved securely.');
      onUpdated();
    } catch (err: any) {
      setError(err.message || 'Failed to save settings');
    } finally {
      setSaving(false);
    }
  };

  const handleClearToken = async () => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await aiPlatformApi.updateSettings({ clear_hf_token: true });
      setSettingsData(updated);
      setNotice('Stored Hugging Face token cleared.');
      onUpdated();
    } catch (err: any) {
      setError(err.message || 'Failed to clear token');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="space-y-4">
      <div>
        <h3 className="text-sm font-bold text-vcamp-text">AI Platform Settings & Security</h3>
        <p className="text-xs text-vcamp-muted">
          Configure encrypted Hugging Face token access, separated model storage directories, and memory safety bounds.
        </p>
      </div>

      {error && <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">{error}</div>}
      {notice && <div className="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-xs text-emerald-700">{notice}</div>}

      <form onSubmit={handleSave} className="rounded-xl border border-vcamp-border bg-white p-4 space-y-4">
        <div className="space-y-2">
          <div className="text-xs font-bold text-vcamp-text flex items-center gap-1.5">
            <KeyRound className="w-4 h-4 text-vcamp-primary" /> Hugging Face Hub Token (Encrypted at Rest, Write-Only)
          </div>
          <div className="text-[11px] text-vcamp-muted">
            Current Status:{' '}
            <strong>
              {settingsData?.hf_token_configured
                ? `Configured (${settingsData.hf_token_masked})`
                : 'Not configured (public repositories only)'}
            </strong>
          </div>
          <div className="flex flex-wrap gap-2">
            <input
              type="password"
              value={hfToken}
              onChange={(e) => setHfToken(e.target.value)}
              placeholder="Paste hf_... token to update"
              autoComplete="off"
              className="flex-1 min-w-[220px] px-3 py-2 rounded-lg border border-vcamp-border text-xs"
            />
            {settingsData?.hf_token_configured && (
              <button
                type="button"
                onClick={() => void handleClearToken()}
                disabled={saving}
                className="inline-flex items-center gap-1 px-3 py-2 rounded-lg border border-red-200 bg-red-50 text-red-700 text-xs font-semibold"
              >
                <Trash2 className="w-3.5 h-3.5" /> Clear Token
              </button>
            )}
          </div>
        </div>

        <div className="space-y-2 pt-2 border-t border-vcamp-border">
          <label className="block text-xs font-bold text-vcamp-text">Model Storage Root Directory</label>
          <input
            value={storageDir}
            onChange={(e) => setStorageDir(e.target.value)}
            className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs font-mono"
          />
          {settingsData?.storage_layout && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-1.5 text-[11px] text-vcamp-muted bg-slate-50 border border-vcamp-border rounded-lg p-2.5 font-mono">
              <div>cache: {settingsData.storage_layout.cache_dir}</div>
              <div>installed: {settingsData.storage_layout.installed_dir}</div>
              <div>tmp: {settingsData.storage_layout.tmp_dir}</div>
              <div>metadata: {settingsData.storage_layout.metadata_dir}</div>
            </div>
          )}
        </div>

        <div className="grid grid-cols-2 md:grid-cols-5 gap-3 pt-2 border-t border-vcamp-border">
          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Max Loaded Models</label>
            <input
              type="number"
              min={1}
              max={16}
              value={maxLoaded}
              onChange={(e) => setMaxLoaded(Number(e.target.value))}
              className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
            />
          </div>
          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Max RAM Ratio</label>
            <input
              type="number"
              step="0.05"
              min={0.3}
              max={0.95}
              value={maxMemRatio}
              onChange={(e) => setMaxMemRatio(Number(e.target.value))}
              className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
            />
          </div>
          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Min Free RAM (MB)</label>
            <input
              type="number"
              min={256}
              max={16384}
              value={minFreeRam}
              onChange={(e) => setMinFreeRam(Number(e.target.value))}
              className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
            />
          </div>
          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Concurrent Downloads</label>
            <input
              type="number"
              min={1}
              max={8}
              value={maxConcurrentDl}
              onChange={(e) => setMaxConcurrentDl(Number(e.target.value))}
              className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
            />
          </div>
          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Inference Timeout (s)</label>
            <input
              type="number"
              min={5}
              max={300}
              value={infTimeout}
              onChange={(e) => setInfTimeout(Number(e.target.value))}
              className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-vcamp-border">
          <div className="inline-flex items-center gap-1.5 text-[11px] text-vcamp-muted">
            <ShieldCheck className="w-4 h-4 text-emerald-600" />
            <code>trust_remote_code</code> execution is{' '}
            <strong>{settingsData?.trust_remote_code_allowed ? 'Allowed' : 'Disabled by Default'}</strong>
          </div>
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-vcamp-primary hover:bg-vcamp-primaryHover text-white text-xs font-semibold disabled:opacity-50"
          >
            {saving ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
            Save Settings
          </button>
        </div>
      </form>
    </div>
  );
};
