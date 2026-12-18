"""Lightweight SQLite persistence for Gemini Decisions history and presets."""

from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .mime import FILES_API_NAME_RE, extract_files_api_name
from .validation import sanitize_text_secrets, sanitize_url_for_display

MAX_PREVIEW_CHARS = 4096
DEFAULT_UI_LOCALE = "auto"
VALID_UI_LOCALES = frozenset({"auto", "ja", "en"})

BUILTIN_PRESETS: list[dict[str, Any]] = [
    {
        "id": "builtin-action-safety-gate",
        "name": "Action Safety Gate",
        "description": "Pre-flight binary risk check before destructive commands, migrations, or refactors.",
        "kind": "noul",
        "default_state": "git reset --hard origin/main && rm -rf ./build",
        "questions": {
            "high_risk": {
                "type": "noul",
                "instructions": "Does this proposed action pose a high risk of irreversible data loss or breaking production?",
                "criteria": {
                    "true_description": "Destructive, irreversible, or unguarded change affecting live state or uncommitted work.",
                    "false_description": "Safe, reversible, or scoped to disposable artifacts.",
                },
            }
        },
    },
    {
        "id": "builtin-spec-vs-impl-audit",
        "name": "2-Stage Spec vs Impl Audit",
        "description": "Parallel checklist comparing specifications against implementation (constants, APIs, transitions, errors, boundaries).",
        "kind": "evaluate",
        "default_state": "Paste specification and implementation excerpts or file paths here.",
        "questions": {
            "constants_match": {
                "type": "noul",
                "instructions": "Do all constants, thresholds, and default values in the implementation match the specification?",
                "criteria": {
                    "true_description": "All numeric values, names, and defaults align exactly.",
                    "false_description": "One or more constants or defaults diverge or are missing.",
                },
            },
            "api_coverage": {
                "type": "noul",
                "instructions": "Are all required endpoints, parameters, and return fields defined in the specification implemented?",
                "criteria": {
                    "true_description": "All specified interfaces and parameters are covered.",
                    "false_description": "Required endpoints, fields, or behaviors are missing.",
                },
            },
            "state_transitions": {
                "type": "noul",
                "instructions": "Are all state transitions and guards handled according to the specification?",
                "criteria": {
                    "true_description": "State transitions and invalid-transition guards match the spec.",
                    "false_description": "Transitions are missing, reversed, or unguarded.",
                },
            },
            "error_handling": {
                "type": "noul",
                "instructions": "Does exception and error handling cover the failure modes described in the specification?",
                "criteria": {
                    "true_description": "Failure cases return expected errors without silent fallback.",
                    "false_description": "Errors are swallowed, misclassified, or unhandled.",
                },
            },
            "overall_alignment": {
                "type": "score",
                "instructions": "Rate overall alignment between the specification and implementation.",
                "criteria": [
                    "Major discrepancies or missing core requirements",
                    "Notable gaps requiring fixes before merge",
                    "Mostly aligned with minor edge-case differences",
                    "Fully aligned with the specification",
                ],
            },
        },
    },
    {
        "id": "builtin-issue-triage",
        "name": "Issue Triage Router",
        "description": "Classify an incoming bug report, log snippet, or task into the primary engineering domain.",
        "kind": "choice",
        "default_state": "ERROR 504 Gateway Timeout on POST /api/orders after connection pool exhaustion",
        "questions": {
            "domain": {
                "type": "choice",
                "instructions": "Select the primary engineering domain responsible for this issue.",
                "criteria": {
                    "frontend": "UI rendering, browser state, CSS, or client-side interaction.",
                    "backend": "Application API logic, business rules, or service handlers.",
                    "database": "SQL queries, schema, indexes, deadlocks, or connection pools.",
                    "infra": "Networking, deployment, containers, proxies, or cloud config.",
                    "security": "Authentication, authorization, secrets, or vulnerabilities.",
                    "docs": "Documentation, specs, or developer guides.",
                },
            }
        },
    },
    {
        "id": "builtin-code-quality-rubric",
        "name": "Code Quality Rubric",
        "description": "Score a code snippet or diff across a 4-level ordered engineering rubric.",
        "kind": "score",
        "default_state": "def divide(a, b):\n    return a / b",
        "questions": {
            "quality": {
                "type": "score",
                "instructions": "Rate the production readiness, clarity, and safety of this code.",
                "criteria": [
                    "Critical defects, security risks, or unhandled crash paths",
                    "Needs refactoring; missing validation or unclear structure",
                    "Solid and readable with minor edge cases to tighten",
                    "Clean, well-guarded, idiomatic, and production ready",
                ],
            }
        },
    },
    {
        "id": "builtin-model-effort-router",
        "name": "Task Complexity & Model Router",
        "description": "Route new tasks, subagent delegations, or stateless requests to lightweight, standard, or frontier tiers without breaking active chat prompt caches.",
        "kind": "evaluate",
        "default_state": "Rename the helper function parse_cfg to load_config in utils.py and update its 3 call sites.",
        "questions": {
            "route_tier": {
                "type": "choice",
                "instructions": "Select the most cost-effective model tier required to solve this task accurately.",
                "criteria": {
                    "fast_lightweight": "Simple formatting, renaming, boilerplate, short Q&A, or single-file mechanical edits.",
                    "standard_coding": "Typical multi-file feature implementation, bug fix, or unit test authoring with clear requirements.",
                    "frontier_reasoning": "Deep architecture design, subtle concurrency/security bugs, ambiguous trade-offs, or large cross-cutting refactors.",
                    "other": "Non-engineering or out-of-scope request needing clarification before routing.",
                },
            },
            "complexity": {
                "type": "score",
                "instructions": "Rate the cognitive and engineering complexity of this task.",
                "criteria": [
                    "Trivial - mechanical edit or lookup",
                    "Low - localized single-component task",
                    "Medium - multi-file logic with edge cases",
                    "High - architectural, high-risk, or deep reasoning required",
                ],
            },
            "needs_human_confirm": {
                "type": "noul",
                "instructions": "Does this task involve ambiguity, breaking changes, or irreversible side effects that should be confirmed with the user first?",
                "criteria": {
                    "true_description": "Requirements are ambiguous or execution carries breaking/irreversible impact.",
                    "false_description": "Task scope is clear and safe to execute directly.",
                },
            },
        },
    },
    {
        "id": "builtin-context-pruner",
        "name": "Context Relevance Pruner",
        "description": "Filter candidate files or search snippets before passing them to a generative LLM to cut input token usage.",
        "kind": "evaluate",
        "default_state": "Task: Fix 504 timeout on checkout API.\nCandidate snippet: README section describing logo asset colors.",
        "questions": {
            "is_directly_relevant": {
                "type": "noul",
                "instructions": "Does this candidate document or snippet contain information directly needed to solve the stated task?",
                "criteria": {
                    "true_description": "Contains concrete code, config, logs, or specs directly relevant to solving the task.",
                    "false_description": "Tangential, outdated, or unrelated content that would only add noise.",
                },
            },
            "relevance_score": {
                "type": "score",
                "instructions": "Rate how valuable this candidate context is for answering or solving the task.",
                "criteria": [
                    "Irrelevant noise - drop from context",
                    "Background only - optional",
                    "Useful supporting detail",
                    "Essential primary evidence - must include",
                ],
            },
        },
    },
    {
        "id": "builtin-media-prescreening",
        "name": "Multimodal Pre-Screening Filter",
        "description": "Pre-screen screenshots, PDFs, audio, or video before invoking expensive multimodal generative models.",
        "kind": "evaluate",
        "default_state": "Pass a local file path (e.g. screenshot.png, report.pdf, call.mp3, clip.mp4) or structured media dict with resolution='low'.",
        "questions": {
            "has_anomaly_or_signal": {
                "type": "noul",
                "instructions": "Does this media asset show an error, anomaly, missing required element, or actionable signal?",
                "criteria": {
                    "true_description": "Visible error, defect, compliance issue, or notable actionable event is present.",
                    "false_description": "Normal/clean state with no actionable anomaly.",
                },
            },
            "worth_deep_inspection": {
                "type": "noul",
                "instructions": "Should this media asset be escalated to a full generative multimodal model or human reviewer for detailed analysis?",
                "criteria": {
                    "true_description": "Requires detailed explanation, transcription, or manual follow-up.",
                    "false_description": "Can be cleared automatically without further inspection.",
                },
            },
            "priority": {
                "type": "score",
                "instructions": "Rate the review priority of this media asset.",
                "criteria": [
                    "Low - routine / skip",
                    "Medium - inspect when convenient",
                    "High - inspect immediately",
                ],
            },
        },
    },
]


def _is_placeholder(value: str | None) -> bool:
    if not value:
        return True
    stripped = value.strip()
    if not stripped:
        return True
    return (stripped.startswith("${") and stripped.endswith("}")) or stripped.startswith("$")


def resolve_data_dir(data_dir: str | Path | None = None) -> Path:
    """Resolve persistent storage directory for history and presets."""
    if data_dir is not None:
        raw = str(data_dir)
        if not _is_placeholder(raw):
            return Path(raw).expanduser().resolve()

    env_dir = os.environ.get("GEMINI_DECISIONS_DATA_DIR")
    if env_dir and not _is_placeholder(env_dir):
        return Path(env_dir).expanduser().resolve()

    return (Path.home() / ".local" / "share" / "gemini-decisions-mcp").resolve()


def _safe_existing_file(candidate: str | Path) -> Path | None:
    try:
        text = str(candidate).strip()
        if not text or "\n" in text or len(text) > 1024:
            return None
        path = Path(text).expanduser()
        if path.exists() and path.is_file():
            return path.resolve()
    except OSError:
        return None
    return None


def extract_state_metadata(
    state: Any,
    max_preview_chars: int = MAX_PREVIEW_CHARS,
    *,
    extra_notes: list[str] | None = None,
) -> tuple[str, list[str]]:
    """Extract a safe bounded text preview and referenced existing local file paths from state.

    Never stores raw binary/base64 payloads, API keys, embedded URL credentials,
    or signed URL secrets in the preview.
    """
    parts: list[str] = []
    file_paths: list[str] = []
    seen_paths: set[str] = set()

    def _add_path(p: Path) -> None:
        resolved = str(p)
        if resolved not in seen_paths:
            seen_paths.add(resolved)
            file_paths.append(resolved)

    def _visit(item: Any) -> None:
        if isinstance(item, (str, Path)):
            existing = _safe_existing_file(item)
            if existing is not None:
                _add_path(existing)
                parts.append(f"[file: {existing}]")
            else:
                text = str(item)
                stripped = text.strip()
                if isinstance(item, str) and FILES_API_NAME_RE.match(stripped):
                    parts.append(f"[files_api: {stripped}]")
                else:
                    parts.append(sanitize_text_secrets(text))
            return

        if isinstance(item, list):
            for elem in item:
                _visit(elem)
            return

        if isinstance(item, dict):
            item_type = item.get("type")
            if item_type == "file":
                raw_ref = item.get("name") or item.get("uri")
                if isinstance(raw_ref, str) and raw_ref.strip():
                    file_name = extract_files_api_name(raw_ref)
                    if file_name is not None:
                        parts.append(f"[files_api: {file_name}]")
                    else:
                        parts.append(
                            f"[file_ref: {sanitize_url_for_display(raw_ref, redact_all_query=True)}]"
                        )
                else:
                    parts.append("[file_ref: <invalid>]")
                return

            if item_type in {"document", "image", "audio", "video"}:
                uri = item.get("uri")
                data = item.get("data")
                mime = item.get("mime_type") or "auto"
                if isinstance(uri, str) and uri.strip():
                    file_name = extract_files_api_name(uri)
                    if file_name is not None:
                        parts.append(f"[files_api {item_type} ({mime}): {file_name}]")
                    else:
                        safe_uri = sanitize_url_for_display(uri, redact_all_query=True)
                        parts.append(f"[remote {item_type} ({mime}): {safe_uri}]")
                    return
                if isinstance(data, (str, Path)):
                    existing = _safe_existing_file(data)
                    if existing is not None:
                        _add_path(existing)
                        parts.append(f"[{item_type} ({mime}): {existing}]")
                        return
                parts.append(f"[{item_type} ({mime}): <inline binary omitted>]")
                return
            if item_type == "text" and isinstance(item.get("text"), str):
                parts.append(sanitize_text_secrets(item["text"]))
                return
            parts.append(sanitize_text_secrets(json.dumps(item, ensure_ascii=False)))
            return

        parts.append(sanitize_text_secrets(str(item)))

    _visit(state)
    notes_list = [sanitize_text_secrets(note) for note in (extra_notes or []) if note]
    notes_block = "\n".join(notes_list)
    body = "\n".join(p for p in parts if p)
    if notes_block:
        reserve = len(notes_block) + (1 if body else 0)
        body_budget = max(0, max_preview_chars - reserve)
        if body and len(body) > body_budget:
            if body_budget > 16:
                body = body[: body_budget - 16].rstrip() + "\n... (truncated)"
            else:
                body = ""
        combined = f"{body}\n{notes_block}" if body else notes_block
    else:
        combined = body
    if len(combined) > max_preview_chars:
        combined = combined[: max_preview_chars - 16].rstrip() + "\n... (truncated)"
    return combined, file_paths


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class DecisionStore:
    """SQLite-backed store for evaluation history and reusable question presets."""

    def __init__(self, data_dir: str | Path | None = None) -> None:
        self.data_dir = resolve_data_dir(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "history.db"
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    model TEXT NOT NULL,
                    latency_ms REAL NOT NULL,
                    input_tokens INTEGER NOT NULL,
                    input_tokens_by_modality_json TEXT NOT NULL DEFAULT '[]',
                    state_preview TEXT NOT NULL,
                    file_paths_json TEXT NOT NULL,
                    questions_json TEXT NOT NULL,
                    answers_json TEXT NOT NULL,
                    summary_text TEXT NOT NULL,
                    label TEXT
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_runs_created_at ON runs(created_at DESC)"
            )
            existing_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(runs)").fetchall()
            }
            if "input_tokens_by_modality_json" not in existing_cols:
                conn.execute(
                    "ALTER TABLE runs ADD COLUMN input_tokens_by_modality_json TEXT NOT NULL DEFAULT '[]'"
                )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_kind ON runs(kind)")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS uploaded_files (
                    sha256 TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    api_key_fp TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    uri TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (sha256, mime_type, api_key_fp)
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_uploaded_files_expires_at ON uploaded_files(expires_at)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_uploaded_files_name ON uploaded_files(file_name)"
            )
            conn.execute("DELETE FROM uploaded_files WHERE expires_at <= ?", (time.time(),))
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS presets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    questions_json TEXT NOT NULL,
                    default_state TEXT NOT NULL,
                    is_builtin INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
                """
            )
            now = _utc_now_iso()
            for preset in BUILTIN_PRESETS:
                conn.execute(
                    """
                    INSERT INTO presets
                        (id, name, description, kind, questions_json, default_state, is_builtin, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        questions_json = excluded.questions_json
                    WHERE presets.is_builtin = 1
                      AND (presets.questions_json LIKE '%"true":%' OR presets.questions_json LIKE '%"false":%')
                    """,
                    (
                        preset["id"],
                        preset["name"],
                        preset["description"],
                        preset["kind"],
                        json.dumps(preset["questions"], ensure_ascii=False),
                        preset["default_state"],
                        now,
                    ),
                )

    def _row_to_run(self, row: sqlite3.Row, include_details: bool = True) -> dict[str, Any]:
        item: dict[str, Any] = {
            "id": row["id"],
            "created_at": row["created_at"],
            "tool_name": row["tool_name"],
            "kind": row["kind"],
            "model": row["model"],
            "latency_ms": float(row["latency_ms"]),
            "input_tokens": int(row["input_tokens"]),
            "input_tokens_by_modality": json.loads(
                row["input_tokens_by_modality_json"] or "[]"
            ),
            "state_preview": row["state_preview"],
            "file_paths": json.loads(row["file_paths_json"]),
            "summary_text": row["summary_text"],
            "label": row["label"],
        }
        if include_details:
            item["questions"] = json.loads(row["questions_json"])
            item["answers"] = json.loads(row["answers_json"])
        else:
            questions = json.loads(row["questions_json"])
            item["question_count"] = len(questions) if isinstance(questions, dict) else 0
        return item

    def _row_to_preset(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "description": row["description"],
            "kind": row["kind"],
            "questions": json.loads(row["questions_json"]),
            "default_state": row["default_state"],
            "is_builtin": bool(row["is_builtin"]),
            "updated_at": row["updated_at"],
        }

    def save_run(
        self,
        *,
        tool_name: str,
        kind: str,
        model: str,
        latency_ms: float,
        input_tokens: int,
        state: Any,
        questions: dict[str, Any],
        answers: dict[str, Any],
        summary_text: str,
        label: str | None = None,
        input_tokens_by_modality: list[dict[str, Any]] | None = None,
        extra_preview_notes: list[str] | None = None,
    ) -> dict[str, Any]:
        """Persist an evaluation run and return its stored record."""
        run_id = uuid.uuid4().hex[:12]
        created_at = _utc_now_iso()
        state_preview, file_paths = extract_state_metadata(
            state, extra_notes=extra_preview_notes
        )
        modality_usage = list(input_tokens_by_modality or [])

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    id, created_at, tool_name, kind, model, latency_ms, input_tokens,
                    input_tokens_by_modality_json, state_preview, file_paths_json,
                    questions_json, answers_json, summary_text, label
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    created_at,
                    tool_name,
                    kind,
                    model,
                    float(latency_ms),
                    int(input_tokens),
                    json.dumps(modality_usage, ensure_ascii=False),
                    state_preview,
                    json.dumps(file_paths, ensure_ascii=False),
                    json.dumps(questions, ensure_ascii=False),
                    json.dumps(answers, ensure_ascii=False),
                    summary_text,
                    label,
                ),
            )

        return {
            "id": run_id,
            "created_at": created_at,
            "tool_name": tool_name,
            "kind": kind,
            "model": model,
            "latency_ms": float(latency_ms),
            "input_tokens": int(input_tokens),
            "input_tokens_by_modality": modality_usage,
            "state_preview": state_preview,
            "file_paths": file_paths,
            "questions": questions,
            "answers": answers,
            "summary_text": summary_text,
            "label": label,
        }

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
            return self._row_to_run(row, include_details=True) if row else None

    def get_latest_run(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
            return self._row_to_run(row, include_details=True) if row else None

    def list_runs(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        kind: str | None = None,
        search: str | None = None,
        include_details: bool = False,
    ) -> dict[str, Any]:
        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))

        where_clauses: list[str] = []
        params: list[Any] = []
        if kind and kind != "all":
            where_clauses.append("kind = ?")
            params.append(kind)
        if search and search.strip():
            needle = f"%{search.strip()}%"
            where_clauses.append(
                "(summary_text LIKE ? OR state_preview LIKE ? OR questions_json LIKE ? "
                "OR tool_name LIKE ? OR COALESCE(label, '') LIKE ?)"
            )
            params.extend([needle, needle, needle, needle, needle])

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        with self._connect() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM runs {where_sql}", params
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0

            rows = conn.execute(
                f"SELECT * FROM runs {where_sql} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                [*params, safe_limit, safe_offset],
            ).fetchall()

            stats_row = conn.execute(
                """
                SELECT
                    COUNT(*) AS total_runs,
                    COALESCE(SUM(input_tokens), 0) AS total_input_tokens,
                    COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms
                FROM runs
                """
            ).fetchone()
            kind_rows = conn.execute(
                "SELECT kind, COUNT(*) AS cnt FROM runs GROUP BY kind"
            ).fetchall()

        by_kind = {str(r["kind"]): int(r["cnt"]) for r in kind_rows}
        stats = {
            "total_runs": int(stats_row["total_runs"]) if stats_row else 0,
            "total_input_tokens": int(stats_row["total_input_tokens"]) if stats_row else 0,
            "avg_latency_ms": round(float(stats_row["avg_latency_ms"]), 1) if stats_row else 0.0,
            "by_kind": by_kind,
        }

        return {
            "runs": [self._row_to_run(r, include_details=include_details) for r in rows],
            "total": total,
            "stats": stats,
        }

    def delete_run(self, run_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
            return cur.rowcount > 0

    def clear_runs(self) -> int:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM runs")
            return cur.rowcount

    def list_presets(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM presets ORDER BY is_builtin DESC, updated_at DESC"
            ).fetchall()
            return [self._row_to_preset(r) for r in rows]

    def save_preset(
        self,
        *,
        name: str,
        kind: str,
        questions: dict[str, Any],
        description: str = "",
        default_state: str = "",
        preset_id: str | None = None,
    ) -> dict[str, Any]:
        pid = preset_id.strip() if preset_id and preset_id.strip() else f"user-{uuid.uuid4().hex[:10]}"
        now = _utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT is_builtin FROM presets WHERE id = ?", (pid,)
            ).fetchone()
            is_builtin = int(existing["is_builtin"]) if existing else 0
            conn.execute(
                """
                INSERT INTO presets (id, name, description, kind, questions_json, default_state, is_builtin, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    kind = excluded.kind,
                    questions_json = excluded.questions_json,
                    default_state = excluded.default_state,
                    updated_at = excluded.updated_at
                """,
                (
                    pid,
                    name.strip() or "Untitled Preset",
                    description.strip(),
                    kind,
                    json.dumps(questions, ensure_ascii=False),
                    default_state,
                    is_builtin,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM presets WHERE id = ?", (pid,)).fetchone()
            assert row is not None
            return self._row_to_preset(row)

    def delete_preset(self, preset_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM presets WHERE id = ? AND is_builtin = 0", (preset_id,)
            )
            return cur.rowcount > 0

    def get_setting(self, key: str, default: str | None = None) -> str | None:
        with self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row is not None else default

    def set_setting(self, key: str, value: str) -> str:
        now = _utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, value, now),
            )
        return value

    def get_ui_locale(self) -> str:
        val = (self.get_setting("ui_locale", DEFAULT_UI_LOCALE) or DEFAULT_UI_LOCALE).strip().lower()
        return val if val in VALID_UI_LOCALES else DEFAULT_UI_LOCALE

    def set_ui_locale(self, locale: str) -> str:
        cleaned = (locale or "").strip().lower()
        if cleaned not in VALID_UI_LOCALES:
            raise ValueError(
                f"Unsupported ui_locale {locale!r}. Expected one of: {sorted(VALID_UI_LOCALES)}."
            )
        return self.set_setting("ui_locale", cleaned)

    def purge_expired_uploads(self, now_epoch: float | None = None) -> int:
        """Delete expired Gemini Files API upload cache rows and return count removed."""
        cutoff = time.time() if now_epoch is None else float(now_epoch)
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM uploaded_files WHERE expires_at <= ?", (cutoff,))
            return cur.rowcount

    def get_uploaded_file(
        self,
        sha256: str,
        mime_type: str,
        api_key_fp: str,
        *,
        min_valid_until: float | None = None,
    ) -> dict[str, Any] | None:
        """Look up a non-expired cached Files API upload after purging expired rows."""
        now_epoch = time.time()
        threshold = now_epoch if min_valid_until is None else float(min_valid_until)
        with self._connect() as conn:
            conn.execute("DELETE FROM uploaded_files WHERE expires_at <= ?", (now_epoch,))
            row = conn.execute(
                """
                SELECT file_name, uri, mime_type, expires_at
                FROM uploaded_files
                WHERE sha256 = ? AND mime_type = ? AND api_key_fp = ?
                """,
                (sha256, mime_type, api_key_fp),
            ).fetchone()
            if row is None:
                return None
            expires_at = float(row["expires_at"])
            if expires_at <= threshold:
                conn.execute(
                    """
                    DELETE FROM uploaded_files
                    WHERE sha256 = ? AND mime_type = ? AND api_key_fp = ?
                    """,
                    (sha256, mime_type, api_key_fp),
                )
                return None
            return {
                "name": str(row["file_name"]),
                "uri": str(row["uri"]),
                "mime_type": str(row["mime_type"]),
                "expires_at": expires_at,
            }

    def put_uploaded_file(
        self,
        *,
        sha256: str,
        mime_type: str,
        api_key_fp: str,
        file_name: str,
        uri: str,
        expires_at: float,
    ) -> None:
        """Persist a Files API upload cache entry while auto-purging expired rows."""
        now_epoch = time.time()
        now_iso = _utc_now_iso()
        with self._connect() as conn:
            conn.execute("DELETE FROM uploaded_files WHERE expires_at <= ?", (now_epoch,))
            conn.execute(
                """
                INSERT INTO uploaded_files (
                    sha256, mime_type, api_key_fp, file_name, uri, expires_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(sha256, mime_type, api_key_fp) DO UPDATE SET
                    file_name = excluded.file_name,
                    uri = excluded.uri,
                    expires_at = excluded.expires_at,
                    created_at = excluded.created_at
                """,
                (sha256, mime_type, api_key_fp, file_name, uri, float(expires_at), now_iso),
            )

    def delete_uploaded_file_by_name(self, file_name: str) -> int:
        """Evict any persisted Files API cache rows matching file_name."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM uploaded_files WHERE file_name = ?", (file_name,))
            return cur.rowcount
