import React, { useEffect, useState } from 'react';
import { MessageList } from './MessageList';
import { MessageInput } from './MessageInput';
import { ActionControlsPanel } from '../companion/ActionControlsPanel';
import {
  animationController,
  AnimationControllerState,
  playAction,
} from '../services/animationController';
import { useCompanionStore } from '../stores/companionStore';
import { useConversationStore } from '../stores/conversationStore';
import {
  AI_PROVIDERS,
  AIProviderId,
  getSavedAIProvider,
  saveAIProvider,
} from '../services/aiProviderService';
import { X, Trash2, Cpu, Maximize2, Sparkles } from 'lucide-react';

interface ChatWindowProps {
  style?: React.CSSProperties;
  className?: string;
  embedded?: boolean;
}

export const ChatWindow: React.FC<ChatWindowProps> = ({ style, className, embedded = false }) => {
  const {
    state,
    isChatOpen,
    setIsChatOpen,
    aiModel,
    setAiModel,
    companionNickname,
    setIsDashboardOpen,
    setActiveDashboardTab,
    characterDescriptors,
    selectedCharacterId,
  } = useCompanionStore();
  const { clearMessages } = useConversationStore();

  const [showAiConfigModal, setShowAiConfigModal] = useState(false);
  const [showActionsPanel, setShowActionsPanel] = useState(true);
  const [animState, setAnimState] = useState<AnimationControllerState>(() =>
    animationController.getState()
  );

  useEffect(() => {
    return animationController.subscribe((next) => setAnimState(next));
  }, []);
  const [provider, setProvider] = useState<AIProviderId>(() => getSavedAIProvider());
  const [tempModel, setTempModel] = useState(aiModel);

  if (!embedded && !isChatOpen) return null;

  const activeBadge =
    state === 'thinking' || state === 'speaking' || state === 'listening' || state === 'confused'
      ? state.toUpperCase()
      : animState.activeState;

  const displayNickname =
    companionNickname && companionNickname !== 'VCamp' ? companionNickname : 'VCamp Assistant';

  const handleSaveConfig = () => {
    saveAIProvider(provider);
    setAiModel(tempModel);
    setShowAiConfigModal(false);
  };

  return (
    <div
      style={style}
      className={`relative rounded-2xl vcamp-card flex flex-col overflow-hidden z-50 ${
        className || 'w-80 h-[400px]'
      }`}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-2 px-3.5 py-2.5 border-b border-vcamp-border bg-white select-none shrink-0">
        <div className="flex items-center gap-2 min-w-0 flex-1">
          <span className="w-2.5 h-2.5 rounded-full bg-vcamp-primary inline-block shrink-0" />
          <span className="font-bold text-xs text-vcamp-text tracking-tight truncate">
            {displayNickname}
          </span>
          <span
            data-testid="chat-header-state"
            className="text-[10px] px-2 py-0.5 rounded-full bg-vcamp-secondary text-vcamp-primary font-semibold uppercase shrink-0 whitespace-nowrap"
          >
            {activeBadge}
          </span>
        </div>

        <div className="flex items-center gap-1 text-vcamp-muted shrink-0">
          <button
            type="button"
            onClick={() => setShowActionsPanel((prev) => !prev)}
            data-testid="chat-actions-toggle"
            aria-label="Toggle character actions"
            className={`p-1.5 rounded-lg transition-colors ${
              showActionsPanel
                ? 'bg-vcamp-primary text-white'
                : 'hover:text-vcamp-primary hover:bg-vcamp-secondary'
            }`}
            title="Character Actions"
          >
            <Sparkles className="w-3.5 h-3.5" />
          </button>

          <button
            type="button"
            onClick={() => {
              setTempModel(aiModel);
              setShowAiConfigModal(true);
            }}
            aria-label="AI Engine Mode"
            className="p-1.5 hover:text-vcamp-primary hover:bg-vcamp-secondary rounded-lg transition-colors"
            title="AI Engine Mode"
          >
            <Cpu className="w-3.5 h-3.5" />
          </button>

          {!embedded && (
            <button
              type="button"
              onClick={() => {
                setActiveDashboardTab('companion');
                setIsDashboardOpen(true);
              }}
              aria-label="Open My Companion"
              className="p-1.5 hover:text-vcamp-primary hover:bg-vcamp-secondary rounded-lg transition-colors"
              title="Open My Companion"
            >
              <Maximize2 className="w-3.5 h-3.5" />
            </button>
          )}

          <button
            type="button"
            onClick={clearMessages}
            aria-label="Clear Conversation"
            className="p-1.5 hover:text-vcamp-error hover:bg-red-50 rounded-lg transition-colors"
            title="Clear Conversation"
          >
            <Trash2 className="w-3.5 h-3.5" />
          </button>

          {!embedded && (
            <button
              type="button"
              onClick={() => setIsChatOpen(false)}
              aria-label="Collapse Chat"
              className="p-1.5 hover:text-vcamp-text hover:bg-slate-100 rounded-lg transition-colors"
              title="Collapse Chat"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {/* Backend-Managed AI Mode Popover */}
      {showAiConfigModal && (
        <div className="absolute inset-0 bg-white z-50 p-4 flex flex-col justify-center space-y-3 overflow-y-auto">
          <h3 className="text-sm font-bold text-vcamp-text flex items-center gap-1.5">
            <Cpu className="w-4 h-4 text-vcamp-primary" /> VCamp AI Engine
          </h3>

          <div className="space-y-2.5 text-xs">
            <div>
              <label className="block font-semibold text-vcamp-text mb-1">Provider</label>
              <select
                value={provider}
                onChange={(e) => {
                  const next = e.target.value as AIProviderId;
                  setProvider(next);
                  const found = AI_PROVIDERS.find((p) => p.id === next);
                  if (found) {
                    setTempModel(found.models[0]?.id || tempModel);
                  }
                }}
                className="w-full bg-white border border-vcamp-border rounded-lg p-2 text-vcamp-text outline-none focus:border-vcamp-primary"
              >
                {AI_PROVIDERS.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </div>

            {provider !== 'offline' && (
              <div className="p-2.5 rounded-lg bg-slate-50 border border-vcamp-border space-y-1">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-vcamp-text">Hosted Model</span>
                  <span className="font-mono text-[11px] text-vcamp-primary">{tempModel}</span>
                </div>
                <p className="text-[10px] text-vcamp-muted leading-relaxed">
                  AI authentication and inference run securely on the VCamp backend with rate limiting.
                </p>
              </div>
            )}
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={() => setShowAiConfigModal(false)}
              className="px-3 py-1.5 text-xs text-vcamp-muted hover:text-vcamp-text"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={handleSaveConfig}
              className="px-3 py-1.5 text-xs bg-vcamp-primary hover:bg-vcamp-primaryHover text-white rounded-lg font-semibold"
            >
              Save
            </button>
          </div>
        </div>
      )}

      {showActionsPanel && (
        <div className="p-2.5 bg-slate-50 border-b border-vcamp-border space-y-1.5 shrink-0 max-h-[144px] overflow-y-auto">
          <div className="flex items-center justify-between text-[10px] font-semibold text-vcamp-muted px-0.5">
            <span>CHARACTER ACTIONS</span>
            <div className="flex items-center gap-2">
              <span className="text-vcamp-primary font-mono">{animState.activeState}</span>
              <button
                type="button"
                onClick={() => setShowActionsPanel(false)}
                className="text-[10px] text-vcamp-muted hover:text-vcamp-primary underline"
              >
                Hide
              </button>
            </div>
          </div>
          {selectedCharacterId !== 'vcamp_robot' ? (
            <ActionControlsPanel
              compact
              activeState={animState.activeState}
              descriptors={characterDescriptors}
              onSelectAction={(_state, actionKey) =>
                playAction(actionKey, { source: 'studio', loopOverride: 'auto' })
              }
            />
          ) : (
            <p
              data-testid="robot-actions-notice"
              className="text-[10px] text-vcamp-muted text-center py-2 px-2 rounded-xl bg-white border border-vcamp-border"
            >
              VCamp Robot uses automatic procedural expressions rather than GLB skeletal actions.
            </p>
          )}
        </div>
      )}

      <MessageList />
      <MessageInput />
    </div>
  );
};
