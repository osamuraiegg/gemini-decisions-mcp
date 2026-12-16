import React, { useMemo, useState } from 'react';
import { Locale, t } from '../i18n';
import {
  ChoiceAnswer,
  HostCaps,
  NoulAnswer,
  QuestionDef,
  SavedRun,
  ScoreAnswer,
} from '../types';

export function verdictForProb(
  p: number,
  passThreshold: number,
  failThreshold: number,
): 'pass' | 'review' | 'fail' {
  if (p >= passThreshold) return 'pass';
  if (p <= failThreshold) return 'fail';
  return 'review';
}

export function basename(filePath: string): string {
  const parts = filePath.split(/[\\/]/);
  return parts[parts.length - 1] || filePath;
}

function formatDelta(val: number): { text: string; cls: string } {
  const rounded = Math.round(val * 1000) / 1000;
  if (Math.abs(rounded) < 0.0005) return { text: '±0.000', cls: 'zero' };
  return {
    text: `${rounded > 0 ? '+' : ''}${rounded.toFixed(3)}`,
    cls: rounded > 0 ? 'pos' : 'neg',
  };
}

interface FileChipsProps {
  locale: Locale;
  filePaths: string[];
  onOpenFile: (filePath: string) => void;
}

export const FileChips: React.FC<FileChipsProps> = ({ locale, filePaths, onOpenFile }) => {
  if (!filePaths.length) return null;
  return (
    <div className="btn-row" style={{ marginTop: 2 }}>
      <span className="subtle">{t(locale, 'referencedFiles')}:</span>
      {filePaths.map((fp) => (
        <button
          key={fp}
          type="button"
          className="file-chip"
          title={`${t(locale, 'openInPane')}: ${fp}`}
          onClick={() => onOpenFile(fp)}
        >
          📄 {basename(fp)}
        </button>
      ))}
    </div>
  );
};

interface RunResultPanelProps {
  locale: Locale;
  run: SavedRun;
  baselineRun?: SavedRun | null;
  caps: HostCaps;
  compact?: boolean;
  onOpenFile: (filePath: string) => void;
  onSendMessage?: (text: string) => void;
  onAttachContext?: (text: string) => void;
  onQuickRerun?: (state: string, questions: Record<string, QuestionDef>, ensembleRuns?: number) => Promise<void>;
  busy?: boolean;
}

export const RunResultPanel: React.FC<RunResultPanelProps> = ({
  locale,
  run,
  baselineRun,
  caps,
  compact = false,
  onOpenFile,
  onSendMessage,
  onAttachContext,
  onQuickRerun,
  busy = false,
}) => {
  const [passThreshold, setPassThreshold] = useState(0.7);
  const [failThreshold, setFailThreshold] = useState(0.3);
  const [filter, setFilter] = useState<'all' | 'fail' | 'review' | 'pass'>('all');
  const [sortBy, setSortBy] = useState<'default' | 'asc' | 'desc'>('default');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [showWhatIf, setShowWhatIf] = useState(false);
  const [whatIfState, setWhatIfState] = useState(run.state_preview || '');
  const [whatIfQuestions, setWhatIfQuestions] = useState(
    JSON.stringify(run.questions || {}, null, 2),
  );
  const [whatIfError, setWhatIfError] = useState<string | null>(null);

  const answers = run.answers || {};
  const questions = run.questions || {};
  const entries = Object.entries(answers);
  const baseAnswers = baselineRun?.answers || {};

  const toggleSelect = (qId: string) => {
    setSelectedIds((prev) =>
      prev.includes(qId) ? prev.filter((id) => id !== qId) : [...prev, qId],
    );
  };

  const singleKind = useMemo(() => {
    if (run.kind === 'ensemble') return 'ensemble';
    if (entries.length === 1) {
      const [qId, ans] = entries[0];
      const qType = questions[qId]?.type;
      if (qType === 'noul' || 'probability' in ans) return 'noul';
      if (qType === 'choice' || 'choice' in ans) return 'choice';
      if (qType === 'score' || 'score' in ans) return 'score';
    }
    return 'evaluate';
  }, [run.kind, entries, questions]);

  const buildStage2Prompt = (qIds: string[]) => {
    const lines = [
      locale === 'ja'
        ? `Gemini Decisions (run: ${run.id}) の以下の項目について Stage 2 詳細レビューと修正案を作成してください:`
        : `Please perform a Stage 2 detailed review and propose fixes for the following items from Gemini Decisions (run: ${run.id}):`,
    ];
    for (const qId of qIds) {
      const ans = answers[qId] as Record<string, unknown> | undefined;
      const qDef = questions[qId];
      const inst =
        typeof qDef?.instructions === 'string'
          ? qDef.instructions
          : JSON.stringify(qDef?.instructions ?? '');
      lines.push(`- ${qId}: ${JSON.stringify(ans)} | instructions: ${inst}`);
    }
    if (run.file_paths.length > 0) {
      lines.push(`Files: ${run.file_paths.join(', ')}`);
    }
    return lines.join('\n');
  };

  const handleRunWhatIf = async (ensembleRuns?: number) => {
    if (!onQuickRerun) return;
    setWhatIfError(null);
    try {
      const parsed = JSON.parse(whatIfQuestions) as Record<string, QuestionDef>;
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Questions must be a JSON object.');
      }
      await onQuickRerun(whatIfState, parsed, ensembleRuns);
    } catch (err) {
      setWhatIfError(err instanceof Error ? err.message : String(err));
    }
  };

  const renderSingleNoul = (qId: string, ans: NoulAnswer) => {
    const p = Number(ans.probability ?? 0);
    const conf = Number(ans.confidence ?? 0);
    const verdict = verdictForProb(p, passThreshold, failThreshold);
    const tone = verdict === 'pass' ? 'success' : verdict === 'fail' ? 'danger' : 'warning';
    const baseAns = baseAnswers[qId] as NoulAnswer | undefined;
    const delta = baseAns && typeof baseAns.probability === 'number' ? p - baseAns.probability : null;
    const inst = questions[qId]?.instructions;

    return (
      <div className="card-white" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div className="header-bar">
          <div>
            <div style={{ fontWeight: 650, fontSize: 13.5 }}>{qId}</div>
            {typeof inst === 'string' && <div className="muted">{inst}</div>}
          </div>
          <div className="btn-row">
            <span className={`badge ${tone}`}>
              {p >= 0.5 ? t(locale, 'yesLabel') : t(locale, 'noLabel')} · {(p * 100).toFixed(1)}%
            </span>
            {delta !== null && (
              <span className={`delta-chip ${formatDelta(delta).cls}`}>
                Δp {formatDelta(delta).text}
              </span>
            )}
          </div>
        </div>

        <div>
          <div className="gauge-track">
            <div className={`gauge-fill ${tone}`} style={{ width: `${Math.max(2, Math.min(100, p * 100))}%` }} />
            <div className="gauge-marker" style={{ left: `${failThreshold * 100}%` }} />
            <div className="gauge-marker" style={{ left: `${passThreshold * 100}%` }} />
          </div>
          <div className="header-bar subtle" style={{ marginTop: 4 }}>
            <span>0%</span>
            <span>
              {t(locale, 'confidence')}: {(conf * 100).toFixed(1)}%
            </span>
            <span>100%</span>
          </div>
        </div>

        <div className="slider-bar">
          <label className="slider-item">
            <span>{t(locale, 'passThreshold')}</span>
            <input
              type="range"
              min={0.5}
              max={0.95}
              step={0.05}
              value={passThreshold}
              onChange={(e) => setPassThreshold(Number(e.target.value))}
            />
            <span className="mono">{passThreshold.toFixed(2)}</span>
          </label>
          <label className="slider-item">
            <span>{t(locale, 'failThreshold')}</span>
            <input
              type="range"
              min={0.05}
              max={0.5}
              step={0.05}
              value={failThreshold}
              onChange={(e) => setFailThreshold(Number(e.target.value))}
            />
            <span className="mono">{failThreshold.toFixed(2)}</span>
          </label>
          <span className={`badge ${tone}`}>
            {verdict === 'pass'
              ? t(locale, 'verdictPass')
              : verdict === 'fail'
                ? t(locale, 'verdictFail')
                : t(locale, 'verdictReview')}
          </span>
        </div>

        {caps.message && onSendMessage && (
          <div className="btn-row">
            <button
              type="button"
              className="btn success sm"
              onClick={() =>
                onSendMessage(
                  locale === 'ja'
                    ? `判定結果 (${qId}: p=${p.toFixed(3)}) を確認しました。このまま実行を進めてください。`
                    : `Reviewed decision (${qId}: p=${p.toFixed(3)}). Approved — please proceed.`,
                )
              }
            >
              ✓ {t(locale, 'approveAction')}
            </button>
            <button
              type="button"
              className="btn sm"
              onClick={() =>
                onSendMessage(
                  locale === 'ja'
                    ? `判定結果 (${qId}: p=${p.toFixed(3)}) のリスク要因と、より安全な代替案を提示してください。`
                    : `Please explain the risk factors for (${qId}: p=${p.toFixed(3)}) and propose safer alternatives.`,
                )
              }
            >
              💬 {t(locale, 'discussAction')}
            </button>
          </div>
        )}
      </div>
    );
  };

  const renderSingleChoice = (qId: string, ans: ChoiceAnswer) => {
    const probs = Object.entries(ans.probabilities || {}).sort((a, b) => Number(b[1]) - Number(a[1]));
    const top1 = probs[0]?.[1] ?? 0;
    const top2 = probs[1]?.[1] ?? 0;
    const margin = Number(top1) - Number(top2);
    const inst = questions[qId]?.instructions;

    return (
      <div className="card-white" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div className="header-bar">
          <div>
            <div style={{ fontWeight: 650, fontSize: 13.5 }}>{qId}</div>
            {typeof inst === 'string' && <div className="muted">{inst}</div>}
          </div>
          <div className="btn-row">
            <span className="badge info">{ans.choice ?? '—'}</span>
            <span className="badge">
              {t(locale, 'confidence')}: {(Number(ans.confidence ?? 0) * 100).toFixed(1)}%
            </span>
            {probs.length >= 2 && (
              <span className="badge">
                {t(locale, 'marginTop2')}: {(margin * 100).toFixed(1)}%
              </span>
            )}
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {probs.slice(0, compact ? 8 : 20).map(([label, prob], idx) => {
            const p = Number(prob);
            const isTop = label === ans.choice || idx === 0;
            return (
              <div key={label} className="bar-row">
                <span className="bar-label" style={{ fontWeight: isTop ? 650 : 400 }} title={label}>
                  {label}
                </span>
                <div className="gauge-track" style={{ height: 10 }}>
                  <div
                    className={`gauge-fill ${isTop ? 'info' : 'success'}`}
                    style={{ width: `${Math.max(1, Math.min(100, p * 100))}%`, opacity: isTop ? 1 : 0.5 }}
                  />
                </div>
                <span className="mono" style={{ textAlign: 'right' }}>
                  {(p * 100).toFixed(1)}%
                </span>
              </div>
            );
          })}
        </div>
      </div>
    );
  };

  const renderSingleScore = (qId: string, ans: ScoreAnswer) => {
    const score = Number(ans.score ?? 0);
    const legendEntries = Object.entries(ans.legend || {}).sort(
      (a, b) => Number(a[0]) - Number(b[0]),
    );
    const maxLevel = legendEntries.reduce((acc, [k]) => Math.max(acc, Number(k) || 0), 1);
    const ratio = maxLevel > 0 ? score / maxLevel : 0;
    const tone = ratio >= 0.7 ? 'success' : ratio >= 0.4 ? 'warning' : 'danger';
    const baseAns = baseAnswers[qId] as ScoreAnswer | undefined;
    const delta = baseAns && typeof baseAns.score === 'number' ? score - baseAns.score : null;
    const inst = questions[qId]?.instructions;

    return (
      <div className="card-white" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div className="header-bar">
          <div>
            <div style={{ fontWeight: 650, fontSize: 13.5 }}>{qId}</div>
            {typeof inst === 'string' && <div className="muted">{inst}</div>}
          </div>
          <div className="btn-row">
            <span className={`badge ${tone}`}>
              {score.toFixed(2)} / {maxLevel}
            </span>
            <span className="badge">
              {t(locale, 'confidence')}: {(Number(ans.confidence ?? 0) * 100).toFixed(1)}%
            </span>
            {delta !== null && (
              <span className={`delta-chip ${formatDelta(delta).cls}`}>
                Δ {formatDelta(delta).text}
              </span>
            )}
          </div>
        </div>

        <div className="gauge-track">
          <div
            className={`gauge-fill ${tone}`}
            style={{ width: `${Math.max(2, Math.min(100, ratio * 100))}%` }}
          />
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {legendEntries.map(([level, desc]) => {
            const p = Number(ans.probabilities?.[level] ?? 0);
            return (
              <div key={level} className="bar-row">
                <span className="bar-label" title={`${level}: ${desc}`}>
                  <strong>{level}</strong> · {desc}
                </span>
                <div className="gauge-track" style={{ height: 9 }}>
                  <div
                    className="gauge-fill info"
                    style={{ width: `${Math.max(1, Math.min(100, p * 100))}%` }}
                  />
                </div>
                <span className="mono" style={{ textAlign: 'right' }}>
                  {(p * 100).toFixed(1)}%
                </span>
              </div>
            );
          })}
        </div>
      </div>
    );
  };

  const renderEnsemble = () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div className="badge info" style={{ alignSelf: 'flex-start' }}>
        {t(locale, 'ensembleStats')}
      </div>
      {entries.map(([qId, raw]) => {
        const ans = raw as Record<string, unknown>;
        const qType = String(ans.type ?? questions[qId]?.type ?? 'unknown');
        if (qType === 'noul') {
          const mean = Number(ans.mean_probability ?? ans.probability ?? 0);
          const med = Number(ans.median_probability ?? mean);
          const minP = Number(ans.min_probability ?? mean);
          const maxP = Number(ans.max_probability ?? mean);
          const stdev = Number(ans.stdev_probability ?? 0);
          const samples = (ans.samples as number[] | undefined) || [];
          const tone = verdictForProb(mean, passThreshold, failThreshold);
          const badgeTone = tone === 'pass' ? 'success' : tone === 'fail' ? 'danger' : 'warning';
          return (
            <div key={qId} className="card-white">
              <div className="header-bar">
                <strong>{qId}</strong>
                <span className={`badge ${badgeTone}`}>
                  {t(locale, 'mean')} {(mean * 100).toFixed(1)}% · YES {String(ans.yes_votes ?? 0)} / NO {String(ans.no_votes ?? 0)}
                </span>
              </div>
              <div className="metrics-row" style={{ marginTop: 6 }}>
                <span className="metric-pill">
                  {t(locale, 'median')}: <strong>{(med * 100).toFixed(1)}%</strong>
                </span>
                <span className="metric-pill">
                  {t(locale, 'range')}: <strong>{(minP * 100).toFixed(1)}%–{(maxP * 100).toFixed(1)}%</strong>
                </span>
                <span className="metric-pill">
                  {t(locale, 'stdev')}: <strong>±{(stdev * 100).toFixed(2)}%</strong>
                </span>
              </div>
              <div className="sample-dots">
                {samples.map((s, i) => (
                  <span key={i} className="sample-dot">
                    #{i + 1}: {(s * 100).toFixed(1)}%
                  </span>
                ))}
              </div>
            </div>
          );
        }
        if (qType === 'score') {
          const mean = Number(ans.mean_score ?? ans.score ?? 0);
          const med = Number(ans.median_score ?? mean);
          const minS = Number(ans.min_score ?? mean);
          const maxS = Number(ans.max_score ?? mean);
          const stdev = Number(ans.stdev_score ?? 0);
          const samples = (ans.samples as number[] | undefined) || [];
          return (
            <div key={qId} className="card-white">
              <div className="header-bar">
                <strong>{qId}</strong>
                <span className="badge info">
                  {t(locale, 'mean')} {mean.toFixed(2)}
                </span>
              </div>
              <div className="metrics-row" style={{ marginTop: 6 }}>
                <span className="metric-pill">
                  {t(locale, 'median')}: <strong>{med.toFixed(2)}</strong>
                </span>
                <span className="metric-pill">
                  {t(locale, 'range')}: <strong>{minS.toFixed(2)}–{maxS.toFixed(2)}</strong>
                </span>
                <span className="metric-pill">
                  {t(locale, 'stdev')}: <strong>±{stdev.toFixed(3)}</strong>
                </span>
              </div>
              <div className="sample-dots">
                {samples.map((s, i) => (
                  <span key={i} className="sample-dot">
                    #{i + 1}: {s.toFixed(2)}
                  </span>
                ))}
              </div>
            </div>
          );
        }
        const agreement = Number(ans.agreement_rate ?? ans.confidence ?? 0);
        const votes = (ans.vote_counts as Record<string, number> | undefined) || {};
        return (
          <div key={qId} className="card-white">
            <div className="header-bar">
              <strong>{qId}</strong>
              <span className="badge info">
                {String(ans.choice ?? '—')} · {t(locale, 'agreement')} {(agreement * 100).toFixed(0)}%
              </span>
            </div>
            <div className="sample-dots">
              {Object.entries(votes).map(([k, v]) => (
                <span key={k} className="sample-dot">
                  {k}: {v} {t(locale, 'votes')}
                </span>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );

  const renderEvaluateTable = () => {
    const rows = entries.map(([qId, raw]) => {
      const ans = raw as Record<string, unknown>;
      const qType = String(questions[qId]?.type ?? ('probability' in ans ? 'noul' : 'score' in ans ? 'score' : 'choice'));
      let metric = 0.5;
      let status: 'pass' | 'review' | 'fail' = 'review';
      let displayVal = '';
      let deltaBadge: { text: string; cls: string } | null = null;

      if (qType === 'noul' || 'probability' in ans) {
        const p = Number(ans.probability ?? 0);
        metric = p;
        status = verdictForProb(p, passThreshold, failThreshold);
        displayVal = `${(p * 100).toFixed(1)}%`;
        const b = baseAnswers[qId] as NoulAnswer | undefined;
        if (b && typeof b.probability === 'number') deltaBadge = formatDelta(p - b.probability);
      } else if (qType === 'score' || 'score' in ans) {
        const s = Number(ans.score ?? 0);
        const legend = (ans.legend as Record<string, string> | undefined) || {};
        const maxLv = Object.keys(legend).reduce((m, k) => Math.max(m, Number(k) || 0), 1);
        metric = maxLv > 0 ? s / maxLv : 0;
        status = verdictForProb(metric, passThreshold, failThreshold);
        displayVal = `${s.toFixed(2)} / ${maxLv}`;
        const b = baseAnswers[qId] as ScoreAnswer | undefined;
        if (b && typeof b.score === 'number') deltaBadge = formatDelta(s - b.score);
      } else {
        const conf = Number(ans.confidence ?? 0);
        metric = conf;
        status = conf >= passThreshold ? 'pass' : 'review';
        displayVal = `${String(ans.choice ?? '—')} (${(conf * 100).toFixed(0)}%)`;
      }
      return { qId, qType, ans, metric, status, displayVal, deltaBadge };
    });

    const counts = {
      all: rows.length,
      fail: rows.filter((r) => r.status === 'fail').length,
      review: rows.filter((r) => r.status === 'review').length,
      pass: rows.filter((r) => r.status === 'pass').length,
    };

    const visible = rows
      .filter((r) => (filter === 'all' ? true : r.status === filter))
      .sort((a, b) => {
        if (sortBy === 'asc') return a.metric - b.metric;
        if (sortBy === 'desc') return b.metric - a.metric;
        return 0;
      });

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        <div className="slider-bar">
          <label className="slider-item">
            <span>{t(locale, 'passThreshold')}</span>
            <input
              type="range"
              min={0.5}
              max={0.95}
              step={0.05}
              value={passThreshold}
              onChange={(e) => setPassThreshold(Number(e.target.value))}
            />
            <span className="mono">{passThreshold.toFixed(2)}</span>
          </label>
          <label className="slider-item">
            <span>{t(locale, 'failThreshold')}</span>
            <input
              type="range"
              min={0.05}
              max={0.5}
              step={0.05}
              value={failThreshold}
              onChange={(e) => setFailThreshold(Number(e.target.value))}
            />
            <span className="mono">{failThreshold.toFixed(2)}</span>
          </label>
        </div>

        <div className="header-bar">
          <div className="btn-row">
            {(['all', 'fail', 'review', 'pass'] as const).map((f) => (
              <button
                key={f}
                type="button"
                className={`btn sm ${filter === f ? 'primary' : ''}`}
                onClick={() => setFilter(f)}
              >
                {f === 'all'
                  ? `${t(locale, 'filterAll')} (${counts.all})`
                  : f === 'fail'
                    ? `${t(locale, 'filterFail')} (${counts.fail})`
                    : f === 'review'
                      ? `${t(locale, 'filterReview')} (${counts.review})`
                      : `${t(locale, 'filterPass')} (${counts.pass})`}
              </button>
            ))}
          </div>
          <select
            style={{ width: 'auto', padding: '3px 8px', fontSize: 11.5 }}
            value={sortBy}
            onChange={(e) => setSortBy(e.target.value as 'default' | 'asc' | 'desc')}
          >
            <option value="default">{t(locale, 'sortDefault')}</option>
            <option value="asc">{t(locale, 'sortProbAsc')}</option>
            <option value="desc">{t(locale, 'sortProbDesc')}</option>
          </select>
        </div>

        <div style={{ overflowX: 'auto', border: '1px solid var(--bd-2)', borderRadius: 8 }}>
          <table className="audit-table">
            <thead>
              <tr>
                <th style={{ width: 28 }}></th>
                <th>Question</th>
                <th style={{ width: 82 }}>Status</th>
                <th style={{ width: 140 }}>Value</th>
                <th style={{ width: 120 }}>Bar</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((r) => {
                const badgeCls =
                  r.status === 'pass' ? 'success' : r.status === 'fail' ? 'danger' : 'warning';
                const inst = questions[r.qId]?.instructions;
                return (
                  <tr key={r.qId}>
                    <td>
                      <input
                        type="checkbox"
                        checked={selectedIds.includes(r.qId)}
                        onChange={() => toggleSelect(r.qId)}
                      />
                    </td>
                    <td>
                      <div style={{ fontWeight: 600 }}>{r.qId}</div>
                      {typeof inst === 'string' && (
                        <div className="subtle" style={{ maxWidth: 360 }}>
                          {inst}
                        </div>
                      )}
                    </td>
                    <td>
                      <span className={`badge ${badgeCls}`}>
                        {r.status === 'pass'
                          ? t(locale, 'verdictPass')
                          : r.status === 'fail'
                            ? t(locale, 'verdictFail')
                            : t(locale, 'verdictReview')}
                      </span>
                    </td>
                    <td>
                      <div className="btn-row">
                        <span className="mono">{r.displayVal}</span>
                        {r.deltaBadge && (
                          <span className={`delta-chip ${r.deltaBadge.cls}`}>{r.deltaBadge.text}</span>
                        )}
                      </div>
                    </td>
                    <td>
                      <div className="gauge-track" style={{ height: 8 }}>
                        <div
                          className={`gauge-fill ${badgeCls}`}
                          style={{ width: `${Math.max(2, Math.min(100, r.metric * 100))}%` }}
                        />
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {(caps.message || caps.updateModelContext) && (
          <div className="btn-row">
            {selectedIds.length > 0 && (
              <span className="subtle">
                {selectedIds.length} {t(locale, 'selectedCount')}
              </span>
            )}
            {caps.message && onSendMessage && (
              <button
                type="button"
                className="btn primary sm"
                onClick={() => {
                  const targets =
                    selectedIds.length > 0
                      ? selectedIds
                      : rows.filter((r) => r.status !== 'pass').map((r) => r.qId);
                  onSendMessage(buildStage2Prompt(targets.length > 0 ? targets : rows.map((r) => r.qId)));
                }}
              >
                ➤ {t(locale, 'sendStage2')}
              </button>
            )}
            {caps.updateModelContext && onAttachContext && (
              <button
                type="button"
                className="btn sm"
                onClick={() => {
                  const targets =
                    selectedIds.length > 0
                      ? selectedIds
                      : rows.filter((r) => r.status !== 'pass').map((r) => r.qId);
                  onAttachContext(buildStage2Prompt(targets.length > 0 ? targets : rows.map((r) => r.qId)));
                }}
              >
                📎 {t(locale, 'attachContext')}
              </button>
            )}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="card">
      <div className="metrics-row">
        <span className="badge info">{run.kind.toUpperCase()}</span>
        {run.model && <span className="badge mono">{run.model}</span>}
        <span className="metric-pill">
          {t(locale, 'inputTokens')}: <strong>{run.input_tokens.toLocaleString()}</strong>
          {run.input_tokens_by_modality && run.input_tokens_by_modality.length > 0 && (
            <span className="subtle mono" style={{ marginLeft: 4 }}>
              ({run.input_tokens_by_modality.map((m) => `${m.modality} ${m.tokens.toLocaleString()}`).join(' · ')})
            </span>
          )}
        </span>
        <span className="metric-pill">
          {t(locale, 'outputTokens')}: <strong>0</strong>
        </span>
        <span className="metric-pill">
          {t(locale, 'latency')}: <strong>{run.latency_ms.toFixed(1)} ms</strong>
        </span>
        <span className="subtle mono">#{run.id}</span>
        {baselineRun && (
          <span className="badge warning">
            {t(locale, 'deltaFromBase')} (#{baselineRun.id})
          </span>
        )}
      </div>

      {singleKind === 'noul' && entries[0] && renderSingleNoul(entries[0][0], entries[0][1] as NoulAnswer)}
      {singleKind === 'choice' && entries[0] && renderSingleChoice(entries[0][0], entries[0][1] as ChoiceAnswer)}
      {singleKind === 'score' && entries[0] && renderSingleScore(entries[0][0], entries[0][1] as ScoreAnswer)}
      {singleKind === 'ensemble' && renderEnsemble()}
      {singleKind === 'evaluate' && renderEvaluateTable()}

      <FileChips locale={locale} filePaths={run.file_paths || []} onOpenFile={onOpenFile} />

      {!compact && run.state_preview && (
        <div className="field-group">
          <span className="field-label">{t(locale, 'statePreview')}</span>
          <div className="state-box">{run.state_preview}</div>
        </div>
      )}

      {caps.serverTools && onQuickRerun && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div className="btn-row">
            <button
              type="button"
              className="btn sm"
              onClick={() => {
                setWhatIfState(run.state_preview || '');
                setWhatIfQuestions(JSON.stringify(run.questions || {}, null, 2));
                setShowWhatIf((v) => !v);
              }}
            >
              ⚡ {showWhatIf ? t(locale, 'hideWhatIf') : t(locale, 'quickWhatIf')}
            </button>
          </div>

          {showWhatIf && (
            <div className="card-white" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <div className="field-group">
                <label className="field-label">{t(locale, 'stateInputLabel')}</label>
                <textarea
                  rows={3}
                  className="mono-input"
                  value={whatIfState}
                  onChange={(e) => setWhatIfState(e.target.value)}
                />
              </div>
              <div className="field-group">
                <label className="field-label">{t(locale, 'questionsJsonLabel')}</label>
                <textarea
                  rows={6}
                  className="mono-input"
                  value={whatIfQuestions}
                  onChange={(e) => setWhatIfQuestions(e.target.value)}
                />
              </div>
              {whatIfError && <div className="toast error">{whatIfError}</div>}
              <div className="btn-row">
                <button
                  type="button"
                  className="btn primary sm"
                  disabled={busy}
                  onClick={() => handleRunWhatIf(undefined)}
                >
                  {busy ? t(locale, 'running') : `▶ ${t(locale, 'rerunBtn')}`}
                </button>
                <button
                  type="button"
                  className="btn sm"
                  disabled={busy}
                  onClick={() => handleRunWhatIf(3)}
                >
                  {t(locale, 'ensemble3Btn')}
                </button>
                <button
                  type="button"
                  className="btn sm"
                  disabled={busy}
                  onClick={() => handleRunWhatIf(5)}
                >
                  {t(locale, 'ensemble5Btn')}
                </button>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
