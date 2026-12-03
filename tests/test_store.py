"""Unit tests for SQLite DecisionStore and state metadata extraction."""

from __future__ import annotations

from pathlib import Path

from gemini_decisions_mcp.store import (
    BUILTIN_PRESETS,
    DecisionStore,
    extract_state_metadata,
    resolve_data_dir,
)


def test_resolve_data_dir_ignores_placeholders(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("GEMINI_DECISIONS_DATA_DIR", str(tmp_path / "env-dir"))
    assert resolve_data_dir("${PLUGIN_DATA}") == (tmp_path / "env-dir").resolve()
    assert resolve_data_dir(tmp_path / "explicit") == (tmp_path / "explicit").resolve()


def test_extract_state_metadata_truncates_and_finds_files(tmp_path: Path) -> None:
    sample_file = tmp_path / "spec.md"
    sample_file.write_text("# Spec\n", encoding="utf-8")

    preview, paths = extract_state_metadata(
        [
            str(sample_file),
            {"type": "document", "data": str(sample_file), "mime_type": "text/markdown"},
            {"type": "image", "data": b"rawbytes", "mime_type": "image/png"},
            "x" * 5000,
        ],
        max_preview_chars=200,
    )
    assert paths == [str(sample_file.resolve())]
    assert len(preview) <= 200
    assert "... (truncated)" in preview
    assert "rawbytes" not in preview


def test_store_runs_and_presets_crud(tmp_path: Path) -> None:
    store = DecisionStore(data_dir=tmp_path)

    # Built-in presets seeded automatically
    presets = store.list_presets()
    assert len(presets) == len(BUILTIN_PRESETS)
    assert all(p["is_builtin"] for p in presets)

    # Save & retrieve runs
    run1 = store.save_run(
        tool_name="decision_noul",
        kind="noul",
        model="gemini-decision-1",
        latency_ms=150.5,
        input_tokens=300,
        state="git push --force",
        questions={"risk": {"type": "noul", "instructions": "High risk?"}},
        answers={"risk": {"probability": 0.91, "is_likely": True, "confidence": 0.91}},
        summary_text="[noul:risk] YES (p=0.910)",
    )
    run2 = store.save_run(
        tool_name="decision_score",
        kind="score",
        model="gemini-decision-1",
        latency_ms=250.5,
        input_tokens=500,
        state="def ok(): return 1",
        questions={"q": {"type": "score", "instructions": "Rate", "criteria": ["Low", "High"]}},
        answers={"q": {"score": 0.9, "confidence": 0.85, "legend": {"0": "Low", "1": "High"}}},
        summary_text="[score:q] 0.90/1",
        label="Code Check",
    )

    fetched = store.get_run(run1["id"])
    assert fetched is not None
    assert fetched["answers"]["risk"]["probability"] == 0.91
    assert store.get_latest_run()["id"] == run2["id"]

    listing = store.list_runs(limit=10, offset=0)
    assert listing["total"] == 2
    assert listing["stats"]["total_runs"] == 2
    assert listing["stats"]["total_input_tokens"] == 800
    assert listing["stats"]["avg_latency_ms"] == 200.5

    filtered = store.list_runs(kind="score", search="Code Check")
    assert filtered["total"] == 1
    assert filtered["runs"][0]["id"] == run2["id"]

    assert store.delete_run(run1["id"]) is True
    assert store.get_run(run1["id"]) is None
    assert store.clear_runs() == 1
    assert store.list_runs()["total"] == 0

    # Custom preset create/update/delete; built-in protected from delete
    custom = store.save_preset(
        name="My Audit",
        kind="evaluate",
        description="Custom check",
        default_state="sample",
        questions={"c1": {"type": "noul", "instructions": "Ok?"}},
    )
    assert custom["is_builtin"] is False
    updated = store.save_preset(
        preset_id=custom["id"],
        name="My Audit v2",
        kind="evaluate",
        description="Updated",
        default_state="sample2",
        questions={"c1": {"type": "noul", "instructions": "Ok v2?"}},
    )
    assert updated["name"] == "My Audit v2"
    assert store.delete_preset(custom["id"]) is True
    assert store.delete_preset(BUILTIN_PRESETS[0]["id"]) is False
