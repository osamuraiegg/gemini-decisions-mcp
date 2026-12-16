"""Unit tests for API key resolution, MCP server tools, and MCP App resources."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from gemini_decisions_mcp.client import (
    DEFAULT_MODEL,
    DecisionsClient,
    resolve_api_key,
    resolve_default_model,
)
from gemini_decisions_mcp.server import create_server
from gemini_decisions_mcp.ui_loader import APP_MIME_TYPE, APP_URI

APP_ONLY_TOOLS = {
    "app_list_runs",
    "app_get_run",
    "app_delete_run",
    "app_clear_runs",
    "app_rerun_decision",
    "app_run_ensemble",
    "app_list_presets",
    "app_save_preset",
    "app_delete_preset",
}


def test_resolve_api_key_precedence(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text('GEMINI_API_KEY="from-dotenv"\n', encoding="utf-8")

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_DECISIONS_ENV_FILE", str(env_file))

    assert resolve_api_key(per_call_key="from-call", default_key="from-default") == "from-call"
    assert resolve_api_key(default_key="from-default") == "from-default"
    assert resolve_api_key() == "from-dotenv"

    # Unexpanded placeholder or dotenv keyword must fall back to .env
    for placeholder in ("${GEMINI_API_KEY}", "dotenv", "env", "use-dotenv", ".env"):
        monkeypatch.setenv("GEMINI_API_KEY", placeholder)
        assert resolve_api_key() == "from-dotenv"


def test_resolve_api_key_missing_raises(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_DECISIONS_ENV_FILE", str(tmp_path / "nonexistent.env"))
    monkeypatch.chdir(tmp_path)

    with (
        patch("gemini_decisions_mcp.client.Path.home", return_value=tmp_path),
        pytest.raises(ToolError, match="Missing Gemini API key"),
    ):
        resolve_api_key()


def test_resolve_default_model_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_DECISION_MODEL", raising=False)
    assert resolve_default_model() == DEFAULT_MODEL == "gemini-decision-2"
    assert resolve_default_model("custom-model") == "custom-model"

    monkeypatch.setenv("GEMINI_DECISION_MODEL", "gemini-decision-next")
    assert resolve_default_model() == "gemini-decision-next"
    assert resolve_default_model("explicit-model") == "explicit-model"


@pytest.mark.asyncio
async def test_server_tool_registration_meta_and_resources(tmp_path: Path) -> None:
    server = create_server(default_api_key="dummy-key", data_dir=tmp_path)
    tools_list = await server.list_tools()
    tools_by_name = {tool.name: tool for tool in tools_list}
    assert set(tools_by_name.keys()) == {
        "decision_noul",
        "decision_choice",
        "decision_score",
        "decision_evaluate",
        "open_decisions_board",
        *APP_ONLY_TOOLS,
    }

    # Verify MCP App UI metadata
    assert tools_by_name["decision_noul"].meta == {"ui": {"resourceUri": APP_URI}}
    assert tools_by_name["decision_evaluate"].meta == {"ui": {"resourceUri": APP_URI}}
    board_meta = tools_by_name["open_decisions_board"].meta
    assert board_meta is not None
    assert board_meta["ui"]["resourceUri"] == APP_URI
    entrypoints = board_meta["com.google.antigravity/ui"]["entrypoints"]
    assert {e["type"] for e in entrypoints} == {"aux_pane", "global"}

    for app_tool in APP_ONLY_TOOLS:
        assert tools_by_name[app_tool].meta == {"ui": {"visibility": ["app"]}}

    # Verify UI resource
    resources = await server.list_resources()
    assert any(str(r.uri) == APP_URI and r.mime_type == APP_MIME_TYPE for r in resources)
    read_res = await server.read_resource(APP_URI)
    assert len(read_res) == 1
    assert read_res[0].mime_type == APP_MIME_TYPE
    assert "<html" in str(read_res[0].content).lower()


@pytest.mark.asyncio
async def test_server_tool_execution_and_app_tools(tmp_path: Path) -> None:
    mock_response = SimpleNamespace(
        answers={
            "noul": SimpleNamespace(probability=0.92, confidence=0.92),
            "q_choice": SimpleNamespace(
                value="database",
                probabilities={"database": 0.9, "network": 0.1},
                confidence=0.9,
            ),
            "q_score": SimpleNamespace(
                score=1.75,
                confidence=0.8,
                legend={"0": "Low", "1": "Med", "2": "High"},
                probabilities={"1": 0.25, "2": 0.75},
            ),
        },
        usage=SimpleNamespace(
            total_input_tokens=128,
            input_tokens_by_modality=[
                SimpleNamespace(modality="text", tokens=100),
                SimpleNamespace(modality="image", tokens=28),
            ],
        ),
    )

    with patch.object(
        DecisionsClient, "create_decision", new=AsyncMock(return_value=mock_response)
    ):
        server = create_server(default_api_key="dummy-key", data_dir=tmp_path)

        # Empty-arg entrypoint launch works before any runs exist
        empty_board = await server.call_tool("open_decisions_board", {})
        assert not empty_board.is_error
        assert empty_board.structured_content["view"] == "board"
        assert empty_board.structured_content["active_run"] is None
        assert len(empty_board.structured_content["presets"]) >= 4

        noul_res = await server.call_tool(
            "decision_noul",
            {
                "state": "def ok(): return True",
                "instructions": "Is this valid Python?",
                "criteria": {"true": "Valid Python", "false": "Syntax error"},
            },
        )
        assert not noul_res.is_error
        payload = noul_res.structured_content
        assert payload["probability"] == 0.92
        assert payload["is_likely"] is True
        assert payload["usage"] == {
            "input_tokens": 128,
            "output_tokens": 0,
            "input_tokens_by_modality": [
                {"modality": "text", "tokens": 100},
                {"modality": "image", "tokens": 28},
            ],
        }
        assert isinstance(payload["latency_ms"], float)
        assert payload["latency_ms"] >= 0.0
        assert payload["model"] == "gemini-decision-2"
        assert "text:100, image:28" in payload["summary_text"]
        assert payload["view"] == "inline"
        assert payload["run_id"]
        # Verify shorthand true/false keys were normalized to API-required *_description keys
        first_call_questions = DecisionsClient.create_decision.await_args_list[0].kwargs["questions"]
        assert first_call_questions["noul"]["criteria"] == {
            "true_description": "Valid Python",
            "false_description": "Syntax error",
        }

        eval_res = await server.call_tool(
            "decision_evaluate",
            {
                "state": "db timeout",
                "questions": {
                    "q_choice": {
                        "type": "choice",
                        "instructions": "Pick",
                        "criteria": {"database": "db", "network": "net"},
                    },
                    "q_score": {
                        "type": "score",
                        "instructions": "Rate",
                        "criteria": ["Low", "Med", "High"],
                    },
                },
            },
        )
        assert not eval_res.is_error
        eval_payload = eval_res.structured_content
        assert eval_payload["answers"]["q_choice"]["choice"] == "database"
        assert eval_payload["answers"]["q_score"]["score"] == 1.75
        assert eval_payload["latency_ms"] >= 0.0

        # App-only ensemble run + history listing
        ens_res = await server.call_tool(
            "app_run_ensemble",
            {
                "state": "def ok(): return True",
                "questions": {"noul": {"type": "noul", "instructions": "Valid?"}},
                "runs": 3,
            },
        )
        assert not ens_res.is_error
        ens_run = ens_res.structured_content["run"]
        assert ens_run["kind"] == "ensemble"
        assert ens_run["model"] == "gemini-decision-2"
        assert ens_run["answers"]["noul"]["yes_votes"] == 3
        assert ens_run["answers"]["noul"]["mean_probability"] == 0.92
        assert ens_run["input_tokens_by_modality"] == [
            {"modality": "text", "tokens": 300},
            {"modality": "image", "tokens": 84},
        ]

        board_after = await server.call_tool("open_decisions_board", {})
        assert board_after.structured_content["stats"]["total_runs"] == 3
        assert board_after.structured_content["active_run"]["id"] == ens_run["id"]

        # App-only preset save & delete
        saved_preset = await server.call_tool(
            "app_save_preset",
            {
                "name": "Temp Check",
                "kind": "noul",
                "questions": {"q": {"type": "noul", "instructions": "Check?"}},
            },
        )
        pid = saved_preset.structured_content["preset"]["id"]
        del_preset = await server.call_tool("app_delete_preset", {"preset_id": pid})
        assert del_preset.structured_content["deleted"] is True


def test_decisions_client_caches_client_per_api_key() -> None:
    with patch("gemini_decisions_mcp.client.genai.Client") as mock_client_cls:
        mock_client_cls.side_effect = lambda **kwargs: SimpleNamespace(**kwargs)
        decisions_client = DecisionsClient(default_api_key="key-a")

        c1 = decisions_client.get_client()
        c2 = decisions_client.get_client()
        c3 = decisions_client.get_client(api_key="key-b")

        assert c1 is c2
        assert c1 is not c3
        assert mock_client_cls.call_count == 2


@pytest.mark.asyncio
async def test_decisions_client_retries_on_429_and_surfaces_friendly_error() -> None:
    calls = 0

    def flaky_create(**kwargs):
        nonlocal calls
        calls += 1
        if calls < 2:
            raise RuntimeError("429 RESOURCE_EXHAUSTED: quota exceeded")
        return SimpleNamespace(answers={}, usage=SimpleNamespace(total_input_tokens=10))

    fake_genai_client = SimpleNamespace(decisions=SimpleNamespace(create=flaky_create))
    dc = DecisionsClient(default_api_key="dummy", max_retries=2, retry_base_delay=0.0)
    with patch.object(dc, "get_client", return_value=fake_genai_client):
        res = await dc.create_decision(input_data="hi", questions={"q": {"type": "noul", "instructions": "ok?"}})
        assert res.usage.total_input_tokens == 10
        assert calls == 2

    def always_429(**kwargs):
        raise RuntimeError("429 RESOURCE_EXHAUSTED: free tier limit")

    fake_429_client = SimpleNamespace(decisions=SimpleNamespace(create=always_429))
    dc_fail = DecisionsClient(default_api_key="dummy", max_retries=1, retry_base_delay=0.0)
    with (
        patch.object(dc_fail, "get_client", return_value=fake_429_client),
        pytest.raises(ToolError, match="rate limit reached"),
    ):
        await dc_fail.create_decision(input_data="hi", questions={"q": {"type": "noul", "instructions": "ok?"}})
