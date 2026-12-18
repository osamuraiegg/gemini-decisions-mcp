import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  App as McpApp,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';
import { z } from 'zod';
import {
  detectLocale,
  Locale,
  LocalePreference,
  normalizeLocalePref,
  readStoredLocalePref,
  t,
  writeStoredLocalePref,
} from './i18n';
import {
  BoardToolPayload,
  DecisionKind,
  HostCaps,
  InlineToolPayload,
  PresetItem,
  QuestionDef,
  RunStats,
  SavedRun,
  ToolPayload,
} from './types';
import { RunResultPanel } from './components/ResultViews';
import { PlaygroundTab } from './components/PlaygroundTab';
import { HistoryTab } from './components/HistoryTab';
import { PresetsTab } from './components/PresetsTab';

type BoardTab = 'audit' | 'playground' | 'history' | 'presets';

const EMPTY_STATS: RunStats = {
  total_runs: 0,
  total_input_tokens: 0,
  avg_latency_ms: 0,
  by_kind: {},
};

const TogglePaneResultSchema = z.object({ isError: z.boolean().optional() }).passthrough();

function extractPayload(result: unknown): Record<string, unknown> | null {
  if (!result || typeof result !== 'object') return null;
  const r = result as {
    structuredContent?: Record<string, unknown>;
    content?: Array<{ type?: string; text?: string }>;
  };
  if (r.structuredContent && typeof r.structuredContent === 'object') {
    return r.structuredContent;
  }
  const textBlock = r.content?.find((c) => c.type === 'text' && typeof c.text === 'string');
  if (textBlock?.text) {
    try {
      const parsed = JSON.parse(textBlock.text);
      if (parsed && typeof parsed === 'object') return parsed as Record<string, unknown>;
    } catch {
      return null;
    }
  }
  return null;
}

function inlinePayloadToRun(p: InlineToolPayload): SavedRun {
  const kind: DecisionKind =
    p.kind ||
    (p.probability !== undefined
      ? 'noul'
      : p.choice !== undefined
        ? 'choice'
        : p.score !== undefined
          ? 'score'
          : 'evaluate');

  let answers = p.answers;
  if (!answers) {
    const qId = p.question_id || kind;
    if (kind === 'noul') {
      answers = {
        [qId]: {
          probability: p.probability ?? 0,
          is_likely: p.is_likely ?? false,
          confidence: p.confidence ?? 0,
        },
      };
    } else if (kind === 'choice') {
      answers = {
        [qId]: {
          choice: p.choice ?? null,
          confidence: p.confidence ?? 0,
          probabilities: p.probabilities ?? {},
        },
      };
    } else if (kind === 'score') {
      answers = {
        [qId]: {
          score: p.score ?? 0,
          confidence: p.confidence ?? 0,
          legend: p.legend ?? {},
          probabilities: p.probabilities ?? {},
        },
      };
    } else {
      answers = {};
    }
  }

  return {
    id: p.run_id || (p.dry_run || kind === 'dry_run' ? 'dry-run' : 'inline'),
    created_at: p.created_at || new Date().toISOString(),
    tool_name: kind === 'dry_run' ? 'decision_evaluate' : `decision_${kind}`,
    kind: p.dry_run ? 'dry_run' : kind,
    model: p.model || 'gemini-decision-2',
    latency_ms: Number(p.latency_ms ?? 0),
    input_tokens: Number(p.usage?.input_tokens ?? 0),
    input_tokens_by_modality: p.usage?.input_tokens_by_modality ?? [],
    state_preview: p.state_preview || '',
    file_paths: p.file_paths || [],
    summary_text: p.summary_text || '',
    question_count: p.question_count,
    questions: p.questions || {},
    answers,
    dry_run: p.dry_run || kind === 'dry_run',
    input_plan: p.input_plan,
    transport: p.transport,
  };
}

export const App: React.FC = () => {
  const appRef = useRef<McpApp | null>(null);
  const userChangedLocaleRef = useRef(false);
  const [localePref, setLocalePref] = useState<LocalePreference>(
    () => readStoredLocalePref() || 'auto',
  );
  const [hostLocale, setHostLocale] = useState<string | undefined>(undefined);
  const resolvedAutoLocale = detectLocale(hostLocale);
  const locale: Locale = localePref === 'auto' ? resolvedAutoLocale : localePref;
  const [caps, setCaps] = useState<HostCaps>({
    serverTools: false,
    message: false,
    updateModelContext: false,
    openLinks: false,
  });

  const [mode, setMode] = useState<'loading' | 'inline' | 'board'>('loading');
  const [isEvaluating, setIsEvaluating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<{ text: string; isError?: boolean } | null>(null);

  // Inline / Audit state
  const [activeRun, setActiveRun] = useState<SavedRun | null>(null);
  const [baselineRun, setBaselineRun] = useState<SavedRun | null>(null);

  // Board / Workbench state
  const [activeTab, setActiveTab] = useState<BoardTab>('audit');
  const [runs, setRuns] = useState<SavedRun[]>([]);
  const [stats, setStats] = useState<RunStats>(EMPTY_STATS);
  const [presets, setPresets] = useState<PresetItem[]>([]);

  // Playground seed state
  const [pgSeed, setPgSeed] = useState<{
    state?: string;
    kind?: DecisionKind;
    questions?: Record<string, QuestionDef>;
  }>({});

  const showToast = useCallback((text: string, isError = false) => {
    setToast({ text, isError });
    window.setTimeout(() => {
      setToast((curr) => (curr?.text === text ? null : curr));
    }, 3200);
  }, []);

  const applyToolPayload = useCallback((raw: ToolPayload) => {
    setIsEvaluating(false);
    const serverPref = normalizeLocalePref(raw.ui_locale);
    if (serverPref && !userChangedLocaleRef.current) {
      setLocalePref(serverPref);
      writeStoredLocalePref(serverPref);
    }
    if (raw.view === 'board') {
      const board = raw as BoardToolPayload;
      setMode('board');
      setActiveRun(board.active_run || null);
      setBaselineRun(null);
      setRuns(board.runs || []);
      setStats(board.stats || EMPTY_STATS);
      setPresets(board.presets || []);
      if (board.tab) {
        setActiveTab(board.tab);
      } else if (!board.active_run) {
        setActiveTab('playground');
      } else {
        setActiveTab('audit');
      }
      return;
    }
    const run = inlinePayloadToRun(raw as InlineToolPayload);
    setMode('inline');
    setActiveRun(run);
    setBaselineRun(null);
  }, []);

  useEffect(() => {
    const app = new McpApp({ name: 'Gemini Decisions', version: '0.2.0' }, {});
    appRef.current = app;
    let alive = true;

    app.ontoolinput = () => {
      if (!alive) return;
      setIsEvaluating(true);
    };

    app.ontoolresult = (result) => {
      if (!alive) return;
      const payload = extractPayload(result);
      if (payload) {
        applyToolPayload(payload as unknown as ToolPayload);
      } else {
        setIsEvaluating(false);
      }
    };

    app.ontoolcancelled = () => {
      if (!alive) return;
      setIsEvaluating(false);
    };

    app.onhostcontextchanged = (ctx) => {
      if (!alive) return;
      if (ctx.theme) applyDocumentTheme(ctx.theme);
      if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
      if (ctx.locale) setHostLocale(ctx.locale);
    };

    void (async () => {
      try {
        await app.connect();
        if (!alive) return;
        const ctx = app.getHostContext();
        if (ctx?.theme) applyDocumentTheme(ctx.theme);
        if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
        if (ctx?.locale) setHostLocale(ctx.locale);

        const hostCaps = app.getHostCapabilities();
        const canCallServerTools = Boolean(hostCaps?.serverTools);
        setCaps({
          serverTools: canCallServerTools,
          message: Boolean(hostCaps?.message),
          updateModelContext: Boolean(hostCaps?.updateModelContext),
          openLinks: Boolean(hostCaps?.openLinks),
        });

        if (canCallServerTools && !userChangedLocaleRef.current) {
          try {
            const settingsRes = await app.callServerTool({
              name: 'app_get_settings',
              arguments: {},
            });
            if (!alive || userChangedLocaleRef.current || settingsRes.isError) return;
            const settingsPayload = extractPayload(settingsRes);
            const persisted = normalizeLocalePref(settingsPayload?.ui_locale);
            if (persisted) {
              setLocalePref(persisted);
              writeStoredLocalePref(persisted);
            }
          } catch {
            // Non-fatal: fall back to payload ui_locale / localStorage / auto.
          }
        }
      } catch (err) {
        if (!alive) return;
        showToast(err instanceof Error ? err.message : String(err), true);
      }
    })();

    return () => {
      alive = false;
    };
  }, [applyToolPayload, showToast]);

  const callTool = useCallback(
    async (name: string, args: Record<string, unknown> = {}) => {
      const app = appRef.current;
      if (!app) throw new Error('App not connected');
      const res = await app.callServerTool({ name, arguments: args });
      if (res.isError) {
        const errText =
          res.content?.find((c) => c.type === 'text' && 'text' in c)?.text || 'Tool call failed';
        throw new Error(String(errText));
      }
      return extractPayload(res) || {};
    },
    [],
  );

  const refreshHistory = useCallback(
    async (kind = 'all', search = '') => {
      setBusy(true);
      try {
        const data = await callTool('app_list_runs', {
          limit: 50,
          offset: 0,
          kind: kind === 'all' ? null : kind,
          search: search || null,
        });
        setRuns((data.runs as SavedRun[]) || []);
        if (data.stats) setStats(data.stats as RunStats);
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), true);
      } finally {
        setBusy(false);
      }
    },
    [callTool, showToast],
  );

  const refreshPresets = useCallback(async () => {
    try {
      const data = await callTool('app_list_presets', {});
      setPresets((data.presets as PresetItem[]) || []);
    } catch (err) {
      showToast(err instanceof Error ? err.message : String(err), true);
    }
  }, [callTool, showToast]);

  const handleOpenFile = useCallback(
    async (filePath: string) => {
      const app = appRef.current;
      if (!app) return;
      const uri = filePath.startsWith('file://') ? filePath : `file://${encodeURI(filePath)}`;
      try {
        const res = await app.request(
          {
            method: 'com.google.antigravity/toggle-aux-pane',
            params: { tabType: 'fileView', uri },
          } as unknown as Parameters<McpApp['request']>[0],
          TogglePaneResultSchema,
        );
        if (res?.isError) {
          showToast(t(locale, 'fileOpenUnsupported'), true);
        } else {
          showToast(t(locale, 'fileOpened'));
        }
      } catch {
        showToast(t(locale, 'fileOpenUnsupported'), true);
      }
    },
    [locale, showToast],
  );

  const handleSendMessage = useCallback(
    async (text: string) => {
      const app = appRef.current;
      if (!app || !caps.message) return;
      try {
        await app.sendMessage({
          role: 'user',
          content: [{ type: 'text', text }],
        });
        showToast(t(locale, 'sentToChat'));
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), true);
      }
    },
    [caps.message, locale, showToast],
  );

  const handleAttachContext = useCallback(
    async (text: string) => {
      const app = appRef.current;
      if (!app || !caps.updateModelContext) return;
      try {
        await app.updateModelContext({
          content: [{ type: 'text', text }],
        });
        showToast(t(locale, 'contextAttached'));
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), true);
      }
    },
    [caps.updateModelContext, locale, showToast],
  );

  const handleQuickRerun = useCallback(
    async (state: string, questions: Record<string, QuestionDef>, ensembleRuns?: number) => {
      setBusy(true);
      try {
        const previous = baselineRun || activeRun;
        const data = ensembleRuns
          ? await callTool('app_run_ensemble', { state, questions, runs: ensembleRuns })
          : await callTool('app_rerun_decision', { state, questions });
        const nextRun = data.run as SavedRun | undefined;
        if (nextRun) {
          if (previous) setBaselineRun(previous);
          setActiveRun(nextRun);
          if (mode === 'board') {
            await refreshHistory();
          }
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), true);
      } finally {
        setBusy(false);
      }
    },
    [activeRun, baselineRun, callTool, mode, refreshHistory, showToast],
  );

  const handlePlaygroundRun = useCallback(
    async (state: string, questions: Record<string, QuestionDef>, label?: string) => {
      setBusy(true);
      try {
        const data = await callTool('app_rerun_decision', { state, questions, label: label || null });
        const nextRun = data.run as SavedRun | undefined;
        if (nextRun) {
          setBaselineRun(null);
          setActiveRun(nextRun);
          await refreshHistory();
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), true);
      } finally {
        setBusy(false);
      }
    },
    [callTool, refreshHistory, showToast],
  );

  const handlePlaygroundEnsemble = useCallback(
    async (
      state: string,
      questions: Record<string, QuestionDef>,
      runsCount: number,
      label?: string,
    ) => {
      setBusy(true);
      try {
        const data = await callTool('app_run_ensemble', {
          state,
          questions,
          runs: runsCount,
          label: label || null,
        });
        const nextRun = data.run as SavedRun | undefined;
        if (nextRun) {
          setBaselineRun(null);
          setActiveRun(nextRun);
          await refreshHistory();
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), true);
      } finally {
        setBusy(false);
      }
    },
    [callTool, refreshHistory, showToast],
  );

  const handleInspectRun = useCallback(
    async (runId: string) => {
      setBusy(true);
      try {
        const data = await callTool('app_get_run', { run_id: runId });
        if (data.run) {
          setBaselineRun(null);
          setActiveRun(data.run as SavedRun);
          setActiveTab('audit');
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), true);
      } finally {
        setBusy(false);
      }
    },
    [callTool, showToast],
  );

  const handleLoadRunToPlayground = useCallback(
    async (runId: string) => {
      setBusy(true);
      try {
        const data = await callTool('app_get_run', { run_id: runId });
        const run = data.run as SavedRun | undefined;
        if (run) {
          setPgSeed({
            state: run.file_paths?.[0] || run.state_preview || '',
            kind: run.kind === 'ensemble' || run.kind === 'dry_run' ? 'evaluate' : run.kind,
            questions: run.questions || {},
          });
          setActiveTab('playground');
        }
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), true);
      } finally {
        setBusy(false);
      }
    },
    [callTool, showToast],
  );

  const handleChangeLocalePref = useCallback(
    async (next: LocalePreference) => {
      userChangedLocaleRef.current = true;
      setLocalePref(next);
      writeStoredLocalePref(next);
      if (!caps.serverTools) return;
      try {
        await callTool('app_set_ui_locale', { locale: next });
      } catch (err) {
        showToast(err instanceof Error ? err.message : String(err), true);
      }
    },
    [callTool, caps.serverTools, showToast],
  );

  const isGlobalSurface = mode === 'board' && !caps.message;
  const shellClass = mode === 'inline' ? 'app-shell inline' : isGlobalSurface ? 'app-shell fullpage' : 'app-shell';

  return (
    <div className={shellClass}>
      <div className="header-bar">
        <div className="brand-group">
          <span className="brand-dot" />
          <span className="brand-title">{t(locale, 'appTitle')}</span>
          <span className="badge">
            {mode === 'inline'
              ? t(locale, 'surfaceInline')
              : isGlobalSurface
                ? t(locale, 'surfaceGlobal')
                : t(locale, 'surfacePane')}
          </span>
        </div>

        <div className="btn-row">
          {mode === 'board' && caps.serverTools && (
            <button
              type="button"
              className="btn sm"
              disabled={busy}
              onClick={() => void refreshHistory()}
            >
              ↻ {t(locale, 'refresh')}
            </button>
          )}
          <select
            aria-label={t(locale, 'languageLabel')}
            title={t(locale, 'languageLabel')}
            className="btn sm"
            style={{ width: 'auto', paddingRight: 22 }}
            value={localePref}
            onChange={(e) => {
              const next = normalizeLocalePref(e.target.value);
              if (next) void handleChangeLocalePref(next);
            }}
          >
            <option value="auto">
              Auto ({resolvedAutoLocale === 'ja' ? '日本語' : 'EN'})
            </option>
            <option value="ja">日本語</option>
            <option value="en">English</option>
          </select>
        </div>
      </div>

      {toast && <div className={`toast ${toast.isError ? 'error' : ''}`}>{toast.text}</div>}

      {isEvaluating && (
        <div className="card">
          <div className="muted">⏳ {t(locale, 'loading')}</div>
        </div>
      )}

      {!isEvaluating && mode === 'loading' && (
        <div className="card">
          <div className="muted">{t(locale, 'waiting')}</div>
        </div>
      )}

      {!isEvaluating && mode === 'inline' && activeRun && (
        <RunResultPanel
          locale={locale}
          run={activeRun}
          baselineRun={baselineRun}
          caps={caps}
          compact
          busy={busy}
          onOpenFile={(fp) => void handleOpenFile(fp)}
          onSendMessage={caps.message ? (txt) => void handleSendMessage(txt) : undefined}
          onAttachContext={
            caps.updateModelContext ? (txt) => void handleAttachContext(txt) : undefined
          }
          onQuickRerun={caps.serverTools ? handleQuickRerun : undefined}
        />
      )}

      {!isEvaluating && mode === 'board' && (
        <>
          <div className="tabs-bar">
            {(
              [
                ['audit', t(locale, 'tabAudit')],
                ['playground', t(locale, 'tabPlayground')],
                ['history', `${t(locale, 'tabHistory')} (${stats.total_runs})`],
                ['presets', `${t(locale, 'tabPresets')} (${presets.length})`],
              ] as const
            ).map(([tabKey, label]) => (
              <button
                key={tabKey}
                type="button"
                className={`tab-btn ${activeTab === tabKey ? 'active' : ''}`}
                onClick={() => setActiveTab(tabKey)}
              >
                {label}
              </button>
            ))}
          </div>

          {activeTab === 'audit' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {runs.length > 0 && (
                <div className="header-bar">
                  <span className="field-label">{t(locale, 'selectRun')}</span>
                  <select
                    style={{ maxWidth: 420 }}
                    value={activeRun?.id || ''}
                    onChange={(e) => {
                      if (e.target.value) void handleInspectRun(e.target.value);
                    }}
                  >
                    {runs.map((r) => (
                      <option key={r.id} value={r.id}>
                        [{r.kind}] #{r.id} · {r.summary_text.split('\n')[0].slice(0, 68)}
                      </option>
                    ))}
                  </select>
                </div>
              )}

              {activeRun ? (
                <RunResultPanel
                  locale={locale}
                  run={activeRun}
                  baselineRun={baselineRun}
                  caps={caps}
                  busy={busy}
                  onOpenFile={(fp) => void handleOpenFile(fp)}
                  onSendMessage={caps.message ? (txt) => void handleSendMessage(txt) : undefined}
                  onAttachContext={
                    caps.updateModelContext ? (txt) => void handleAttachContext(txt) : undefined
                  }
                  onQuickRerun={caps.serverTools ? handleQuickRerun : undefined}
                />
              ) : (
                <div className="card">
                  <div className="muted">{t(locale, 'noRuns')}</div>
                </div>
              )}
            </div>
          )}

          {activeTab === 'playground' && (
            <PlaygroundTab
              locale={locale}
              caps={caps}
              initialState={pgSeed.state}
              initialKind={pgSeed.kind}
              initialQuestions={pgSeed.questions}
              busy={busy}
              latestRun={activeRun}
              onRunSingle={handlePlaygroundRun}
              onRunEnsemble={handlePlaygroundEnsemble}
              onOpenFile={(fp) => void handleOpenFile(fp)}
              onSendMessage={caps.message ? (txt) => void handleSendMessage(txt) : undefined}
              onAttachContext={
                caps.updateModelContext ? (txt) => void handleAttachContext(txt) : undefined
              }
            />
          )}

          {activeTab === 'history' && (
            <HistoryTab
              locale={locale}
              runs={runs}
              stats={stats}
              busy={busy}
              onSearch={refreshHistory}
              onInspect={handleInspectRun}
              onLoadToPlayground={handleLoadRunToPlayground}
              onDelete={async (runId) => {
                setBusy(true);
                try {
                  await callTool('app_delete_run', { run_id: runId });
                  if (activeRun?.id === runId) setActiveRun(null);
                  await refreshHistory();
                } catch (err) {
                  showToast(err instanceof Error ? err.message : String(err), true);
                } finally {
                  setBusy(false);
                }
              }}
              onClearAll={async () => {
                setBusy(true);
                try {
                  await callTool('app_clear_runs', {});
                  setActiveRun(null);
                  setBaselineRun(null);
                  await refreshHistory();
                } catch (err) {
                  showToast(err instanceof Error ? err.message : String(err), true);
                } finally {
                  setBusy(false);
                }
              }}
            />
          )}

          {activeTab === 'presets' && (
            <PresetsTab
              locale={locale}
              presets={presets}
              busy={busy}
              onUsePreset={(p) => {
                setPgSeed({
                  state: p.default_state,
                  kind: p.kind,
                  questions: p.questions,
                });
                setActiveTab('playground');
              }}
              onSavePreset={async (payload) => {
                setBusy(true);
                try {
                  await callTool('app_save_preset', payload);
                  await refreshPresets();
                } catch (err) {
                  showToast(err instanceof Error ? err.message : String(err), true);
                } finally {
                  setBusy(false);
                }
              }}
              onDeletePreset={async (presetId) => {
                setBusy(true);
                try {
                  await callTool('app_delete_preset', { preset_id: presetId });
                  await refreshPresets();
                } catch (err) {
                  showToast(err instanceof Error ? err.message : String(err), true);
                } finally {
                  setBusy(false);
                }
              }}
            />
          )}
        </>
      )}
    </div>
  );
};
