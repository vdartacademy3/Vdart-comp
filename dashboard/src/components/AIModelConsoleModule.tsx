import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import {
  Activity,
  Cpu,
  Database,
  Download,
  FileText,
  History,
  LayoutDashboard,
  Play,
  Search,
  Settings,
} from 'lucide-react';
import { aiPlatformApi } from '../services/aiPlatformApi';
import type {
  DownloadJob,
  HFConnectivityStatus,
  RegisteredAIModel,
  ResourceMetricsPayload,
} from './ai/types';

const AIOverviewTab = lazy(() =>
  import('./ai/AIOverviewTab').then((m) => ({ default: m.AIOverviewTab }))
);
const ModelDiscoveryTab = lazy(() =>
  import('./ai/ModelDiscoveryTab').then((m) => ({ default: m.ModelDiscoveryTab }))
);
const ModelRegistryTab = lazy(() =>
  import('./ai/ModelRegistryTab').then((m) => ({ default: m.ModelRegistryTab }))
);
const ModelDownloadsTab = lazy(() =>
  import('./ai/ModelDownloadsTab').then((m) => ({ default: m.ModelDownloadsTab }))
);
const ModelDetailsView = lazy(() =>
  import('./ai/ModelDetailsView').then((m) => ({ default: m.ModelDetailsView }))
);
const RuntimeManagerTab = lazy(() =>
  import('./ai/RuntimeManagerTab').then((m) => ({ default: m.RuntimeManagerTab }))
);
const InferencePlaygroundTab = lazy(() =>
  import('./ai/InferencePlaygroundTab').then((m) => ({ default: m.InferencePlaygroundTab }))
);
const ResourceMonitorTab = lazy(() =>
  import('./ai/ResourceMonitorTab').then((m) => ({ default: m.ResourceMonitorTab }))
);
const ExecutionHistoryTab = lazy(() =>
  import('./ai/ExecutionHistoryTab').then((m) => ({ default: m.ExecutionHistoryTab }))
);
const AISettingsTab = lazy(() =>
  import('./ai/AISettingsTab').then((m) => ({ default: m.AISettingsTab }))
);

const TabSkeleton: React.FC = () => (
  <div className="space-y-3 animate-pulse py-4">
    <div className="h-5 bg-slate-200 rounded w-1/3" />
    <div className="grid grid-cols-3 gap-3">
      <div className="h-20 bg-slate-100 border border-vcamp-border rounded-xl" />
      <div className="h-20 bg-slate-100 border border-vcamp-border rounded-xl" />
      <div className="h-20 bg-slate-100 border border-vcamp-border rounded-xl" />
    </div>
    <div className="h-32 bg-slate-100 border border-vcamp-border rounded-xl" />
  </div>
);

type SubTab =
  | 'overview'
  | 'discovery'
  | 'registry'
  | 'downloads'
  | 'details'
  | 'runtime'
  | 'playground'
  | 'resources'
  | 'history'
  | 'settings';

const NAV_TABS: Array<{ id: SubTab; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { id: 'overview', label: 'AI Overview', icon: LayoutDashboard },
  { id: 'discovery', label: 'Model Discovery', icon: Search },
  { id: 'registry', label: 'Model Registry', icon: Database },
  { id: 'downloads', label: 'Model Downloads', icon: Download },
  { id: 'details', label: 'Model Details', icon: FileText },
  { id: 'runtime', label: 'Runtime Manager', icon: Cpu },
  { id: 'playground', label: 'Inference Playground', icon: Play },
  { id: 'resources', label: 'Resource Monitor', icon: Activity },
  { id: 'history', label: 'Execution History', icon: History },
  { id: 'settings', label: 'Settings', icon: Settings },
];

export const AIModelConsoleModule: React.FC = () => {
  const [subTab, setSubTab] = useState<SubTab>('overview');
  const [overviewCounts, setOverviewCounts] = useState<any>(null);
  const [connectivity, setConnectivity] = useState<HFConnectivityStatus | null>(null);
  const [resources, setResources] = useState<ResourceMetricsPayload | null>(null);
  const [recentFailures, setRecentFailures] = useState<any[]>([]);
  const [models, setModels] = useState<RegisteredAIModel[]>([]);
  const [downloads, setDownloads] = useState<DownloadJob[]>([]);
  const [activeJobUuid, setActiveJobUuid] = useState<string | null>(null);
  const [detailRepoId, setDetailRepoId] = useState<string | null>(null);
  const [detailModelId, setDetailModelId] = useState<number | null>(null);
  const [playgroundModelId, setPlaygroundModelId] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshAll = useCallback(async (takeSnapshot = false) => {
    setLoading(true);
    setError(null);
    try {
      // Reuse resources from getOverview() to avoid duplicate /api/ai/resources requests
      const [ov, reg, dl] = await Promise.all([
        aiPlatformApi.getOverview(),
        aiPlatformApi.listModels(),
        aiPlatformApi.listDownloads(),
      ]);
      setOverviewCounts(ov.counts);
      setConnectivity(ov.connectivity);
      setRecentFailures(ov.recent_failures || []);
      setModels(reg.items);
      setDownloads(dl.items);
      if (takeSnapshot) {
        const res = await aiPlatformApi.getResources(true);
        setResources(res);
      } else {
        setResources((prev) => ({
          ...ov.resources,
          history: prev?.history,
        }));
      }
    } catch (err: any) {
      setError(err.message || 'Failed to load AI Model Platform data');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshAll(false);
  }, [refreshAll]);

  // Fetch resource history lazily only when Resource Monitor tab is opened
  useEffect(() => {
    if (subTab === 'resources' && !resources?.history) {
      aiPlatformApi
        .getResources(false)
        .then((res) => setResources(res))
        .catch(() => {});
    }
  }, [subTab, resources?.history]);

  const detailRegisteredModel =
    models.find((m) => (detailModelId ? m.id === detailModelId : m.repo_id === detailRepoId)) || null;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-base font-bold text-vcamp-text">Universal AI Model Management & Execution Platform</h2>
          <p className="text-xs text-vcamp-muted">
            Centralized Hugging Face discovery, local registry, PyTorch/Transformers runtime, playground & telemetry.
          </p>
        </div>
      </div>

      {/* 10 Required Navigation Tabs */}
      <div className="flex flex-wrap gap-1.5 border-b border-vcamp-border pb-3">
        {NAV_TABS.map((t) => {
          const Icon = t.icon;
          const active = subTab === t.id;
          return (
            <button
              key={t.id}
              onClick={() => setSubTab(t.id)}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold transition-colors ${
                active
                  ? 'bg-vcamp-primary text-white shadow-sm'
                  : 'bg-white border border-vcamp-border text-vcamp-muted hover:text-vcamp-text hover:bg-slate-50'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {t.label}
            </button>
          );
        })}
      </div>

      {error && (
        <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">{error}</div>
      )}

      <Suspense fallback={<TabSkeleton />}>
        {subTab === 'overview' && (
          <AIOverviewTab
            counts={overviewCounts}
            connectivity={connectivity}
            resources={resources}
            recentFailures={recentFailures}
            loading={loading}
            onRefresh={() => void refreshAll(false)}
            onNavigate={(tab) => setSubTab(tab as SubTab)}
          />
        )}

        {subTab === 'discovery' && (
          <ModelDiscoveryTab
            connectivity={connectivity}
            onInspectModel={(repoId) => {
              setDetailRepoId(repoId);
              setDetailModelId(null);
              setSubTab('details');
            }}
            onDownloadStarted={(jobUuid) => {
              setActiveJobUuid(jobUuid);
              void refreshAll(false);
              setSubTab('downloads');
            }}
            onRegistered={() => void refreshAll(false)}
          />
        )}

        {subTab === 'registry' && (
          <ModelRegistryTab
            models={models}
            loading={loading}
            onRefresh={() => void refreshAll(false)}
            onSelectModel={(m) => {
              setDetailModelId(m.id);
              setDetailRepoId(m.repo_id);
              setSubTab('details');
            }}
            onGoToRuntime={() => setSubTab('runtime')}
            onDownloadStarted={(jobUuid) => {
              setActiveJobUuid(jobUuid);
              void refreshAll(false);
              setSubTab('downloads');
            }}
          />
        )}

        {subTab === 'downloads' && (
          <ModelDownloadsTab
            jobs={downloads}
            activeJobUuid={activeJobUuid}
            onRefresh={() => void refreshAll(false)}
          />
        )}

        {subTab === 'details' && (
          <ModelDetailsView
            repoId={detailRepoId}
            registeredModel={detailRegisteredModel}
            onBack={() => setSubTab(detailModelId ? 'registry' : 'discovery')}
            onDownloadStarted={(jobUuid) => {
              setActiveJobUuid(jobUuid);
              void refreshAll(false);
              setSubTab('downloads');
            }}
            onRefreshRegistry={() => void refreshAll(false)}
          />
        )}

        {subTab === 'runtime' && (
          <RuntimeManagerTab
            models={models}
            resources={resources}
            onRefresh={() => void refreshAll(false)}
            onOpenPlayground={(id) => {
              setPlaygroundModelId(id);
              setSubTab('playground');
            }}
          />
        )}

        {subTab === 'playground' && (
          <InferencePlaygroundTab
            models={models}
            initialModelId={playgroundModelId}
            onExecuted={() => void refreshAll(false)}
          />
        )}

        {subTab === 'resources' && (
          <ResourceMonitorTab
            resources={resources}
            loading={loading}
            onRefresh={(snap) =>
              snap
                ? void refreshAll(true)
                : void aiPlatformApi.getResources(false).then((res) => setResources(res))
            }
          />
        )}

        {subTab === 'history' && <ExecutionHistoryTab />}

        {subTab === 'settings' && <AISettingsTab onUpdated={() => void refreshAll(false)} />}
      </Suspense>
    </div>
  );
};
