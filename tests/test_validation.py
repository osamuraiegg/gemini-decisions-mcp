"""Unit tests for pre-flight question validation, hybrid normalization, and error sanitization."""

from __future__ import annotations

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from gemini_decisions_mcp.validation import (
    MAX_CRITERIA_COUNT,
    MAX_QUESTIONS,
    sanitize_error_message,
    validate_and_normalize_questions,
)


def test_hybrid_normalizes_harmless_llm_quirks() -> None:
    normalized = validate_and_normalize_questions(
        {
            "q_noul": {
                "type": "noul",
                "instruction": "Is this safe?",
                "criteria": {"yes": "Safe", "no": "Unsafe"},
            },
            "q_choice": {
                "type": "choice",
                "instructions": "Pick category",
                "criteria": {"network": None, "database": "DB failure", "auth": "   "},
            },
            "q_score": {
                "type": "score",
                "instructions": "Rate severity",
                "criteria": ["Low", "Medium", "High"],
            },
        }
    )

    assert normalized["q_noul"] == {
        "type": "noul",
        "instructions": "Is this safe?",
        "criteria": {"true_description": "Safe", "false_description": "Unsafe"},
    }
    assert normalized["q_choice"]["criteria"] == {
        "network": "network",
        "database": "DB failure",
        "auth": "auth",
    }
    assert normalized["q_score"]["criteria"] == ["Low", "Medium", "High"]


def test_rejects_empty_or_too_many_questions() -> None:
    with pytest.raises(ToolError, match="non-empty dict"):
        validate_and_normalize_questions({})

    too_many = {
        f"q_{i}": {"type": "noul", "instructions": "Ok?"} for i in range(MAX_QUESTIONS + 1)
    }
    with pytest.raises(ToolError, match="Too many questions"):
        validate_and_normalize_questions(too_many)


@pytest.mark.parametrize("bad_id", ["", "has space", "bad.dot", "x" * 65, "日本語"])
def test_rejects_invalid_question_ids(bad_id: str) -> None:
    with pytest.raises(ToolError, match="Invalid question ID"):
        validate_and_normalize_questions({bad_id: {"type": "noul", "instructions": "Ok?"}})


def test_rejects_unknown_keys_and_duplicate_instruction() -> None:
    with pytest.raises(ToolError, match="unknown key"):
        validate_and_normalize_questions(
            {"q1": {"type": "noul", "instructions": "Ok?", "extra": True}}
        )

    with pytest.raises(ToolError, match="duplicate 'instruction'"):
        validate_and_normalize_questions(
            {"q1": {"type": "noul", "instruction": "A", "instructions": "B"}}
        )


def test_rejects_bad_type_and_blank_instructions() -> None:
    with pytest.raises(ToolError, match="unsupported 'type'"):
        validate_and_normalize_questions({"q1": {"type": "boolean", "instructions": "Ok?"}})

    with pytest.raises(ToolError, match="empty 'instructions'"):
        validate_and_normalize_questions({"q1": {"type": "noul", "instructions": "   "}})

    with pytest.raises(ToolError, match="empty text block"):
        validate_and_normalize_questions(
            {"q1": {"type": "noul", "instructions": {"type": "text", "text": "  "}}}
        )


def test_noul_criteria_validation() -> None:
    with pytest.raises(ToolError, match="unknown criteria key"):
        validate_and_normalize_questions(
            {"q1": {"type": "noul", "instructions": "Ok?", "criteria": {"maybe": "desc"}}}
        )

    with pytest.raises(ToolError, match="must be a string"):
        validate_and_normalize_questions(
            {"q1": {"type": "noul", "instructions": "Ok?", "criteria": {"true": 123}}}
        )

    # All-None noul criteria is omitted cleanly
    res = validate_and_normalize_questions(
        {"q1": {"type": "noul", "instructions": "Ok?", "criteria": {"true": None}}}
    )
    assert "criteria" not in res["q1"]


def test_choice_criteria_validation() -> None:
    with pytest.raises(ToolError, match="between 2 and 255"):
        validate_and_normalize_questions(
            {"q1": {"type": "choice", "instructions": "Pick", "criteria": {"only_one": "desc"}}}
        )

    too_many = {f"opt_{i}": "desc" for i in range(MAX_CRITERIA_COUNT + 1)}
    with pytest.raises(ToolError, match="between 2 and 255"):
        validate_and_normalize_questions(
            {"q1": {"type": "choice", "instructions": "Pick", "criteria": too_many}}
        )

    with pytest.raises(ToolError, match="control characters"):
        validate_and_normalize_questions(
            {
                "q1": {
                    "type": "choice",
                    "instructions": "Pick",
                    "criteria": {" ok": "a", "b": "b"},
                }
            }
        )

    with pytest.raises(ToolError, match="description must be a string"):
        validate_and_normalize_questions(
            {
                "q1": {
                    "type": "choice",
                    "instructions": "Pick",
                    "criteria": {"a": 123, "b": "ok"},
                }
            }
        )


def test_score_criteria_validation() -> None:
    with pytest.raises(ToolError, match="between 2 and 255"):
        validate_and_normalize_questions(
            {"q1": {"type": "score", "instructions": "Rate", "criteria": ["OnlyOne"]}}
        )

    with pytest.raises(ToolError, match="non-empty string"):
        validate_and_normalize_questions(
            {"q1": {"type": "score", "instructions": "Rate", "criteria": ["Low", "   "]}}
        )


def test_sanitize_error_message_redacts_secrets_and_truncates() -> None:
    fake_key = "AIzaSyD1234567890abcdefghijklmnop"
    signed_url = "https://storage.googleapis.com/bucket/file.pdf?X-Goog-Signature=deadbeef123456&key=secret123"
    big_b64 = "A" * 300
    raw = f'Failed with {fake_key} on {signed_url} payload={{"data": "{big_b64}"}} extra={big_b64}'

    sanitized = sanitize_error_message(raw, max_len=240)
    assert fake_key not in sanitized
    assert "deadbeef123456" not in sanitized
    assert "secret123" not in sanitized
    assert big_b64 not in sanitized
    assert "[REDACTED_API_KEY]" in sanitized
    assert "[REDACTED]" in sanitized
    assert "[REDACTED_BASE64]" in sanitized
    assert "extra=[REDACTED_BASE64]" in sanitized

    truncated = sanitize_error_message("x " * 400, max_len=120)
    assert len(truncated) <= 120 + len("... (truncated)")
    assert truncated.endswith("... (truncated)")
