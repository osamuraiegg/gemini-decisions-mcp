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
        model="gemini-decision-2",
        latency_ms=150.5,
        input_tokens=300,
        input_tokens_by_modality=[
            {"modality": "text", "tokens": 200},
            {"modality": "image", "tokens": 100},
        ],
        state="git push --force",
        questions={"risk": {"type": "noul", "instructions": "High risk?"}},
        answers={"risk": {"probability": 0.91, "is_likely": True, "confidence": 0.91}},
        summary_text="[noul:risk] YES (p=0.910)",
    )
    run2 = store.save_run(
        tool_name="decision_score",
        kind="score",
        model="gemini-decision-2",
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
    assert fetched["input_tokens_by_modality"] == [
        {"modality": "text", "tokens": 200},
        {"modality": "image", "tokens": 100},
    ]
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


def test_store_migrates_legacy_db_without_modality_column(tmp_path: Path) -> None:
    import sqlite3

    db_path = tmp_path / "history.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE runs (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                tool_name TEXT NOT NULL,
                kind TEXT NOT NULL,
                model TEXT NOT NULL,
                latency_ms REAL NOT NULL,
                input_tokens INTEGER NOT NULL,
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
            """
            INSERT INTO runs VALUES (
                'old1', '2026-11-15T00:00:00Z', 'decision_noul', 'noul', 'gemini-decision-1',
                120.0, 50, 'hello', '[]', '{}', '{}', 'summary', NULL
            )
            """
        )

    store = DecisionStore(data_dir=tmp_path)
    migrated = store.get_run("old1")
    assert migrated is not None
    assert migrated["input_tokens_by_modality"] == []


def test_extract_state_metadata_redacts_signed_urls_and_handles_remote_refs() -> None:
    preview, paths = extract_state_metadata(
        [
            "files/abc123",
            {"type": "file", "name": "files/def456"},
            {
                "type": "image",
                "uri": "https://storage.googleapis.com/b/pic.png?X-Goog-Signature=supersecret&foo=bar",
                "mime_type": "image/png",
            },
            "Inspect https://alice:hunter2@example.com/path?page=2&token=tok_secret#access_token=frag_secret and AIzaSyDummyKey12345678901234567890",
            "https://generativelanguage.googleapis.com/v1beta/files/bare_text_url?key=AIzaSyAnotherSecret123456789012345",
        ],
        extra_notes=["[auto_upload: video.mp4 -> files/up789]"],
    )
    assert paths == []
    assert "[files_api: files/abc123]" in preview
    assert "[files_api: files/def456]" in preview
    assert "[files_api: files/bare_text_url]" not in preview
    assert "[remote image (image/png): https://storage.googleapis.com/b/pic.png?[REDACTED]]" in preview
    assert "supersecret" not in preview
    assert "hunter2" not in preview
    assert "tok_secret" not in preview
    assert "frag_secret" not in preview
    assert "AIzaSyDummyKey" not in preview
    assert "AIzaSyAnotherSecret" not in preview
    assert "page=2" in preview
    assert "[auto_upload: video.mp4 -> files/up789]" in preview

    # Bearer token redaction + extra_notes preserved even when body is truncated
    long_preview, _ = extract_state_metadata(
        "Authorization: Bearer ya29.super_secret_oauth_token_123456\n" + ("x" * 500),
        max_preview_chars=160,
        extra_notes=["[auto_upload: huge.mp4 -> files/up999]"],
    )
    assert "super_secret_oauth_token" not in long_preview
    assert "Bearer [REDACTED]" in long_preview
    assert "[auto_upload: huge.mp4 -> files/up999]" in long_preview
    assert len(long_preview) <= 160


def test_store_persists_ui_locale_settings(tmp_path: Path) -> None:
    import pytest

    store = DecisionStore(data_dir=tmp_path)
    assert store.get_ui_locale() == "auto"

    assert store.set_ui_locale("ja") == "ja"
    assert store.get_ui_locale() == "ja"

    # Re-open from disk to confirm SQLite persistence across restarts
    reopened = DecisionStore(data_dir=tmp_path)
    assert reopened.get_ui_locale() == "ja"

    assert reopened.set_ui_locale("EN") == "en"
    assert reopened.get_ui_locale() == "en"

    assert reopened.set_ui_locale("auto") == "auto"
    assert reopened.get_ui_locale() == "auto"

    with pytest.raises(ValueError, match="Unsupported ui_locale"):
        reopened.set_ui_locale("fr")


def test_store_uploaded_files_cache_auto_purge_and_eviction(tmp_path: Path) -> None:
    import sqlite3
    import time

    store = DecisionStore(data_dir=tmp_path)
    now = time.time()

    # Insert one expired row and one valid row directly / via API
    store.put_uploaded_file(
        sha256="expired_hash",
        mime_type="video/mp4",
        api_key_fp="fp1",
        file_name="files/old_exp",
        uri="https://generativelanguage.googleapis.com/v1beta/files/old_exp",
        expires_at=now - 10.0,
    )
    store.put_uploaded_file(
        sha256="valid_hash",
        mime_type="video/mp4",
        api_key_fp="fp1",
        file_name="files/live_1",
        uri="https://generativelanguage.googleapis.com/v1beta/files/live_1",
        expires_at=now + 3600.0,
    )

    # put_uploaded_file auto-purged the expired row
    with sqlite3.connect(store.db_path) as conn:
        count = conn.execute("SELECT COUNT(*) FROM uploaded_files").fetchone()[0]
    assert count == 1

    hit = store.get_uploaded_file("valid_hash", "video/mp4", "fp1")
    assert hit is not None
    assert hit["name"] == "files/live_1"

    # clear_runs() must remain independent and keep upload cache intact
    store.clear_runs()
    assert store.get_uploaded_file("valid_hash", "video/mp4", "fp1") is not None

    # min_valid_until safety margin rejects near-expiry entries and removes them
    assert (
        store.get_uploaded_file("valid_hash", "video/mp4", "fp1", min_valid_until=now + 7200.0)
        is None
    )
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM uploaded_files").fetchone()[0] == 0

    # Evict by file_name and startup auto-purge
    store.put_uploaded_file(
        sha256="h2",
        mime_type="application/pdf",
        api_key_fp="fp1",
        file_name="files/live_2",
        uri="https://generativelanguage.googleapis.com/v1beta/files/live_2",
        expires_at=now + 3600.0,
    )
    assert store.delete_uploaded_file_by_name("files/live_2") == 1
    assert store.get_uploaded_file("h2", "application/pdf", "fp1") is None

    # Inject expired row manually and verify reopening DecisionStore auto-purges it
    with sqlite3.connect(store.db_path) as conn:
        conn.execute(
            "INSERT INTO uploaded_files VALUES ('h3', 'video/mp4', 'fp1', 'files/exp3', 'https://u', ?, '2026-01-01T00:00:00+00:00')",
            (now - 5.0,),
        )
    reopened = DecisionStore(data_dir=tmp_path)
    with sqlite3.connect(reopened.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM uploaded_files").fetchone()[0] == 0
