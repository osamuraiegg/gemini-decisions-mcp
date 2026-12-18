"""Unit tests for Phase 2 features: Files API refs, auto-upload cache/cleanup, remote URIs, and dry_run."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from google.genai._gaos.types.interactions import documentcontent, imagecontent, videocontent
from mcp.server.mcpserver.exceptions import ToolError

from gemini_decisions_mcp.client import DecisionsClient
from gemini_decisions_mcp.mime import plan_input
from gemini_decisions_mcp.server import create_server


def _fake_noul_response(prob: float = 0.88, tokens: int = 120) -> Any:
    return SimpleNamespace(
        answers={
            "q1": SimpleNamespace(
                noul_answer=SimpleNamespace(probability=prob, confidence=prob)
            )
        },
        usage=SimpleNamespace(input_tokens=tokens, output_tokens=0),
        prompt_feedback=None,
    )


class _FakeFilesAPI:
    def __init__(self) -> None:
        self.get_calls: list[str] = []
        self.upload_calls: list[dict[str, Any]] = []
        self.delete_calls: list[str] = []
        self.files_by_name: dict[str, list[Any]] = {}
        self.upload_responses: list[Any] = []
        self._upload_seq = 0

    def get(self, *, name: str, config: Any = None) -> Any:
        self.get_calls.append(name)
        seq = self.files_by_name.get(name)
        if not seq:
            raise RuntimeError(f"404 NOT_FOUND: {name} does not exist")
        return seq.pop(0) if len(seq) > 1 else seq[0]

    def upload(self, *, file: Any, config: Any = None) -> Any:
        self.upload_calls.append({"file": str(file), "config": config})
        if self.upload_responses:
            return self.upload_responses.pop(0)
        self._upload_seq += 1
        mime = (config or {}).get("mime_type", "application/pdf")
        name = f"files/up_{self._upload_seq}"
        return SimpleNamespace(
            name=name,
            uri=f"https://generativelanguage.googleapis.com/v1beta/{name}",
            mime_type=mime,
            state="ACTIVE",
            expiration_time=datetime.now(UTC) + timedelta(hours=48),
        )

    def delete(self, *, name: str, config: Any = None) -> Any:
        self.delete_calls.append(name)
        return SimpleNamespace()


@pytest.mark.asyncio
async def test_decision_evaluate_dry_run_is_strictly_offline_and_skips_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_DECISIONS_ENV_FILE", str(tmp_path / "nonexistent.env"))
    monkeypatch.setenv("GEMINI_DECISION_MAX_INLINE_BYTES", "500")
    monkeypatch.setenv("GEMINI_DECISION_AUTO_UPLOAD", "true")

    big_pdf = tmp_path / "manual.pdf"
    big_pdf.write_bytes(b"%PDF-1.4\n" + b"x" * 600)

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("dry_run must never instantiate genai.Client or call network APIs")

    monkeypatch.setattr("gemini_decisions_mcp.client.genai.Client", _boom)

    server = create_server(data_dir=tmp_path / "data")
    dry_res = await server.call_tool(
        "decision_evaluate",
        {
            "state": [
                str(big_pdf),
                "files/existing_123",
                {
                    "type": "image",
                    "uri": "https://storage.googleapis.com/bucket/frame.png?X-Goog-Signature=secret_sig",
                    "resolution": "low",
                },
                "Check consistency",
            ],
            "questions": {
                "q_ok": {
                    "type": "noul",
                    "instruction": "Does the document match?",
                    "criteria": {"yes": "Matches", "no": "Mismatch"},
                }
            },
            "dry_run": True,
        },
    )
    payload = dry_res.structured_content

    assert payload["kind"] == "dry_run"
    assert payload["dry_run"] is True
    assert payload["valid"] is True
    assert payload["question_count"] == 1
    assert payload["questions"]["q_ok"]["instructions"] == "Does the document match?"
    assert payload["questions"]["q_ok"]["criteria"] == {
        "true_description": "Matches",
        "false_description": "Mismatch",
    }

    plan = payload["input_plan"]
    assert plan["item_count"] == 4
    assert len(plan["would_auto_upload"]) == 1
    assert plan["would_auto_upload"][0]["mime_type"] == "application/pdf"
    assert plan["files_api_refs"] == ["files/existing_123"]
    assert plan["remote_uris"] == ["https://storage.googleapis.com/bucket/frame.png?[REDACTED]"]
    assert "secret_sig" not in payload["state_preview"]
    assert "secret_sig" not in payload["summary_text"]

    # Confirm dry_run did NOT write to SQLite history
    runs_res = await server.call_tool("app_list_runs", {})
    assert runs_res.structured_content["total"] == 0


@pytest.mark.asyncio
async def test_files_api_ref_resolution_polling_and_failure_handling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_files = _FakeFilesAPI()
    fake_files.files_by_name["files/vid123"] = [
        SimpleNamespace(
            name="files/vid123",
            uri="https://generativelanguage.googleapis.com/v1beta/files/vid123",
            mime_type="video/mp4",
            state="PROCESSING",
        ),
        SimpleNamespace(
            name="files/vid123",
            uri="https://generativelanguage.googleapis.com/v1beta/files/vid123",
            mime_type="video/mp4",
            state="ACTIVE",
        ),
    ]
    fake_files.files_by_name["files/bad999"] = [
        SimpleNamespace(
            name="files/bad999",
            uri="https://generativelanguage.googleapis.com/v1beta/files/bad999",
            mime_type="video/mp4",
            state="FAILED",
            error="corrupted container",
        )
    ]

    fake_sdk_client = SimpleNamespace(files=fake_files, decisions=SimpleNamespace())
    monkeypatch.setattr("gemini_decisions_mcp.client.genai.Client", lambda **kw: fake_sdk_client)

    client = DecisionsClient(
        default_api_key="test-key",
        upload_timeout_seconds=5.0,
        upload_poll_interval=0.0,
    )

    plan = plan_input({"type": "video", "uri": "files/vid123", "resolution": "low"})
    prepared = await client.prepare_input(plan)
    assert isinstance(prepared.input_data, videocontent.VideoContent)
    assert prepared.input_data.uri == "https://generativelanguage.googleapis.com/v1beta/files/vid123"
    assert prepared.input_data.mime_type == "video/mp4"
    assert prepared.input_data.resolution == "low"
    assert fake_files.get_calls == ["files/vid123", "files/vid123"]

    # Standalone files/<id> pointing to FAILED file raises ToolError
    with pytest.raises(ToolError, match="failed processing.*corrupted container"):
        await client.prepare_input(plan_input("files/bad999"))

    # Type mismatch between declared type='image' and resolved video/mp4 raises ToolError
    fake_files.files_by_name["files/vid_ok"] = [
        SimpleNamespace(
            name="files/vid_ok",
            uri="https://generativelanguage.googleapis.com/v1beta/files/vid_ok",
            mime_type="video/mp4",
            state="ACTIVE",
        )
    ]
    with pytest.raises(ToolError, match="does not match content type 'image'"):
        await client.prepare_input(plan_input({"type": "image", "uri": "files/vid_ok"}))


@pytest.mark.asyncio
async def test_auto_upload_sha256_cache_isolation_and_stale_cache_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_DECISION_MAX_INLINE_BYTES", "500")
    monkeypatch.setenv("GEMINI_DECISION_AUTO_UPLOAD", "true")
    monkeypatch.setenv("GEMINI_DECISION_DELETE_UPLOADED_FILES", "false")

    big_xlsx = tmp_path / "financials.xlsx"
    big_xlsx.write_bytes(b"PK\x03\x04" + b"0" * 600)

    fake_files = _FakeFilesAPI()
    decision_calls: list[Any] = []
    fail_once_stale = {"enabled": False}

    def _fake_create(**kwargs: Any) -> Any:
        decision_calls.append(kwargs)
        if fail_once_stale["enabled"]:
            fail_once_stale["enabled"] = False
            raise RuntimeError("404 NOT_FOUND: files/up_1 expired or does not exist")
        return _fake_noul_response(prob=0.91)

    fake_sdk_client = SimpleNamespace(
        files=fake_files,
        decisions=SimpleNamespace(create=_fake_create),
    )
    monkeypatch.setattr("gemini_decisions_mcp.client.genai.Client", lambda **kw: fake_sdk_client)

    server = create_server(default_api_key="key-alpha", data_dir=tmp_path / "data")

    # 1st call uploads via Files API
    res1 = (
        await server.call_tool(
            "decision_noul",
            {"state": str(big_xlsx), "instructions": "Valid?", "question_id": "q1"},
        )
    ).structured_content
    assert len(fake_files.upload_calls) == 1
    assert fake_files.upload_calls[0]["config"]["mime_type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert isinstance(decision_calls[0]["input"], documentcontent.DocumentContent)
    assert decision_calls[0]["input"].uri.endswith("/files/up_1")
    assert res1["transport"]["auto_uploaded"][0]["cached"] is False
    assert "[auto_upload: financials.xlsx -> files/up_1]" in res1["state_preview"]

    # 2nd call with same file & API key reuses SHA-256 cache (no extra upload!)
    res2 = (
        await server.call_tool(
            "decision_noul",
            {"state": str(big_xlsx), "instructions": "Still valid?", "question_id": "q1"},
        )
    ).structured_content
    assert len(fake_files.upload_calls) == 1
    assert res2["transport"]["auto_uploaded"][0]["cached"] is True

    # 3rd call with different API key isolates cache and uploads fresh copy
    res3 = (
        await server.call_tool(
            "decision_noul",
            {
                "state": str(big_xlsx),
                "instructions": "Valid under key B?",
                "question_id": "q1",
                "api_key": "key-beta",
            },
        )
    ).structured_content
    assert len(fake_files.upload_calls) == 2
    assert res3["transport"]["auto_uploaded"][0]["cached"] is False

    # 4th call simulates stale cached file (404 from decisions.create) -> evicts cache & re-uploads once
    fail_once_stale["enabled"] = True
    res4 = (
        await server.call_tool(
            "decision_noul",
            {"state": str(big_xlsx), "instructions": "Recover stale cache?", "question_id": "q1"},
        )
    ).structured_content
    assert len(fake_files.upload_calls) == 3
    assert res4["transport"]["auto_uploaded"][0]["file_name"] == "files/up_3"
    assert res4["transport"]["auto_uploaded"][0]["cached"] is False
    assert fake_files.delete_calls == []


@pytest.mark.asyncio
async def test_auto_upload_opt_in_delete_and_ensemble_single_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_DECISION_MAX_INLINE_BYTES", "500")
    monkeypatch.setenv("GEMINI_DECISION_AUTO_UPLOAD", "true")
    monkeypatch.setenv("GEMINI_DECISION_DELETE_UPLOADED_FILES", "true")

    big_pdf = tmp_path / "spec.pdf"
    big_pdf.write_bytes(b"%PDF-1.4\n" + b"z" * 600)

    fake_files = _FakeFilesAPI()
    decision_count = {"n": 0}

    def _fake_create(**kwargs: Any) -> Any:
        decision_count["n"] += 1
        return _fake_noul_response(prob=0.85)

    fake_sdk_client = SimpleNamespace(
        files=fake_files,
        decisions=SimpleNamespace(create=_fake_create),
    )
    monkeypatch.setattr("gemini_decisions_mcp.client.genai.Client", lambda **kw: fake_sdk_client)

    server = create_server(default_api_key="test-key", data_dir=tmp_path / "data")

    # Single call uploads and immediately deletes in finally
    await server.call_tool(
        "decision_noul",
        {"state": str(big_pdf), "instructions": "Ok?", "question_id": "q1"},
    )
    assert len(fake_files.upload_calls) == 1
    assert fake_files.delete_calls == ["files/up_1"]

    # Ensemble of 3 runs uploads ONCE, runs 3 evaluations, and deletes ONCE in finally
    ens = (
        await server.call_tool(
            "app_run_ensemble",
            {
                "state": str(big_pdf),
                "questions": {"q1": {"type": "noul", "instructions": "Ok?"}},
                "runs": 3,
            },
        )
    ).structured_content
    assert ens["runs_count"] == 3
    assert decision_count["n"] == 4
    assert len(fake_files.upload_calls) == 2
    assert fake_files.delete_calls == ["files/up_1", "files/up_2"]


@pytest.mark.asyncio
async def test_auto_upload_opt_in_delete_still_runs_when_decision_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_DECISION_MAX_INLINE_BYTES", "500")
    monkeypatch.setenv("GEMINI_DECISION_AUTO_UPLOAD", "true")
    monkeypatch.setenv("GEMINI_DECISION_DELETE_UPLOADED_FILES", "true")

    big_pdf = tmp_path / "blocked.pdf"
    big_pdf.write_bytes(b"%PDF-1.4\n" + b"q" * 600)

    fake_files = _FakeFilesAPI()

    def _always_fail(**kwargs: Any) -> Any:
        raise RuntimeError('400 {"error": {"code": "safety", "message": "blocked"}}')

    fake_sdk_client = SimpleNamespace(
        files=fake_files,
        decisions=SimpleNamespace(create=_always_fail),
    )
    monkeypatch.setattr("gemini_decisions_mcp.client.genai.Client", lambda **kw: fake_sdk_client)

    server = create_server(default_api_key="test-key", data_dir=tmp_path / "data")
    with pytest.raises(ToolError, match="safety filter"):
        await server.call_tool(
            "decision_noul",
            {"state": str(big_pdf), "instructions": "Safe?", "question_id": "q1"},
        )
    assert len(fake_files.upload_calls) == 1
    assert fake_files.delete_calls == ["files/up_1"]


@pytest.mark.asyncio
async def test_remote_https_media_dict_end_to_end_and_history_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured_inputs: list[Any] = []

    def _fake_create(**kwargs: Any) -> Any:
        captured_inputs.append(kwargs["input"])
        return _fake_noul_response(prob=0.95)

    fake_sdk_client = SimpleNamespace(
        files=_FakeFilesAPI(),
        decisions=SimpleNamespace(create=_fake_create),
    )
    monkeypatch.setattr("gemini_decisions_mcp.client.genai.Client", lambda **kw: fake_sdk_client)

    server = create_server(default_api_key="test-key", data_dir=tmp_path / "data")
    res = (
        await server.call_tool(
            "decision_noul",
            {
                "state": {
                    "type": "image",
                    "uri": "https://cdn.example.com/photo.png?X-Amz-Signature=top_secret_sig",
                    "resolution": "high",
                },
                "instructions": "Is there an error dialog?",
                "question_id": "q1",
            },
        )
    ).structured_content

    assert isinstance(captured_inputs[0], imagecontent.ImageContent)
    assert captured_inputs[0].mime_type == "image/png"
    assert captured_inputs[0].resolution == "high"
    assert "top_secret_sig" not in res["state_preview"]
    assert res["transport"]["remote_uris"] == ["https://cdn.example.com/photo.png?[REDACTED]"]

    # Verify stored SQLite row has redacted preview
    fetched = (await server.call_tool("app_get_run", {"run_id": res["run_id"]})).structured_content
    assert "top_secret_sig" not in fetched["run"]["state_preview"]
    assert (
        "[remote image (auto): https://cdn.example.com/photo.png?[REDACTED]]"
        in fetched["run"]["state_preview"]
    )


@pytest.mark.asyncio
async def test_files_api_processing_timeout_expired_cache_and_upload_env_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_DECISION_UPLOAD_TIMEOUT", "45.5")
    monkeypatch.setenv("GEMINI_DECISION_DELETE_UPLOADED_FILES", "true")
    env_client = DecisionsClient(default_api_key="test-key")
    assert env_client.upload_timeout_seconds == 45.5
    assert env_client.delete_uploaded_files is True

    # Processing timeout test
    fake_files = _FakeFilesAPI()
    fake_files.files_by_name["files/stuck"] = [
        SimpleNamespace(
            name="files/stuck",
            uri="https://generativelanguage.googleapis.com/v1beta/files/stuck",
            mime_type="video/mp4",
            state="PROCESSING",
        )
    ]
    fake_sdk_client = SimpleNamespace(files=fake_files, decisions=SimpleNamespace())
    monkeypatch.setattr("gemini_decisions_mcp.client.genai.Client", lambda **kw: fake_sdk_client)

    timeout_client = DecisionsClient(
        default_api_key="test-key",
        upload_timeout_seconds=0.05,
        upload_poll_interval=0.01,
    )
    with pytest.raises(ToolError, match="Timed out waiting"):
        await timeout_client.resolve_file_ref("files/stuck")

    # Near-expiry cached upload (<5 min safety buffer) must NOT be reused
    pdf = tmp_path / "expiring.pdf"
    pdf.write_bytes(b"%PDF-1.4\n" + b"e" * 100)
    fake_files.upload_responses = [
        SimpleNamespace(
            name="files/soon_expired",
            uri="https://generativelanguage.googleapis.com/v1beta/files/soon_expired",
            mime_type="application/pdf",
            state="ACTIVE",
            expiration_time=datetime.now(UTC) + timedelta(seconds=60),
        ),
        SimpleNamespace(
            name="files/fresh",
            uri="https://generativelanguage.googleapis.com/v1beta/files/fresh",
            mime_type="application/pdf",
            state="ACTIVE",
            expiration_time=datetime.now(UTC) + timedelta(hours=48),
        ),
    ]
    cache_client = DecisionsClient(default_api_key="test-key", delete_uploaded_files=False)
    name1, _, _, cached1 = await cache_client.upload_file_with_cache(pdf, "application/pdf")
    assert name1 == "files/soon_expired" and cached1 is False
    name2, _, _, cached2 = await cache_client.upload_file_with_cache(pdf, "application/pdf")
    assert name2 == "files/fresh" and cached2 is False
    assert len(fake_files.upload_calls) == 2


@pytest.mark.asyncio
async def test_auto_upload_persists_sha256_cache_in_sqlite_across_server_restarts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GEMINI_DECISION_MAX_INLINE_BYTES", "500")
    monkeypatch.setenv("GEMINI_DECISION_AUTO_UPLOAD", "true")
    monkeypatch.setenv("GEMINI_DECISION_DELETE_UPLOADED_FILES", "false")

    big_video = tmp_path / "demo.mp4"
    big_video.write_bytes(b"ftypmp42" + b"v" * 700)
    data_dir = tmp_path / "shared-data"

    fake_files = _FakeFilesAPI()
    fail_once_stale = {"enabled": False}

    def _fake_create(**kwargs: Any) -> Any:
        if fail_once_stale["enabled"]:
            fail_once_stale["enabled"] = False
            raise RuntimeError("404 NOT_FOUND: files/up_1 expired")
        return _fake_noul_response(prob=0.93)

    fake_sdk_client = SimpleNamespace(
        files=fake_files,
        decisions=SimpleNamespace(create=_fake_create),
    )
    monkeypatch.setattr("gemini_decisions_mcp.client.genai.Client", lambda **kw: fake_sdk_client)

    # Server #1 uploads once and persists cache entry to SQLite
    server1 = create_server(default_api_key="key-shared", data_dir=data_dir)
    r1 = (
        await server1.call_tool(
            "decision_noul",
            {"state": str(big_video), "instructions": "Has alert?", "question_id": "q1"},
        )
    ).structured_content
    assert len(fake_files.upload_calls) == 1
    assert r1["transport"]["auto_uploaded"][0]["file_name"] == "files/up_1"
    assert r1["transport"]["auto_uploaded"][0]["cached"] is False

    # Server #2 (fresh process/memory, same data_dir) reuses SQLite cache without uploading
    server2 = create_server(default_api_key="key-shared", data_dir=data_dir)
    r2 = (
        await server2.call_tool(
            "decision_noul",
            {"state": str(big_video), "instructions": "Still has alert?", "question_id": "q1"},
        )
    ).structured_content
    assert len(fake_files.upload_calls) == 1
    assert r2["transport"]["auto_uploaded"][0]["file_name"] == "files/up_1"
    assert r2["transport"]["auto_uploaded"][0]["cached"] is True

    # Clearing run history does not clear the persisted upload cache
    await server2.call_tool("app_clear_runs", {})
    server3 = create_server(default_api_key="key-shared", data_dir=data_dir)
    r3 = (
        await server3.call_tool(
            "decision_noul",
            {"state": str(big_video), "instructions": "After clear runs?", "question_id": "q1"},
        )
    ).structured_content
    assert len(fake_files.upload_calls) == 1
    assert r3["transport"]["auto_uploaded"][0]["cached"] is True

    # Server #4 hits a stale 404 -> evicts SQLite row, re-uploads once (files/up_2), updates SQLite
    fail_once_stale["enabled"] = True
    server4 = create_server(default_api_key="key-shared", data_dir=data_dir)
    r4 = (
        await server4.call_tool(
            "decision_noul",
            {"state": str(big_video), "instructions": "Recover stale SQLite?", "question_id": "q1"},
        )
    ).structured_content
    assert len(fake_files.upload_calls) == 2
    assert r4["transport"]["auto_uploaded"][0]["file_name"] == "files/up_2"
    assert r4["transport"]["auto_uploaded"][0]["cached"] is False

    # Server #5 picks up the newly persisted files/up_2 without uploading
    server5 = create_server(default_api_key="key-shared", data_dir=data_dir)
    r5 = (
        await server5.call_tool(
            "decision_noul",
            {"state": str(big_video), "instructions": "Reuse refreshed cache?", "question_id": "q1"},
        )
    ).structured_content
    assert len(fake_files.upload_calls) == 2
    assert r5["transport"]["auto_uploaded"][0]["file_name"] == "files/up_2"
    assert r5["transport"]["auto_uploaded"][0]["cached"] is True


