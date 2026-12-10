import React, { useEffect, useState } from 'react';
import { BookmarkPlus, GitCompare, Loader2, Play, Trash2, Upload } from 'lucide-react';
import { aiPlatformApi } from '../../services/aiPlatformApi';
import type { PlaygroundTestCase, RegisteredAIModel } from './types';
import { SUPPORTED_TASKS_LIST } from './formatters';

interface Props {
  models: RegisteredAIModel[];
  initialModelId: number | null;
  onExecuted: () => void;
}

export const InferencePlaygroundTab: React.FC<Props> = ({
  models,
  initialModelId,
  onExecuted,
}) => {
  const installedModels = models.filter((m) => m.local_path && m.status !== 'Failed');
  const [selectedModelId, setSelectedModelId] = useState<number | ''>(initialModelId || '');
  const [compareMode, setCompareMode] = useState(false);
  const [compareModelIds, setCompareModelIds] = useState<number[]>([]);
  const [compareBatch, setCompareBatch] = useState<{
    wall_time_ms: number;
    success_count: number;
    failed_count: number;
    results: Array<{ model_id: number; status: 'success' | 'failed'; result: any; error: string | null }>;
  } | null>(null);
  const [task, setTask] = useState<string>('sentiment-analysis');
  const [textInput, setTextInput] = useState('');
  const [secondText, setSecondText] = useState('');
  const [mediaFile, setMediaFile] = useState<File | null>(null);
  const [maxNewTokens, setMaxNewTokens] = useState(80);
  const [temperature, setTemperature] = useState(0.7);
  const [maxSeqLen, setMaxSeqLen] = useState(512);
  const [storeInput, setStoreInput] = useState(false);
  const [running, setRunning] = useState(false);
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [testCases, setTestCases] = useState<PlaygroundTestCase[]>([]);
  const [caseName, setCaseName] = useState('');

  const selectedModel = installedModels.find((m) => m.id === selectedModelId) || null;

  useEffect(() => {
    if (initialModelId) {
      setSelectedModelId(initialModelId);
    } else if (!selectedModelId && installedModels.length > 0) {
      const loaded = installedModels.find((m) => m.runtime !== null) || installedModels[0];
      setSelectedModelId(loaded.id);
    }
  }, [initialModelId, models.length]);

  useEffect(() => {
    if (selectedModel) {
      const supported = selectedModel.supported_tasks?.length
        ? selectedModel.supported_tasks
        : selectedModel.pipeline_task
        ? [selectedModel.pipeline_task]
        : ['text-classification'];
      if (!supported.includes(task)) {
        setTask(supported[0]);
      }
    }
  }, [selectedModel?.id]);

  const loadTestCases = () => {
    aiPlatformApi
      .listTestCases()
      .then((res) => setTestCases(res.items))
      .catch(() => {});
  };

  useEffect(() => {
    loadTestCases();
  }, []);

  const supportedForSelected =
    selectedModel?.supported_tasks?.length
      ? selectedModel.supported_tasks
      : selectedModel?.pipeline_task
      ? [selectedModel.pipeline_task]
      : [...SUPPORTED_TASKS_LIST];

  const isImageTask = task === 'image-classification';
  const isAudioTask = task === 'automatic-speech-recognition';
  const isEmbeddingTask = task === 'text-embeddings' || task === 'feature-extraction';
  const isGenerationTask = task === 'text-generation' || task === 'summarization';

  const handleLoadNow = async (modelId: number) => {
    setError(null);
    setRunning(true);
    try {
      await aiPlatformApi.loadModel(modelId);
      onExecuted();
    } catch (err: any) {
      setError(err.message || 'Failed to load model');
    } finally {
      setRunning(false);
    }
  };

  const executeSingle = async (modelId: number) => {
    const params = {
      max_new_tokens: maxNewTokens,
      temperature,
      max_sequence_length: maxSeqLen,
    };
    if (isImageTask || isAudioTask) {
      if (!mediaFile) {
        throw new Error(`Please select a ${isImageTask ? 'image' : 'WAV audio'} file first.`);
      }
      return aiPlatformApi.runMediaInference(modelId, task, mediaFile, params);
    }
    const texts = isEmbeddingTask && secondText.trim() ? [textInput, secondText] : undefined;
    return aiPlatformApi.runInference({
      model_id: modelId,
      task,
      text: texts ? undefined : textInput,
      texts,
      parameters: params,
      caller_module: 'playground',
      store_input: storeInput,
    });
  };

  const handleRun = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedModelId) return;
    setRunning(true);
    setError(null);
    setResult(null);
    setCompareBatch(null);
    try {
      if (compareMode) {
        const ids = Array.from(new Set([Number(selectedModelId), ...compareModelIds])).slice(0, 4);
        if (ids.length < 2) {
          throw new Error('Select at least 1 additional model to compare.');
        }
        const cmp = await aiPlatformApi.compareInference({
          model_ids: ids,
          task,
          text: isEmbeddingTask && secondText.trim() ? undefined : textInput,
          texts: isEmbeddingTask && secondText.trim() ? [textInput, secondText] : undefined,
          parameters: {
            max_new_tokens: maxNewTokens,
            temperature,
            max_sequence_length: maxSeqLen,
          },
          store_input: storeInput,
        });
        setCompareBatch(cmp);
      } else {
        const primary = await executeSingle(Number(selectedModelId));
        setResult(primary);
      }
      onExecuted();
    } catch (err: any) {
      setError(err.message || 'Inference execution failed');
    } finally {
      setRunning(false);
    }
  };

  const handleSaveCase = async () => {
    if (!caseName.trim() || !selectedModelId) return;
    try {
      await aiPlatformApi.createTestCase({
        name: caseName.trim(),
        model_id: Number(selectedModelId),
        task,
        input_payload: { text: textInput, secondText },
        params: { maxNewTokens, temperature, maxSeqLen },
      });
      setCaseName('');
      loadTestCases();
    } catch (err: any) {
      setError(err.message || 'Failed to save test case');
    }
  };

  const renderOutput = (res: any, label: string) => {
    if (!res) return null;
    const out = res.output;
    return (
      <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-vcamp-border pb-2">
          <div>
            <span className="text-xs font-bold text-vcamp-text">{label}: {res.repo_id}</span>
            <span className="ml-2 text-[11px] text-vcamp-muted">
              {res.task} • {res.device} • {res.runtime_engine}
            </span>
          </div>
          <span className="px-2 py-0.5 rounded-full text-[11px] bg-emerald-50 text-emerald-700 border border-emerald-200 font-mono font-semibold">
            {res.duration_ms} ms
          </span>
        </div>

        {(res.task === 'text-classification' || res.task === 'sentiment-analysis') && out && (
          <div className="space-y-2">
            {(Array.isArray(out) ? out : [out]).map((item: any, idx: number) => (
              <div key={idx} className="space-y-1.5">
                <div className="text-xs font-semibold text-vcamp-text">
                  Prediction: <span className="text-vcamp-primary">{item.label}</span> ({(item.score * 100).toFixed(2)}%)
                </div>
                {(item.scores || []).map((s: any) => (
                  <div key={s.label} className="space-y-0.5">
                    <div className="flex justify-between text-[11px]">
                      <span>{s.label}</span>
                      <span className="font-mono">{(s.score * 100).toFixed(2)}%</span>
                    </div>
                    <div className="h-1.5 rounded-full bg-slate-100 overflow-hidden">
                      <div className="h-full bg-vcamp-primary" style={{ width: `${Math.min(100, s.score * 100)}%` }} />
                    </div>
                  </div>
                ))}
              </div>
            ))}
          </div>
        )}

        {(res.task === 'text-generation' || res.task === 'summarization') && out && (
          <div className="space-y-2">
            <div className="p-3 rounded-lg bg-slate-50 border border-vcamp-border text-xs text-vcamp-text whitespace-pre-wrap">
              {out.generated_text || out.summary_text}
            </div>
            <div className="text-[11px] text-vcamp-muted">
              Prompt tokens: {out.prompt_tokens ?? '—'} • Generated tokens: {out.generated_tokens ?? '—'}
            </div>
          </div>
        )}

        {(res.task === 'text-embeddings' || res.task === 'feature-extraction') && out && (
          <div className="space-y-2 text-xs">
            <div className="flex flex-wrap gap-4 text-vcamp-muted">
              <span>Dimensions: <strong className="text-vcamp-text">{out.dimensions}</strong></span>
              <span>Vectors: <strong className="text-vcamp-text">{out.count}</strong></span>
              <span>Normalized: <strong className="text-vcamp-text">{String(out.normalized)}</strong></span>
              {out.cosine_similarity !== undefined && (
                <span>Cosine Similarity: <strong className="text-vcamp-primary">{out.cosine_similarity}</strong></span>
              )}
            </div>
            <pre className="p-2.5 rounded-lg bg-slate-50 border border-vcamp-border text-[11px] font-mono overflow-x-auto">
              [{((out.embeddings?.[0] || []) as number[]).slice(0, 12).join(', ')}, ...]
            </pre>
          </div>
        )}

        {res.task === 'image-classification' && out?.predictions && (
          <div className="space-y-1.5">
            {out.predictions.map((p: any) => (
              <div key={p.label} className="flex items-center justify-between text-xs p-2 rounded bg-slate-50 border border-vcamp-border">
                <span className="font-semibold">{p.label}</span>
                <span className="font-mono text-vcamp-primary">{(p.score * 100).toFixed(2)}%</span>
              </div>
            ))}
          </div>
        )}

        {res.task === 'automatic-speech-recognition' && out && (
          <div className="p-3 rounded-lg bg-slate-50 border border-vcamp-border text-xs text-vcamp-text">
            {out.text || '(empty transcript)'}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-bold text-vcamp-text">Interactive Model Playground</h3>
          <p className="text-xs text-vcamp-muted">
            Task-specific inference execution against loaded local models with real timing and confidence scores.
          </p>
        </div>
        <button
          onClick={() => setCompareMode((v) => !v)}
          className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-semibold ${
            compareMode ? 'border-vcamp-primary bg-vcamp-secondary text-vcamp-primary' : 'border-vcamp-border bg-white text-vcamp-text'
          }`}
        >
          <GitCompare className="w-3.5 h-3.5" /> Compare Models
        </button>
      </div>

      <form onSubmit={handleRun} className="rounded-xl border border-vcamp-border bg-white p-4 space-y-4">
        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Installed Model</label>
            <select
              value={selectedModelId}
              onChange={(e) => setSelectedModelId(e.target.value ? Number(e.target.value) : '')}
              className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
            >
              <option value="">Select installed model...</option>
              {installedModels.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.repo_id} ({m.runtime ? 'Loaded' : m.status})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Task Interface</label>
            <select
              value={task}
              onChange={(e) => setTask(e.target.value)}
              className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
            >
              {supportedForSelected.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </div>

          {compareMode && (
            <div>
              <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">
                Compare With (select 1–3 models)
              </label>
              <div className="flex flex-wrap gap-1.5 max-h-24 overflow-y-auto p-1.5 rounded-lg border border-vcamp-border bg-slate-50">
                {installedModels
                  .filter((m) => m.id !== selectedModelId)
                  .map((m) => {
                    const checked = compareModelIds.includes(m.id);
                    return (
                      <label key={m.id} className="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded bg-white border border-vcamp-border cursor-pointer">
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => {
                            if (e.target.checked) {
                              setCompareModelIds((prev) => [...prev.slice(0, 2), m.id]);
                            } else {
                              setCompareModelIds((prev) => prev.filter((id) => id !== m.id));
                            }
                          }}
                        />
                        <span className="font-mono truncate max-w-[160px]">{m.repo_id}</span>
                      </label>
                    );
                  })}
              </div>
            </div>
          )}
        </div>

        {selectedModel && !selectedModel.runtime && (
          <div className="p-3 rounded-lg bg-amber-50 border border-amber-200 flex flex-wrap items-center justify-between gap-2 text-xs text-amber-800">
            <span>Selected model is installed on disk but not currently loaded in runtime.</span>
            <button
              type="button"
              onClick={() => void handleLoadNow(selectedModel.id)}
              disabled={running}
              className="px-3 py-1 rounded-lg bg-amber-600 text-white text-xs font-semibold"
            >
              Load Model Now
            </button>
          </div>
        )}

        {/* Task-specific Input Interface */}
        {isImageTask || isAudioTask ? (
          <div className="border border-dashed border-vcamp-border rounded-xl p-4 bg-slate-50 space-y-2">
            <label className="block text-xs font-semibold text-vcamp-text">
              {isImageTask ? 'Upload Image (.png, .jpg, .webp)' : 'Upload Audio (.wav PCM)'}
            </label>
            <input
              type="file"
              accept={isImageTask ? 'image/*' : 'audio/*'}
              onChange={(e) => setMediaFile(e.target.files?.[0] || null)}
              className="text-xs"
            />
            {mediaFile && (
              <div className="text-[11px] text-vcamp-muted flex items-center gap-1.5">
                <Upload className="w-3.5 h-3.5" /> {mediaFile.name} ({Math.round(mediaFile.size / 1024)} KB)
              </div>
            )}
          </div>
        ) : (
          <div className="space-y-3">
            <div>
              <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">
                {isGenerationTask
                  ? 'Prompt / Document Input'
                  : isEmbeddingTask
                  ? 'Text Input #1'
                  : 'Input Text for Classification / Sentiment'}
              </label>
              <textarea
                rows={4}
                value={textInput}
                onChange={(e) => setTextInput(e.target.value)}
                placeholder={
                  isGenerationTask
                    ? 'Write a concise prompt...'
                    : 'Enter text to analyze...'
                }
                className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white focus:outline-none focus:border-vcamp-primary"
              />
            </div>

            {isEmbeddingTask && (
              <div>
                <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">
                  Optional Text Input #2 (computes cosine similarity)
                </label>
                <input
                  value={secondText}
                  onChange={(e) => setSecondText(e.target.value)}
                  placeholder="Optional second sentence to compare semantic similarity..."
                  className="w-full px-3 py-2 rounded-lg border border-vcamp-border text-xs bg-white"
                />
              </div>
            )}
          </div>
        )}

        {/* Parameters */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 pt-1">
          <div>
            <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Max Seq Length</label>
            <input
              type="number"
              min={16}
              max={4096}
              value={maxSeqLen}
              onChange={(e) => setMaxSeqLen(Number(e.target.value))}
              className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
            />
          </div>
          {isGenerationTask && (
            <>
              <div>
                <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Max New Tokens</label>
                <input
                  type="number"
                  min={1}
                  max={512}
                  value={maxNewTokens}
                  onChange={(e) => setMaxNewTokens(Number(e.target.value))}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
                />
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-vcamp-muted mb-1">Temperature</label>
                <input
                  type="number"
                  step="0.05"
                  min={0}
                  max={2}
                  value={temperature}
                  onChange={(e) => setTemperature(Number(e.target.value))}
                  className="w-full px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs"
                />
              </div>
            </>
          )}
          <label className="flex items-center gap-2 text-xs text-vcamp-muted pt-4">
            <input
              type="checkbox"
              checked={storeInput}
              onChange={(e) => setStoreInput(e.target.checked)}
            />
            Log input preview
          </label>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-vcamp-border">
          <div className="flex items-center gap-2">
            <input
              value={caseName}
              onChange={(e) => setCaseName(e.target.value)}
              placeholder="Test case name..."
              className="px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs w-44"
            />
            <button
              type="button"
              onClick={() => void handleSaveCase()}
              disabled={!caseName.trim() || !selectedModelId}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-vcamp-border text-xs font-semibold hover:bg-slate-50 disabled:opacity-40"
            >
              <BookmarkPlus className="w-3.5 h-3.5" /> Save Case
            </button>
          </div>

          <button
            type="submit"
            disabled={running || !selectedModelId}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-vcamp-primary hover:bg-vcamp-primaryHover text-white text-xs font-semibold disabled:opacity-50"
          >
            {running ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
            Run Real Inference
          </button>
        </div>
      </form>

      {error && <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-xs text-red-700">{error}</div>}

      {result && renderOutput(result, 'Output')}

      {compareBatch && (
        <div className="space-y-3">
          <div className="rounded-xl border border-blue-200 bg-vcamp-secondary px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-vcamp-primary">
            <span className="font-bold">
              Parallel Comparison Complete — {compareBatch.success_count} succeeded, {compareBatch.failed_count} failed
            </span>
            <span className="font-mono font-semibold">Total Wall Time: {compareBatch.wall_time_ms} ms</span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {compareBatch.results.map((entry) =>
              entry.status === 'success' ? (
                <div key={entry.model_id}>{renderOutput(entry.result, `Model #${entry.model_id}`)}</div>
              ) : (
                <div key={entry.model_id} className="rounded-xl border border-red-200 bg-red-50 p-4 text-xs text-red-700 space-y-1">
                  <div className="font-bold">Model #{entry.model_id} Failed</div>
                  <div>{entry.error || 'Execution error'}</div>
                </div>
              )
            )}
          </div>
        </div>
      )}

      {/* Saved Test Cases */}
      {testCases.length > 0 && (
        <div className="rounded-xl border border-vcamp-border bg-white p-4 space-y-2">
          <div className="text-xs font-bold text-vcamp-text">Saved Test Cases</div>
          <div className="flex flex-wrap gap-2">
            {testCases.map((tc) => (
              <div
                key={tc.id}
                className="inline-flex items-center gap-2 px-3 py-1.5 rounded-lg border border-vcamp-border bg-slate-50 text-xs"
              >
                <button
                  type="button"
                  onClick={() => {
                    if (tc.model_id) setSelectedModelId(tc.model_id);
                    setTask(tc.task);
                    setTextInput(tc.input_payload?.text || '');
                    setSecondText(tc.input_payload?.secondText || '');
                  }}
                  className="font-semibold text-vcamp-primary hover:underline"
                >
                  {tc.name} ({tc.task})
                </button>
                <button
                  type="button"
                  onClick={() => void aiPlatformApi.deleteTestCase(tc.id).then(loadTestCases)}
                  className="text-vcamp-muted hover:text-red-600"
                >
                  <Trash2 className="w-3 h-3" />
                </button>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
