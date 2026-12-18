"""MCP Server exposing Google Gemini Decisions API primitives and MCP App UI."""

from __future__ import annotations

import argparse
import asyncio
import statistics
import time
from collections import Counter
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from .client import DecisionsClient, PreparedInput, resolve_default_model
from .formatting import format_answer, get_field
from .mime import _format_mb, plan_input
from .store import DecisionStore, extract_state_metadata
from .ui_loader import APP_MIME_TYPE, APP_URI, load_app_html
from .validation import sanitize_error_message, validate_and_normalize_questions

INLINE_UI_META: dict[str, Any] = {"ui": {"resourceUri": APP_URI}}
BOARD_UI_META: dict[str, Any] = {
    "ui": {"resourceUri": APP_URI},
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Decisions Board"},
            {"type": "global", "title": "Gemini Decisions"},
        ]
    },
}
APP_ONLY_META: dict[str, Any] = {"ui": {"visibility": ["app"]}}


def _extract_modality_tokens(raw_usage: Any) -> list[dict[str, Any]]:
    """Normalize input_tokens_by_modality from SDK objects or dicts."""
    raw_items = get_field(raw_usage, "input_tokens_by_modality", None)
    if not raw_items:
        return []
    result: list[dict[str, Any]] = []
    for entry in raw_items:
        modality = get_field(entry, "modality", None)
        tokens = get_field(entry, "tokens", get_field(entry, "token_count", None))
        if modality is None or tokens is None:
            continue
        mod_str = str(getattr(modality, "value", modality)).lower()
        result.append({"modality": mod_str, "tokens": int(tokens)})
    return result


def _merge_modality_tokens(per_run: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sum input_tokens_by_modality across ensemble runs."""
    totals: dict[str, int] = {}
    for run in per_run:
        usage = run.get("usage") or {}
        for item in usage.get("input_tokens_by_modality") or []:
            mod = str(item.get("modality", "")).lower()
            if mod:
                totals[mod] = totals.get(mod, 0) + int(item.get("tokens", 0))
    return [{"modality": mod, "tokens": tok} for mod, tok in totals.items()]


def _format_usage_tokens(usage: dict[str, Any]) -> str:
    total = int(usage.get("input_tokens", 0))
    by_mod = usage.get("input_tokens_by_modality") or []
    if by_mod and (len(by_mod) > 1 or by_mod[0].get("modality") != "text"):
        breakdown = ", ".join(f"{m['modality']}:{m['tokens']}" for m in by_mod)
        return f"{total} in ({breakdown}) / 0 out tokens"
    return f"{total} in / 0 out tokens"


def _summarize_noul(
    question_id: str, answer: dict[str, Any], usage: dict[str, Any], latency_ms: float
) -> str:
    prob = float(answer.get("probability", 0.0))
    conf = float(answer.get("confidence", 0.0))
    verdict = "YES" if prob >= 0.5 else "NO"
    return (
        f"[noul:{question_id}] {verdict} (p={prob:.3f}, conf={conf:.3f}) | "
        f"{_format_usage_tokens(usage)} | {latency_ms:.1f}ms"
    )


def _summarize_choice(
    question_id: str, answer: dict[str, Any], usage: dict[str, Any], latency_ms: float
) -> str:
    choice = answer.get("choice")
    conf = float(answer.get("confidence", 0.0))
    probs = answer.get("probabilities", {}) or {}
    top_items = sorted(probs.items(), key=lambda kv: float(kv[1]), reverse=True)[:3]
    top_str = ", ".join(f"{k}:{float(v):.2f}" for k, v in top_items)
    extra = f" | top: {top_str}" if top_str else ""
    return (
        f"[choice:{question_id}] {choice} (conf={conf:.3f}){extra} | "
        f"{_format_usage_tokens(usage)} | {latency_ms:.1f}ms"
    )


def _summarize_score(
    question_id: str, answer: dict[str, Any], usage: dict[str, Any], latency_ms: float
) -> str:
    score = float(answer.get("score", 0.0))
    conf = float(answer.get("confidence", 0.0))
    legend = answer.get("legend", {}) or {}
    max_level = max((int(k) for k in legend if str(k).isdigit()), default=0)
    scale = f"/{max_level}" if max_level > 0 else ""
    return (
        f"[score:{question_id}] {score:.2f}{scale} (conf={conf:.3f}) | "
        f"{_format_usage_tokens(usage)} | {latency_ms:.1f}ms"
    )


def _summarize_evaluate(
    questions: dict[str, dict[str, Any]],
    answers: dict[str, dict[str, Any]],
    usage: dict[str, Any],
    latency_ms: float,
) -> str:
    lines: list[str] = [
        f"[evaluate] {len(answers)} questions | {_format_usage_tokens(usage)} | {latency_ms:.1f}ms"
    ]
    for q_id, ans in answers.items():
        q_type = questions.get(q_id, {}).get("type", "unknown")
        if q_type == "noul" or "probability" in ans:
            p = float(ans.get("probability", 0.0))
            tag = "PASS" if p >= 0.7 else ("FAIL" if p <= 0.3 else "REVIEW")
            lines.append(f"- {q_id} (noul): {tag} p={p:.3f}")
        elif q_type == "choice" or "choice" in ans:
            lines.append(
                f"- {q_id} (choice): {ans.get('choice')} (conf={float(ans.get('confidence', 0.0)):.2f})"
            )
        elif q_type == "score" or "score" in ans:
            lines.append(
                f"- {q_id} (score): {float(ans.get('score', 0.0)):.2f} "
                f"(conf={float(ans.get('confidence', 0.0)):.2f})"
            )
        else:
            lines.append(f"- {q_id}: {ans}")
    return "\n".join(lines)


def _aggregate_ensemble(
    questions: dict[str, dict[str, Any]],
    per_run_results: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute per-question ensemble statistics across repeated Decisions API calls."""
    aggregated: dict[str, Any] = {}
    for q_id, q_cfg in questions.items():
        q_type = q_cfg.get("type", "unknown")
        samples = [r["answers"].get(q_id, {}) for r in per_run_results]

        if q_type == "noul":
            probs = [float(s.get("probability", 0.0)) for s in samples]
            mean_p = statistics.fmean(probs) if probs else 0.0
            med_p = statistics.median(probs) if probs else 0.0
            stdev_p = statistics.pstdev(probs) if len(probs) > 1 else 0.0
            yes_votes = sum(1 for p in probs if p >= 0.5)
            aggregated[q_id] = {
                "type": "noul",
                "probability": round(mean_p, 4),
                "is_likely": mean_p >= 0.5,
                "confidence": round(max(mean_p, 1.0 - mean_p), 4),
                "mean_probability": round(mean_p, 4),
                "median_probability": round(med_p, 4),
                "min_probability": round(min(probs), 4) if probs else 0.0,
                "max_probability": round(max(probs), 4) if probs else 0.0,
                "stdev_probability": round(stdev_p, 4),
                "yes_votes": yes_votes,
                "no_votes": len(probs) - yes_votes,
                "samples": probs,
            }
        elif q_type == "score":
            scores = [float(s.get("score", 0.0)) for s in samples]
            mean_s = statistics.fmean(scores) if scores else 0.0
            med_s = statistics.median(scores) if scores else 0.0
            stdev_s = statistics.pstdev(scores) if len(scores) > 1 else 0.0
            legend = samples[0].get("legend", {}) if samples else {}
            aggregated[q_id] = {
                "type": "score",
                "score": round(mean_s, 4),
                "confidence": round(
                    statistics.fmean([float(s.get("confidence", 0.0)) for s in samples]), 4
                )
                if samples
                else 0.0,
                "legend": legend,
                "mean_score": round(mean_s, 4),
                "median_score": round(med_s, 4),
                "min_score": round(min(scores), 4) if scores else 0.0,
                "max_score": round(max(scores), 4) if scores else 0.0,
                "stdev_score": round(stdev_s, 4),
                "samples": scores,
            }
        elif q_type == "choice":
            choices = [s.get("choice") for s in samples]
            counts = Counter(c for c in choices if c is not None)
            majority_choice, top_votes = counts.most_common(1)[0] if counts else (None, 0)
            all_keys: set[str] = set()
            for s in samples:
                all_keys.update((s.get("probabilities") or {}).keys())
            mean_probs = {
                k: round(
                    statistics.fmean([float((s.get("probabilities") or {}).get(k, 0.0)) for s in samples]),
                    4,
                )
                for k in sorted(all_keys)
            }
            aggregated[q_id] = {
                "type": "choice",
                "choice": majority_choice,
                "confidence": round(top_votes / len(samples), 4) if samples else 0.0,
                "agreement_rate": round(top_votes / len(samples), 4) if samples else 0.0,
                "vote_counts": dict(counts),
                "probabilities": mean_probs,
                "samples": choices,
            }
        else:
            aggregated[q_id] = {"type": q_type, "samples": samples}
    return aggregated


def _is_stale_cached_file_error(exc: Exception) -> bool:
    """Return True if an error indicates a cached Gemini Files API upload expired or vanished."""
    msg = str(exc).lower()
    has_missing_signal = any(
        token in msg
        for token in ("404", "not found", "403", "permission_denied", "expired", "does not exist")
    )
    has_file_signal = "files/" in msg or "file" in msg
    return has_missing_signal and has_file_signal


def _build_preview_notes(prepared: PreparedInput) -> list[str]:
    notes: list[str] = []
    for entry in prepared.auto_uploaded:
        path_name = Path(entry["path"]).name
        file_name = entry["file_name"]
        tag = "auto_upload cached" if entry.get("cached") else "auto_upload"
        notes.append(f"[{tag}: {path_name} -> {file_name}]")
    return notes


def _build_transport_info(prepared: PreparedInput) -> dict[str, Any] | None:
    if not (prepared.auto_uploaded or prepared.resolved_files or prepared.remote_uris):
        return None
    return {
        "auto_uploaded": prepared.auto_uploaded,
        "resolved_files": prepared.resolved_files,
        "remote_uris": prepared.remote_uris,
    }


def _summarize_dry_run(
    model: str,
    questions: dict[str, dict[str, Any]],
    input_plan: Any,
) -> str:
    budget_label = (
        _format_mb(input_plan.max_inline_bytes)
        if input_plan.max_inline_bytes > 0
        else "unlimited"
    )
    header = (
        f"[dry_run] valid | {len(questions)} question(s) | model={model} | "
        f"{len(input_plan.items)} input item(s) | "
        f"inline={_format_mb(input_plan.total_inline_bytes)} / {budget_label} | "
        "no API call made"
    )
    lines = [header]
    for item in input_plan.items:
        target = item.file_name or item.display_uri or (str(item.local_path) if item.local_path else item.mime_type or "text")
        mime_part = f" ({item.mime_type})" if item.mime_type else ""
        size_part = f" raw={_format_mb(item.raw_bytes)}" if item.raw_bytes >= 1024 * 1024 else f" raw={item.raw_bytes}B"
        lines.append(f"  - [{item.transport}]{mime_part}: {target}{size_part}")
    return "\n".join(lines)


def _tool_result(summary_text: str, payload: dict[str, Any]) -> CallToolResult:
    return CallToolResult(
        content=[TextContent(type="text", text=summary_text)],
        structured_content=payload,
    )


def _normalize_questions(questions: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Validate and normalize question definitions for Decisions API compatibility."""
    return validate_and_normalize_questions(questions)


def create_server(
    default_api_key: str | None = None,
    data_dir: str | Path | None = None,
    app_html_path: str | Path | None = None,
) -> MCPServer:
    """Create and configure the Gemini Decisions MCP Server with MCP App UI."""
    server = MCPServer(
        name="gemini-decisions",
        instructions=(
            "MCP server routing System One decision and evaluation requests to Google Gemini "
            "Decisions API (gemini-decision-2). Supports multimodal input (Excel, Word, "
            "PowerPoint, PDF, Images, Audio, Video, Text) with zero output tokens, calibrated "
            "probabilities, and an interactive Antigravity MCP App UI (inline cards, side-pane "
            "audit board, and sidebar history/experiment workbench)."
        ),
    )
    store = DecisionStore(data_dir=data_dir)
    decisions_client = DecisionsClient(
        default_api_key=default_api_key,
        upload_cache_store=store,
    )

    def _ui_result(summary_text: str, payload: dict[str, Any]) -> CallToolResult:
        enriched = dict(payload)
        enriched.setdefault("ui_locale", store.get_ui_locale())
        return _tool_result(summary_text, enriched)

    @server.resource(
        APP_URI,
        name="Gemini Decisions App",
        title="Gemini Decisions UI",
        description="Interactive MCP App UI for Gemini Decisions (inline, side pane, and full page).",
        mime_type=APP_MIME_TYPE,
        meta={"ui": {"prefersBorder": False}},
    )
    def gemini_decisions_app_html() -> str:
        return load_app_html(app_html_path)

    async def _raw_evaluate(
        state: str | dict[str, Any] | list[Any],
        questions: dict[str, dict[str, Any]],
        model: str | None = None,
        api_key: str | None = None,
        prepared: PreparedInput | None = None,
    ) -> dict[str, Any]:
        resolved_model = resolve_default_model(model)
        normalized_questions = _normalize_questions(questions)
        owns_prepared = prepared is None
        input_plan = None
        if prepared is None:
            input_plan = plan_input(state)
            prepared = await decisions_client.prepare_input(input_plan, api_key=api_key)

        started = time.perf_counter()
        try:
            try:
                res = await decisions_client.create_decision(
                    input_data=prepared.input_data,
                    questions=normalized_questions,
                    model=resolved_model,
                    api_key=api_key,
                )
            except ToolError as exc:
                cached_names = prepared.used_cached_uploads
                if owns_prepared and input_plan is not None and cached_names and _is_stale_cached_file_error(exc):
                    for stale_name in cached_names:
                        decisions_client.evict_cached_file(stale_name)
                    if decisions_client.delete_uploaded_files and prepared.uploaded_file_names:
                        await decisions_client.delete_files(prepared.uploaded_file_names, api_key=api_key)
                    prepared = await decisions_client.prepare_input(
                        input_plan, api_key=api_key, bypass_cache=True
                    )
                    res = await decisions_client.create_decision(
                        input_data=prepared.input_data,
                        questions=normalized_questions,
                        model=resolved_model,
                        api_key=api_key,
                    )
                else:
                    raise
        finally:
            if owns_prepared and decisions_client.delete_uploaded_files and prepared.uploaded_file_names:
                await decisions_client.delete_files(prepared.uploaded_file_names, api_key=api_key)
        latency_ms = round((time.perf_counter() - started) * 1000, 1)

        prompt_feedback = get_field(res, "prompt_feedback", None)
        block_reason = (
            get_field(prompt_feedback, "block_reason", None)
            if prompt_feedback is not None
            else None
        )
        if block_reason:
            reason_str = str(getattr(block_reason, "value", block_reason))
            block_msg = get_field(prompt_feedback, "block_reason_message", None)
            detail = f": {sanitize_error_message(str(block_msg))}" if block_msg else ""
            raise ToolError(
                f"Gemini Decisions API blocked the input (block_reason={reason_str}{detail}). "
                "No decision answers were returned. Re-sending the same input will not succeed; "
                "revise or redact the input or question."
            )

        raw_answers = get_field(res, "answers", None) or {}
        formatted_answers: dict[str, Any] = {}
        missing_ids: list[str] = []
        for q_id, q_cfg in normalized_questions.items():
            q_type = q_cfg.get("type", "unknown")
            ans_obj = (
                raw_answers.get(q_id)
                if isinstance(raw_answers, dict)
                else getattr(raw_answers, q_id, None)
            )
            if ans_obj is None:
                missing_ids.append(q_id)
                continue
            formatted_answers[q_id] = format_answer(q_type, ans_obj)

        if missing_ids:
            raise ToolError(
                f"Gemini Decisions API returned no answer for question(s): {missing_ids}. "
                "The response may have been filtered or incomplete; refusing to fabricate fallback scores."
            )

        raw_usage = get_field(res, "usage", {})
        usage = {
            "input_tokens": int(
                get_field(
                    raw_usage, "input_tokens", get_field(raw_usage, "total_input_tokens", 0)
                )
                or 0
            ),
            "output_tokens": 0,
            "input_tokens_by_modality": _extract_modality_tokens(raw_usage),
        }

        return {
            "answers": formatted_answers,
            "questions": normalized_questions,
            "usage": usage,
            "latency_ms": latency_ms,
            "model": resolved_model,
            "preview_notes": _build_preview_notes(prepared),
            "transport": _build_transport_info(prepared),
        }

    async def _handle_evaluate(
        state: str | dict[str, Any] | list[Any],
        questions: dict[str, dict[str, Any]],
        model: str | None = None,
        api_key: str | None = None,
        tool_name: str = "decision_evaluate",
        label: str | None = None,
        dry_run: bool = False,
    ) -> CallToolResult:
        if dry_run:
            resolved_model = resolve_default_model(model)
            normalized_questions = _normalize_questions(questions)
            input_plan = plan_input(state)
            state_preview, file_paths = extract_state_metadata(state)
            summary = _summarize_dry_run(resolved_model, normalized_questions, input_plan)
            payload: dict[str, Any] = {
                "view": "inline",
                "kind": "dry_run",
                "dry_run": True,
                "valid": True,
                "model": resolved_model,
                "questions": normalized_questions,
                "question_count": len(normalized_questions),
                "input_plan": input_plan.to_summary_dict(),
                "state_preview": state_preview,
                "file_paths": file_paths,
                "summary_text": summary,
            }
            return _ui_result(summary, payload)

        eval_res = await _raw_evaluate(
            state=state,
            questions=questions,
            model=model,
            api_key=api_key,
        )
        normalized_questions = eval_res["questions"]
        summary = _summarize_evaluate(
            normalized_questions, eval_res["answers"], eval_res["usage"], eval_res["latency_ms"]
        )
        stored = store.save_run(
            tool_name=tool_name,
            kind="evaluate",
            model=eval_res["model"],
            latency_ms=eval_res["latency_ms"],
            input_tokens=eval_res["usage"]["input_tokens"],
            input_tokens_by_modality=eval_res["usage"]["input_tokens_by_modality"],
            state=state,
            questions=normalized_questions,
            answers=eval_res["answers"],
            summary_text=summary,
            label=label,
            extra_preview_notes=eval_res["preview_notes"],
        )
        payload = {
            "view": "inline",
            "kind": "evaluate",
            "run_id": stored["id"],
            "created_at": stored["created_at"],
            "answers": eval_res["answers"],
            "questions": normalized_questions,
            "state_preview": stored["state_preview"],
            "file_paths": stored["file_paths"],
            "summary_text": summary,
            "usage": eval_res["usage"],
            "latency_ms": eval_res["latency_ms"],
            "model": eval_res["model"],
        }
        if eval_res["transport"] is not None:
            payload["transport"] = eval_res["transport"]
        return _ui_result(summary, payload)

    async def _handle_noul(
        state: str | dict[str, Any] | list[Any],
        instructions: str | dict[str, Any] | list[Any],
        criteria: dict[str, str] | None = None,
        model: str | None = None,
        question_id: str = "noul",
        api_key: str | None = None,
    ) -> CallToolResult:
        q_def: dict[str, Any] = {
            "type": "noul",
            "instructions": instructions,
        }
        if criteria:
            q_def["criteria"] = criteria
        questions = {question_id: q_def}

        eval_res = await _raw_evaluate(
            state=state,
            questions=questions,
            model=model,
            api_key=api_key,
        )
        normalized_questions = eval_res["questions"]
        answer = eval_res["answers"].get(question_id, {})
        summary = _summarize_noul(question_id, answer, eval_res["usage"], eval_res["latency_ms"])
        stored = store.save_run(
            tool_name="decision_noul",
            kind="noul",
            model=eval_res["model"],
            latency_ms=eval_res["latency_ms"],
            input_tokens=eval_res["usage"]["input_tokens"],
            input_tokens_by_modality=eval_res["usage"]["input_tokens_by_modality"],
            state=state,
            questions=normalized_questions,
            answers=eval_res["answers"],
            summary_text=summary,
            extra_preview_notes=eval_res["preview_notes"],
        )
        payload = {
            "view": "inline",
            "kind": "noul",
            "run_id": stored["id"],
            "created_at": stored["created_at"],
            "question_id": question_id,
            "probability": answer.get("probability", 0.0),
            "is_likely": answer.get("is_likely", False),
            "confidence": answer.get("confidence", 0.0),
            "answers": eval_res["answers"],
            "questions": normalized_questions,
            "state_preview": stored["state_preview"],
            "file_paths": stored["file_paths"],
            "summary_text": summary,
            "usage": eval_res["usage"],
            "latency_ms": eval_res["latency_ms"],
            "model": eval_res["model"],
        }
        if eval_res["transport"] is not None:
            payload["transport"] = eval_res["transport"]
        return _ui_result(summary, payload)

    async def _handle_choice(
        state: str | dict[str, Any] | list[Any],
        instructions: str | dict[str, Any] | list[Any],
        criteria: dict[str, str | None],
        model: str | None = None,
        question_id: str = "choice",
        api_key: str | None = None,
    ) -> CallToolResult:
        q_def = {
            "type": "choice",
            "instructions": instructions,
            "criteria": criteria,
        }
        questions = {question_id: q_def}
        eval_res = await _raw_evaluate(
            state=state,
            questions=questions,
            model=model,
            api_key=api_key,
        )
        normalized_questions = eval_res["questions"]
        answer = eval_res["answers"].get(question_id, {})
        summary = _summarize_choice(question_id, answer, eval_res["usage"], eval_res["latency_ms"])
        stored = store.save_run(
            tool_name="decision_choice",
            kind="choice",
            model=eval_res["model"],
            latency_ms=eval_res["latency_ms"],
            input_tokens=eval_res["usage"]["input_tokens"],
            input_tokens_by_modality=eval_res["usage"]["input_tokens_by_modality"],
            state=state,
            questions=normalized_questions,
            answers=eval_res["answers"],
            summary_text=summary,
            extra_preview_notes=eval_res["preview_notes"],
        )
        payload = {
            "view": "inline",
            "kind": "choice",
            "run_id": stored["id"],
            "created_at": stored["created_at"],
            "question_id": question_id,
            "choice": answer.get("choice"),
            "confidence": answer.get("confidence", 0.0),
            "probabilities": answer.get("probabilities", {}),
            "answers": eval_res["answers"],
            "questions": normalized_questions,
            "state_preview": stored["state_preview"],
            "file_paths": stored["file_paths"],
            "summary_text": summary,
            "usage": eval_res["usage"],
            "latency_ms": eval_res["latency_ms"],
            "model": eval_res["model"],
        }
        if eval_res["transport"] is not None:
            payload["transport"] = eval_res["transport"]
        return _ui_result(summary, payload)

    async def _handle_score(
        state: str | dict[str, Any] | list[Any],
        instructions: str | dict[str, Any] | list[Any],
        criteria: list[str],
        model: str | None = None,
        question_id: str = "score",
        api_key: str | None = None,
    ) -> CallToolResult:
        q_def = {
            "type": "score",
            "instructions": instructions,
            "criteria": criteria,
        }
        questions = {question_id: q_def}
        eval_res = await _raw_evaluate(
            state=state,
            questions=questions,
            model=model,
            api_key=api_key,
        )
        normalized_questions = eval_res["questions"]
        answer = eval_res["answers"].get(question_id, {})
        summary = _summarize_score(question_id, answer, eval_res["usage"], eval_res["latency_ms"])
        stored = store.save_run(
            tool_name="decision_score",
            kind="score",
            model=eval_res["model"],
            latency_ms=eval_res["latency_ms"],
            input_tokens=eval_res["usage"]["input_tokens"],
            input_tokens_by_modality=eval_res["usage"]["input_tokens_by_modality"],
            state=state,
            questions=normalized_questions,
            answers=eval_res["answers"],
            summary_text=summary,
            extra_preview_notes=eval_res["preview_notes"],
        )
        payload = {
            "view": "inline",
            "kind": "score",
            "run_id": stored["id"],
            "created_at": stored["created_at"],
            "question_id": question_id,
            "score": answer.get("score", 0.0),
            "confidence": answer.get("confidence", 0.0),
            "legend": answer.get("legend", {}),
            "probabilities": answer.get("probabilities", {}),
            "answers": eval_res["answers"],
            "questions": normalized_questions,
            "state_preview": stored["state_preview"],
            "file_paths": stored["file_paths"],
            "summary_text": summary,
            "usage": eval_res["usage"],
            "latency_ms": eval_res["latency_ms"],
            "model": eval_res["model"],
        }
        if eval_res["transport"] is not None:
            payload["transport"] = eval_res["transport"]
        return _ui_result(summary, payload)

    _EVALUATE_DESC = (
        "Evaluate multimodal state (Excel, Word, PPTX, PDF, media, files/<id>, HTTPS media URI "
        "dicts, code, text) against multiple typed questions in parallel using Gemini Decisions API. "
        "Large local files automatically upload via Gemini Files API. Set dry_run=True for offline "
        "pre-flight validation and transport planning without making an API call."
    )
    _NOUL_DESC = (
        "Evaluate a binary (yes/no) question against multimodal input (Excel, PDF, media, "
        "files/<id>, HTTPS media URI dicts, text). Returns calibrated probability (0.0 to 1.0) and confidence."
    )
    _CHOICE_DESC = (
        "Select one option from a defined set of 2 to 255 choices over multimodal input "
        "(local files, files/<id>, HTTPS media URI dicts, text). "
        "Returns selected choice, confidence, and probability distribution."
    )
    _SCORE_DESC = (
        "Rate multimodal input (local files, files/<id>, HTTPS media URI dicts, text) along an "
        "ordered rubric of at least two descriptive levels. Returns a weighted float score and confidence."
    )

    async def decision_evaluate(
        state: str | dict[str, Any] | list[Any],
        questions: dict[str, dict[str, Any]],
        model: str | None = None,
        api_key: str | None = None,
        dry_run: bool = False,
    ) -> CallToolResult:
        return await _handle_evaluate(
            state=state, questions=questions, model=model, api_key=api_key, dry_run=dry_run
        )

    async def decision_noul(
        state: str | dict[str, Any] | list[Any],
        instructions: str | dict[str, Any] | list[Any],
        criteria: dict[str, str] | None = None,
        model: str | None = None,
        question_id: str = "noul",
        api_key: str | None = None,
    ) -> CallToolResult:
        return await _handle_noul(
            state=state,
            instructions=instructions,
            criteria=criteria,
            model=model,
            question_id=question_id,
            api_key=api_key,
        )

    async def decision_choice(
        state: str | dict[str, Any] | list[Any],
        instructions: str | dict[str, Any] | list[Any],
        criteria: dict[str, str | None],
        model: str | None = None,
        question_id: str = "choice",
        api_key: str | None = None,
    ) -> CallToolResult:
        return await _handle_choice(
            state=state,
            instructions=instructions,
            criteria=criteria,
            model=model,
            question_id=question_id,
            api_key=api_key,
        )

    async def decision_score(
        state: str | dict[str, Any] | list[Any],
        instructions: str | dict[str, Any] | list[Any],
        criteria: list[str],
        model: str | None = None,
        question_id: str = "score",
        api_key: str | None = None,
    ) -> CallToolResult:
        return await _handle_score(
            state=state,
            instructions=instructions,
            criteria=criteria,
            model=model,
            question_id=question_id,
            api_key=api_key,
        )

    tool_specs = [
        ("decision_evaluate", decision_evaluate, _EVALUATE_DESC, "Parallel Decision Evaluation"),
        ("decision_noul", decision_noul, _NOUL_DESC, "Binary Decision (Noul)"),
        ("decision_choice", decision_choice, _CHOICE_DESC, "Categorical Decision (Choice)"),
        ("decision_score", decision_score, _SCORE_DESC, "Rubric Decision (Score)"),
    ]

    for primary_name, fn, desc, title in tool_specs:
        server.add_tool(
            fn,
            name=primary_name,
            title=title,
            description=desc,
            meta=INLINE_UI_META,
        )

    # --- Entrypoint tool for Side Pane (aux_pane) & Sidebar Full Page (global) ---
    async def open_decisions_board(
        run_id: str | None = None,
        tab: str | None = None,
    ) -> CallToolResult:
        """Open the interactive Gemini Decisions Audit Board / Workbench."""
        active_run = store.get_run(run_id) if run_id else store.get_latest_run()
        listing = store.list_runs(limit=30, offset=0, include_details=False)
        presets = store.list_presets()
        stats = listing["stats"]

        summary = (
            f"Opened Gemini Decisions Board ({stats['total_runs']} saved runs, "
            f"{len(presets)} presets)."
        )
        if active_run:
            summary += f" Latest run: {active_run['id']} ({active_run['kind']})."

        payload = {
            "view": "board",
            "tab": tab or "audit",
            "active_run": active_run,
            "runs": listing["runs"],
            "total_runs": listing["total"],
            "stats": stats,
            "presets": presets,
        }
        return _ui_result(summary, payload)

    server.add_tool(
        open_decisions_board,
        name="open_decisions_board",
        title="Decisions Board",
        description=(
            "Open the Gemini Decisions interactive Audit Board (side pane) or full-page "
            "History & Experiment Workbench (sidebar). All arguments are optional."
        ),
        meta=BOARD_UI_META,
    )

    # --- App-only tools (hidden from the model, callable only by the MCP App UI) ---
    async def app_list_runs(
        limit: int = 50,
        offset: int = 0,
        kind: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        return store.list_runs(
            limit=limit, offset=offset, kind=kind, search=search, include_details=False
        )

    async def app_get_run(run_id: str) -> dict[str, Any]:
        run = store.get_run(run_id)
        if run is None:
            raise ToolError(f"Run not found: {run_id}")
        return {"run": run}

    async def app_delete_run(run_id: str) -> dict[str, Any]:
        deleted = store.delete_run(run_id)
        return {"deleted": deleted, "run_id": run_id}

    async def app_clear_runs() -> dict[str, Any]:
        count = store.clear_runs()
        return {"cleared": count}

    async def app_rerun_decision(
        state: str | dict[str, Any] | list[Any],
        questions: dict[str, dict[str, Any]],
        model: str | None = None,
        label: str | None = None,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        if not questions:
            raise ToolError("At least one question is required.")
        eval_res = await _raw_evaluate(
            state=state,
            questions=questions,
            model=model,
            api_key=api_key,
        )
        normalized_questions = eval_res["questions"]
        if len(normalized_questions) == 1:
            q_id, q_cfg = next(iter(normalized_questions.items()))
            q_type = q_cfg.get("type", "evaluate")
            ans = eval_res["answers"].get(q_id, {})
            if q_type == "noul":
                summary = _summarize_noul(q_id, ans, eval_res["usage"], eval_res["latency_ms"])
                kind = "noul"
            elif q_type == "choice":
                summary = _summarize_choice(q_id, ans, eval_res["usage"], eval_res["latency_ms"])
                kind = "choice"
            elif q_type == "score":
                summary = _summarize_score(q_id, ans, eval_res["usage"], eval_res["latency_ms"])
                kind = "score"
            else:
                summary = _summarize_evaluate(
                    normalized_questions,
                    eval_res["answers"],
                    eval_res["usage"],
                    eval_res["latency_ms"],
                )
                kind = "evaluate"
        else:
            summary = _summarize_evaluate(
                normalized_questions, eval_res["answers"], eval_res["usage"], eval_res["latency_ms"]
            )
            kind = "evaluate"

        stored = store.save_run(
            tool_name="app_rerun_decision",
            kind=kind,
            model=eval_res["model"],
            latency_ms=eval_res["latency_ms"],
            input_tokens=eval_res["usage"]["input_tokens"],
            input_tokens_by_modality=eval_res["usage"]["input_tokens_by_modality"],
            state=state,
            questions=normalized_questions,
            answers=eval_res["answers"],
            summary_text=summary,
            label=label or "UI Evaluation",
            extra_preview_notes=eval_res["preview_notes"],
        )
        return {"run": stored}

    async def app_run_ensemble(
        state: str | dict[str, Any] | list[Any],
        questions: dict[str, dict[str, Any]],
        runs: int = 3,
        model: str | None = None,
        label: str | None = None,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        if not questions:
            raise ToolError("At least one question is required.")
        normalized_questions = _normalize_questions(questions)
        resolved_model = resolve_default_model(model)
        num_runs = max(2, min(int(runs), 7))
        input_plan = plan_input(state)
        prepared = await decisions_client.prepare_input(input_plan, api_key=api_key)
        started = time.perf_counter()
        try:
            per_run = await asyncio.gather(
                *[
                    _raw_evaluate(
                        state=state,
                        questions=normalized_questions,
                        model=resolved_model,
                        api_key=api_key,
                        prepared=prepared,
                    )
                    for _ in range(num_runs)
                ]
            )
        finally:
            if decisions_client.delete_uploaded_files and prepared.uploaded_file_names:
                await decisions_client.delete_files(prepared.uploaded_file_names, api_key=api_key)
        total_latency_ms = round((time.perf_counter() - started) * 1000, 1)
        total_input_tokens = sum(r["usage"]["input_tokens"] for r in per_run)
        merged_modality_tokens = _merge_modality_tokens(list(per_run))
        aggregated = _aggregate_ensemble(normalized_questions, list(per_run))

        summary = (
            f"[ensemble x{num_runs}] {len(normalized_questions)} questions | "
            f"{total_input_tokens} total in tokens | {total_latency_ms:.1f}ms wall"
        )
        stored = store.save_run(
            tool_name="app_run_ensemble",
            kind="ensemble",
            model=resolved_model,
            latency_ms=total_latency_ms,
            input_tokens=total_input_tokens,
            input_tokens_by_modality=merged_modality_tokens,
            state=state,
            questions=normalized_questions,
            answers=aggregated,
            summary_text=summary,
            label=label or f"Ensemble x{num_runs}",
            extra_preview_notes=_build_preview_notes(prepared),
        )
        return {
            "run": stored,
            "runs_count": num_runs,
            "per_run_latencies_ms": [r["latency_ms"] for r in per_run],
        }

    async def app_list_presets() -> dict[str, Any]:
        return {"presets": store.list_presets()}

    async def app_save_preset(
        name: str,
        kind: str,
        questions: dict[str, dict[str, Any]],
        description: str = "",
        default_state: str = "",
        preset_id: str | None = None,
    ) -> dict[str, Any]:
        preset = store.save_preset(
            name=name,
            kind=kind,
            questions=questions,
            description=description,
            default_state=default_state,
            preset_id=preset_id,
        )
        return {"preset": preset}

    async def app_delete_preset(preset_id: str) -> dict[str, Any]:
        deleted = store.delete_preset(preset_id)
        return {"deleted": deleted, "preset_id": preset_id}

    async def app_get_settings() -> dict[str, Any]:
        return {"ui_locale": store.get_ui_locale()}

    async def app_set_ui_locale(locale: str) -> dict[str, Any]:
        try:
            saved = store.set_ui_locale(locale)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        return {"ui_locale": saved}

    app_only_tools = [
        ("app_list_runs", app_list_runs, "List saved decision runs and aggregate metrics."),
        ("app_get_run", app_get_run, "Fetch full details for a single saved run."),
        ("app_delete_run", app_delete_run, "Delete a single run from history."),
        ("app_clear_runs", app_clear_runs, "Clear all saved decision runs."),
        ("app_rerun_decision", app_rerun_decision, "Execute a What-if or Playground decision directly from the UI."),
        ("app_run_ensemble", app_run_ensemble, "Execute repeated parallel calls and compute ensemble statistics."),
        ("app_list_presets", app_list_presets, "List built-in and user-defined question presets."),
        ("app_save_preset", app_save_preset, "Create or update a reusable question preset."),
        ("app_delete_preset", app_delete_preset, "Delete a user-defined preset."),
        ("app_get_settings", app_get_settings, "Fetch persisted MCP App UI settings (such as ui_locale)."),
        ("app_set_ui_locale", app_set_ui_locale, "Persist MCP App UI language preference ('auto', 'ja', or 'en')."),
    ]
    for name, fn, desc in app_only_tools:
        server.add_tool(fn, name=name, description=desc, meta=APP_ONLY_META)

    return server


def main() -> None:
    """CLI entrypoint for Gemini Decisions MCP Server."""
    parser = argparse.ArgumentParser(description="Gemini Decisions MCP Server")
    parser.add_argument(
        "--api-key",
        default=None,
        help="Gemini API Key (defaults to GEMINI_API_KEY env variable or .env)",
    )
    parser.add_argument(
        "--data-dir",
        default=None,
        help="Directory for SQLite history and presets (defaults to GEMINI_DECISIONS_DATA_DIR or ~/.local/share/gemini-decisions-mcp).",
    )
    parser.add_argument(
        "--app-html",
        default=None,
        help="Optional override path to the single-file MCP App HTML (for UI hot-reload development).",
    )
    args = parser.parse_args()

    server = create_server(
        default_api_key=args.api_key,
        data_dir=args.data_dir,
        app_html_path=args.app_html,
    )
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
