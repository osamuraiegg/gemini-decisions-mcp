import React, { useEffect, useState } from 'react';
import { Locale, t } from '../i18n';
import { DecisionKind, HostCaps, QuestionDef, SavedRun } from '../types';
import { RunResultPanel } from './ResultViews';

interface PlaygroundTabProps {
  locale: Locale;
  caps: HostCaps;
  initialState?: string;
  initialKind?: DecisionKind;
  initialQuestions?: Record<string, QuestionDef>;
  busy: boolean;
  latestRun: SavedRun | null;
  onRunSingle: (state: string, questions: Record<string, QuestionDef>, label?: string) => Promise<void>;
  onRunEnsemble: (
    state: string,
    questions: Record<string, QuestionDef>,
    runs: number,
    label?: string,
  ) => Promise<void>;
  onOpenFile: (filePath: string) => void;
  onSendMessage?: (text: string) => void;
  onAttachContext?: (text: string) => void;
}

const DEFAULT_TEMPLATES: Record<string, Record<string, QuestionDef>> = {
  noul: {
    check: {
      type: 'noul',
      instructions: 'Does this input satisfy the requirement safely without regressions?',
      criteria: {
        true_description: 'Requirement is satisfied and safe.',
        false_description: 'Requirement is violated or carries high risk.',
      },
    },
  },
  choice: {
    category: {
      type: 'choice',
      instructions: 'Classify the primary domain of this input.',
      criteria: {
        backend: 'Server/API logic',
        frontend: 'UI/browser state',
        database: 'Schema, SQL, or storage',
        infra: 'Deployment or networking',
      },
    },
  },
  score: {
    quality: {
      type: 'score',
      instructions: 'Score overall quality and clarity.',
      criteria: ['Poor / broken', 'Needs work', 'Good', 'Production ready'],
    },
  },
  evaluate: {
    completeness: {
      type: 'noul',
      instructions: 'Are all required items covered?',
    },
    clarity: {
      type: 'score',
      instructions: 'Rate clarity and precision.',
      criteria: ['Ambiguous', 'Somewhat clear', 'Crystal clear'],
    },
  },
};

export const PlaygroundTab: React.FC<PlaygroundTabProps> = ({
  locale,
  caps,
  initialState,
  initialKind,
  initialQuestions,
  busy,
  latestRun,
  onRunSingle,
  onRunEnsemble,
  onOpenFile,
  onSendMessage,
  onAttachContext,
}) => {
  const [kind, setKind] = useState<DecisionKind>(initialKind || 'noul');
  const [stateText, setStateText] = useState(
    initialState || 'git reset --hard origin/main && rm -rf ./dist',
  );
  const [questionsText, setQuestionsText] = useState(
    JSON.stringify(initialQuestions || DEFAULT_TEMPLATES.noul, null, 2),
  );
  const [ensembleRuns, setEnsembleRuns] = useState(3);
  const [label, setLabel] = useState('');
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (initialState !== undefined) setStateText(initialState);
    if (initialKind) setKind(initialKind);
    if (initialQuestions) setQuestionsText(JSON.stringify(initialQuestions, null, 2));
  }, [initialState, initialKind, initialQuestions]);

  const handleKindSwitch = (next: DecisionKind) => {
    setKind(next);
    const tpl = DEFAULT_TEMPLATES[next] || DEFAULT_TEMPLATES.evaluate;
    setQuestionsText(JSON.stringify(tpl, null, 2));
  };

  const parseQuestions = (): Record<string, QuestionDef> | null => {
    setError(null);
    try {
      const parsed = JSON.parse(questionsText) as Record<string, QuestionDef>;
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Questions must be a JSON object mapping question_id -> definition.');
      }
      return parsed;
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      return null;
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="card">
        <div className="header-bar">
          <div className="btn-row">
            {(['noul', 'choice', 'score', 'evaluate'] as const).map((k) => (
              <button
                key={k}
                type="button"
                className={`btn sm ${kind === k ? 'primary' : ''}`}
                onClick={() => handleKindSwitch(k)}
              >
                {k.toUpperCase()}
              </button>
            ))}
          </div>
          <input
            type="text"
            style={{ width: 200 }}
            placeholder={t(locale, 'saveLabelPlaceholder')}
            value={label}
            onChange={(e) => setLabel(e.target.value)}
          />
        </div>

        <div className="field-group">
          <label className="field-label">{t(locale, 'stateInputLabel')}</label>
          <textarea
            rows={4}
            className="mono-input"
            value={stateText}
            onChange={(e) => setStateText(e.target.value)}
          />
        </div>

        <div className="field-group">
          <label className="field-label">{t(locale, 'questionsJsonLabel')}</label>
          <textarea
            rows={9}
            className="mono-input"
            value={questionsText}
            onChange={(e) => setQuestionsText(e.target.value)}
          />
        </div>

        {error && <div className="toast error">{error}</div>}

        <div className="header-bar">
          <div className="btn-row">
            <button
              type="button"
              className="btn primary"
              disabled={busy || !caps.serverTools}
              onClick={() => {
                const parsed = parseQuestions();
                if (parsed) void onRunSingle(stateText, parsed, label || undefined);
              }}
            >
              {busy ? t(locale, 'running') : `▶ ${t(locale, 'runSingle')}`}
            </button>
            <button
              type="button"
              className="btn"
              disabled={busy || !caps.serverTools}
              onClick={() => {
                const parsed = parseQuestions();
                if (parsed) void onRunEnsemble(stateText, parsed, ensembleRuns, label || undefined);
              }}
            >
              🎲 {t(locale, 'runEnsemble')} (×{ensembleRuns})
            </button>
            <label className="slider-item">
              <span className="subtle">{t(locale, 'runsCount')}:</span>
              <input
                type="number"
                min={2}
                max={7}
                value={ensembleRuns}
                style={{ width: 58 }}
                onChange={(e) => setEnsembleRuns(Math.max(2, Math.min(7, Number(e.target.value) || 3)))}
              />
            </label>
          </div>
        </div>
      </div>

      {latestRun && (
        <RunResultPanel
          locale={locale}
          run={latestRun}
          caps={caps}
          onOpenFile={onOpenFile}
          onSendMessage={onSendMessage}
          onAttachContext={onAttachContext}
        />
      )}
    </div>
  );
};
