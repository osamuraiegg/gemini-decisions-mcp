import React, { useState } from 'react';
import { Locale, t } from '../i18n';
import { RunStats, SavedRun } from '../types';
import { extractSourceBadges } from './ResultViews';

interface HistoryTabProps {
  locale: Locale;
  runs: SavedRun[];
  stats: RunStats;
  busy: boolean;
  onSearch: (kind: string, query: string) => Promise<void>;
  onInspect: (runId: string) => Promise<void>;
  onLoadToPlayground: (runId: string) => Promise<void>;
  onDelete: (runId: string) => Promise<void>;
  onClearAll: () => Promise<void>;
}

function downloadBlob(content: string, filename: string, mime: string) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

export const HistoryTab: React.FC<HistoryTabProps> = ({
  locale,
  runs,
  stats,
  busy,
  onSearch,
  onInspect,
  onLoadToPlayground,
  onDelete,
  onClearAll,
}) => {
  const [kindFilter, setKindFilter] = useState('all');
  const [query, setQuery] = useState('');
  const [feedback, setFeedback] = useState<string | null>(null);
  const [confirmingClear, setConfirmingClear] = useState(false);

  const exportTsv = () => {
    const header = ['id', 'created_at', 'kind', 'model', 'input_tokens', 'latency_ms', 'summary'].join('\t');
    const lines = runs.map((r) =>
      [
        r.id,
        r.created_at,
        r.kind,
        r.model,
        r.input_tokens,
        r.latency_ms,
        r.summary_text.replace(/\s+/g, ' '),
      ].join('\t'),
    );
    downloadBlob([header, ...lines].join('\n'), 'gemini-decisions-history.tsv', 'text/tab-separated-values');
  };

  const exportJson = () => {
    downloadBlob(JSON.stringify(runs, null, 2), 'gemini-decisions-history.json', 'application/json');
  };

  const exportMarkdown = async () => {
    const md = [
      '| ID | Time | Kind | In Tokens | Latency (ms) | Summary |',
      '| --- | --- | --- | ---: | ---: | --- |',
      ...runs.map(
        (r) =>
          `| \`${r.id}\` | ${r.created_at} | ${r.kind} | ${r.input_tokens} | ${r.latency_ms.toFixed(1)} | ${r.summary_text.replace(/\|/g, '\\|').replace(/\n/g, ' ')} |`,
      ),
    ].join('\n');
    try {
      await navigator.clipboard.writeText(md);
      setFeedback(t(locale, 'copied'));
      setTimeout(() => setFeedback(null), 2000);
    } catch {
      downloadBlob(md, 'gemini-decisions-history.md', 'text/markdown');
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <div className="stats-grid">
        <div className="stat-tile">
          <span className="subtle">{t(locale, 'totalRuns')}</span>
          <span className="stat-value">{stats.total_runs.toLocaleString()}</span>
        </div>
        <div className="stat-tile">
          <span className="subtle">{t(locale, 'totalInputTokens')}</span>
          <span className="stat-value">{stats.total_input_tokens.toLocaleString()}</span>
        </div>
        <div className="stat-tile">
          <span className="subtle">{t(locale, 'avgLatency')}</span>
          <span className="stat-value">{stats.avg_latency_ms.toFixed(1)} ms</span>
        </div>
        <div className="stat-tile">
          <span className="subtle">{t(locale, 'zeroOutSaved')}</span>
          <span className="stat-value" style={{ color: 'var(--fg-success)' }}>
            0
          </span>
        </div>
        <div className="stat-tile">
          <span className="subtle">{t(locale, 'estimatedCost')}</span>
          <span className="stat-value">
            {stats.total_input_tokens === 0
              ? '$0.0000'
              : (stats.total_input_tokens / 1_000_000) * 0.1 < 0.0001
                ? '< $0.0001'
                : `$${((stats.total_input_tokens / 1_000_000) * 0.1).toFixed(4)}`}
          </span>
        </div>
      </div>

      <div className="card">
        <div className="header-bar">
          <div className="btn-row" style={{ flex: 1 }}>
            <input
              type="text"
              style={{ maxWidth: 280 }}
              placeholder={t(locale, 'historySearch')}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                void onSearch(kindFilter, e.target.value);
              }}
            />
            <select
              style={{ width: 'auto' }}
              value={kindFilter}
              onChange={(e) => {
                setKindFilter(e.target.value);
                void onSearch(e.target.value, query);
              }}
            >
              <option value="all">{t(locale, 'filterAll')}</option>
              <option value="noul">noul</option>
              <option value="choice">choice</option>
              <option value="score">score</option>
              <option value="evaluate">evaluate</option>
              <option value="ensemble">ensemble</option>
            </select>
          </div>

          <div className="btn-row">
            <button type="button" className="btn sm" onClick={exportTsv} disabled={!runs.length}>
              {t(locale, 'exportTsv')}
            </button>
            <button type="button" className="btn sm" onClick={exportJson} disabled={!runs.length}>
              {t(locale, 'exportJson')}
            </button>
            <button type="button" className="btn sm" onClick={() => void exportMarkdown()} disabled={!runs.length}>
              {t(locale, 'exportMd')}
            </button>
            {!confirmingClear ? (
              <button
                type="button"
                className="btn danger sm"
                disabled={busy || !runs.length}
                onClick={() => setConfirmingClear(true)}
              >
                {t(locale, 'clearAllBtn')}
              </button>
            ) : (
              <>
                <button
                  type="button"
                  className="btn danger sm"
                  disabled={busy}
                  onClick={async () => {
                    setConfirmingClear(false);
                    await onClearAll();
                    setFeedback(t(locale, 'clearedAll'));
                    setTimeout(() => setFeedback(null), 2500);
                  }}
                >
                  {t(locale, 'confirmClearAction')}
                </button>
                <button
                  type="button"
                  className="btn sm"
                  disabled={busy}
                  onClick={() => setConfirmingClear(false)}
                >
                  {t(locale, 'cancel')}
                </button>
              </>
            )}
          </div>
        </div>

        {feedback && <div className="toast">{feedback}</div>}

        {runs.length === 0 ? (
          <div className="muted" style={{ padding: 14, textAlign: 'center' }}>
            {t(locale, 'noRuns')}
          </div>
        ) : (
          <div style={{ overflowX: 'auto', border: '1px solid var(--bd-2)', borderRadius: 8 }}>
            <table className="audit-table">
              <thead>
                <tr>
                  <th style={{ width: 92 }}>ID</th>
                  <th style={{ width: 82 }}>Kind</th>
                  <th>Summary</th>
                  <th style={{ width: 84 }}>Latency</th>
                  <th style={{ width: 190 }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <div className="mono">{r.id}</div>
                      <div className="subtle">{r.created_at.replace('T', ' ').slice(0, 16)}</div>
                    </td>
                    <td>
                      <span className="badge info">{r.kind}</span>
                    </td>
                    <td>
                      <div style={{ whiteSpace: 'pre-line', maxWidth: 420 }}>
                        {r.summary_text.split('\n')[0]}
                      </div>
                      <div className="btn-row" style={{ marginTop: 3, flexWrap: 'wrap' }}>
                        {r.label && <span className="subtle">🏷 {r.label}</span>}
                        {extractSourceBadges(r).map((b) => (
                          <span
                            key={`${r.id}-${b.kind}-${b.detail}`}
                            className={`badge mono ${b.kind === 'files_api' ? 'info' : b.kind === 'auto_upload' ? 'warning' : ''}`}
                            title={b.detail}
                          >
                            {b.kind === 'files_api' ? '☁️' : b.kind === 'auto_upload' ? '⬆️' : '🌐'} {b.label}
                          </span>
                        ))}
                      </div>
                    </td>
                    <td className="mono">{r.latency_ms.toFixed(0)} ms</td>
                    <td>
                      <div className="btn-row">
                        <button
                          type="button"
                          className="btn primary sm"
                          disabled={busy}
                          onClick={() => void onInspect(r.id)}
                        >
                          {t(locale, 'inspectBtn')}
                        </button>
                        <button
                          type="button"
                          className="btn sm"
                          disabled={busy}
                          onClick={() => void onLoadToPlayground(r.id)}
                        >
                          ⚡
                        </button>
                        <button
                          type="button"
                          className="btn danger sm"
                          disabled={busy}
                          onClick={() => void onDelete(r.id)}
                        >
                          ✕
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
