import React, { useState } from 'react';
import { Locale, t } from '../i18n';
import { DecisionKind, PresetItem, QuestionDef } from '../types';

interface PresetsTabProps {
  locale: Locale;
  presets: PresetItem[];
  busy: boolean;
  onUsePreset: (preset: PresetItem) => void;
  onSavePreset: (payload: {
    preset_id?: string;
    name: string;
    description: string;
    kind: DecisionKind;
    default_state: string;
    questions: Record<string, QuestionDef>;
  }) => Promise<void>;
  onDeletePreset: (presetId: string) => Promise<void>;
}

export const PresetsTab: React.FC<PresetsTabProps> = ({
  locale,
  presets,
  busy,
  onUsePreset,
  onSavePreset,
  onDeletePreset,
}) => {
  const [editing, setEditing] = useState(false);
  const [presetId, setPresetId] = useState<string | undefined>(undefined);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [kind, setKind] = useState<DecisionKind>('evaluate');
  const [defaultState, setDefaultState] = useState('');
  const [questionsJson, setQuestionsJson] = useState('{\n  "check": {\n    "type": "noul",\n    "instructions": "Does this pass?"\n  }\n}');
  const [error, setError] = useState<string | null>(null);

  const openNew = () => {
    setPresetId(undefined);
    setName('');
    setDescription('');
    setKind('evaluate');
    setDefaultState('');
    setQuestionsJson('{\n  "check": {\n    "type": "noul",\n    "instructions": "Does this pass?"\n  }\n}');
    setError(null);
    setEditing(true);
  };

  const openEdit = (p: PresetItem) => {
    setPresetId(p.id);
    setName(p.name);
    setDescription(p.description);
    setKind(p.kind);
    setDefaultState(p.default_state);
    setQuestionsJson(JSON.stringify(p.questions, null, 2));
    setError(null);
    setEditing(true);
  };

  const handleSave = async () => {
    setError(null);
    try {
      const parsed = JSON.parse(questionsJson) as Record<string, QuestionDef>;
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Questions must be a JSON object.');
      }
      await onSavePreset({
        preset_id: presetId,
        name: name || 'Untitled Preset',
        description,
        kind,
        default_state: defaultState,
        questions: parsed,
      });
      setEditing(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="header-bar">
        <span className="brand-title">{t(locale, 'presetsTitle')}</span>
        <button type="button" className="btn primary sm" onClick={openNew}>
          + {t(locale, 'newPreset')}
        </button>
      </div>

      {editing && (
        <div className="card">
          <div className="field-group">
            <label className="field-label">{t(locale, 'presetName')}</label>
            <input type="text" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">{t(locale, 'presetDesc')}</label>
            <input type="text" value={description} onChange={(e) => setDescription(e.target.value)} />
          </div>
          <div className="field-group">
            <label className="field-label">{t(locale, 'kindLabel')}</label>
            <select value={kind} onChange={(e) => setKind(e.target.value as DecisionKind)}>
              <option value="noul">noul</option>
              <option value="choice">choice</option>
              <option value="score">score</option>
              <option value="evaluate">evaluate</option>
            </select>
          </div>
          <div className="field-group">
            <label className="field-label">{t(locale, 'stateInputLabel')}</label>
            <textarea
              rows={2}
              className="mono-input"
              value={defaultState}
              onChange={(e) => setDefaultState(e.target.value)}
            />
          </div>
          <div className="field-group">
            <label className="field-label">{t(locale, 'questionsJsonLabel')}</label>
            <textarea
              rows={7}
              className="mono-input"
              value={questionsJson}
              onChange={(e) => setQuestionsJson(e.target.value)}
            />
          </div>
          {error && <div className="toast error">{error}</div>}
          <div className="btn-row">
            <button type="button" className="btn primary sm" disabled={busy} onClick={() => void handleSave()}>
              {t(locale, 'savePreset')}
            </button>
            <button type="button" className="btn sm" onClick={() => setEditing(false)}>
              {t(locale, 'cancel')}
            </button>
          </div>
        </div>
      )}

      <div className="preset-grid">
        {presets.map((p) => (
          <div key={p.id} className="card" style={{ justifyContent: 'space-between' }}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <div className="header-bar">
                <strong>{p.name}</strong>
                <div className="btn-row">
                  <span className="badge info">{p.kind}</span>
                  <span className="badge">
                    {p.is_builtin ? t(locale, 'builtinBadge') : t(locale, 'customBadge')}
                  </span>
                </div>
              </div>
              <div className="muted">{p.description}</div>
              <div className="subtle">
                {Object.keys(p.questions || {}).length} questions
              </div>
            </div>
            <div className="btn-row" style={{ marginTop: 6 }}>
              <button type="button" className="btn primary sm" onClick={() => onUsePreset(p)}>
                ▶ {t(locale, 'runPreset')}
              </button>
              <button type="button" className="btn sm" onClick={() => openEdit(p)}>
                {t(locale, 'editPreset')}
              </button>
              {!p.is_builtin && (
                <button
                  type="button"
                  className="btn danger sm"
                  disabled={busy}
                  onClick={() => void onDeletePreset(p.id)}
                >
                  {t(locale, 'deleteBtn')}
                </button>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};
