"""Pre-flight validation, hybrid normalization, and error sanitization for Decisions API."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from mcp.server.mcpserver.exceptions import ToolError

MAX_QUESTIONS = 1000
MIN_CRITERIA_COUNT = 2
MAX_CRITERIA_COUNT = 255
MAX_ERROR_MESSAGE_LEN = 600

QUESTION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ALLOWED_QUESTION_TYPES = frozenset({"noul", "choice", "score"})
ALLOWED_QUESTION_KEYS = frozenset({"type", "instructions", "criteria"})
ALLOWED_NOUL_CRITERIA_KEYS = frozenset(
    {"true", "yes", "true_description", "false", "no", "false_description"}
)

_API_KEY_RE = re.compile(r"AIza[0-9A-Za-z_-]{20,}")
_BEARER_TOKEN_RE = re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]{16,}")
_URL_USERINFO_RE = re.compile(r"(https?://)([^/\s@\"'<>]+)@")
_SENSITIVE_QUERY_KEYS = frozenset(
    {
        "key",
        "api_key",
        "apikey",
        "token",
        "access_token",
        "auth",
        "sig",
        "signature",
        "secret",
        "password",
        "passwd",
        "jwt",
        "session",
        "sas",
        "se",
        "sp",
        "sv",
        "sr",
        "x-goog-signature",
        "x-goog-credential",
        "x-goog-algorithm",
        "x-amz-signature",
        "x-amz-credential",
        "x-amz-security-token",
    }
)
_SENSITIVE_QUERY_RE = re.compile(
    r"(?i)([?&#](?:key|api_key|apikey|token|access_token|auth|sig|signature|secret|password|passwd|"
    r"jwt|session|sas|se|sp|sv|sr|x-goog-signature|x-goog-credential|x-goog-algorithm|"
    r"x-amz-signature|x-amz-credential|x-amz-security-token)=)[^&#\s\"'<>]+"
)
_JSON_DATA_BLOB_RE = re.compile(r'("data"\s*:\s*")[^"]{120,}(")')
_LONG_BASE64_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])[A-Za-z0-9+/]{198,}={0,2}(?![A-Za-z0-9_./:-])"
)


def sanitize_url_for_display(url: str, *, redact_all_query: bool = True) -> str:
    """Redact credentials and query parameters from a URL for safe display/persistence."""
    if not url:
        return ""
    raw = url.strip()
    try:
        parts = urlsplit(raw)
    except ValueError:
        return sanitize_error_message(raw, max_len=200)
    if not parts.scheme or not parts.netloc:
        return sanitize_error_message(raw, max_len=200)

    # Strip embedded user:pass@ credentials from netloc.
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        port = None
    safe_netloc = f"{host}:{port}" if port is not None else host
    if parts.username is not None or parts.password is not None:
        safe_netloc = f"[REDACTED]@{safe_netloc}"

    safe_query = ""
    if parts.query:
        if redact_all_query:
            safe_query = "[REDACTED]"
        else:
            redacted_pairs: list[tuple[str, str]] = []
            for k, v in parse_qsl(parts.query, keep_blank_values=True):
                if k.lower() in _SENSITIVE_QUERY_KEYS or _API_KEY_RE.search(v):
                    redacted_pairs.append((k, "[REDACTED]"))
                else:
                    redacted_pairs.append((k, v))
            safe_query = urlencode(redacted_pairs)

    return urlunsplit((parts.scheme, safe_netloc, parts.path, safe_query, ""))


def sanitize_text_secrets(text: str) -> str:
    """Redact API keys, bearer tokens, URL credentials, and sensitive URL params from free text."""
    if not text:
        return ""
    cleaned = _API_KEY_RE.sub("[REDACTED_API_KEY]", text)
    cleaned = _BEARER_TOKEN_RE.sub(r"\1[REDACTED]", cleaned)
    cleaned = _URL_USERINFO_RE.sub(r"\1[REDACTED]@", cleaned)
    cleaned = _SENSITIVE_QUERY_RE.sub(r"\1[REDACTED]", cleaned)
    return cleaned


def sanitize_error_message(message: str, max_len: int = MAX_ERROR_MESSAGE_LEN) -> str:
    """Redact API keys, signed URL secrets, and large base64 payloads, then truncate."""
    if not message:
        return ""
    cleaned = sanitize_text_secrets(message)
    cleaned = _JSON_DATA_BLOB_RE.sub(r"\1[REDACTED_BASE64]\2", cleaned)
    cleaned = _LONG_BASE64_RE.sub("[REDACTED_BASE64]", cleaned)
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip() + "... (truncated)"
    return cleaned


def _contains_control_char(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _validate_instructions(q_id: str, instructions: Any) -> Any:
    """Validate that question instructions are present and non-empty."""
    if isinstance(instructions, str):
        if not instructions.strip():
            raise ToolError(
                f"Question '{q_id}' has empty 'instructions'. "
                "Provide a non-empty question or instruction string."
            )
        return instructions

    if isinstance(instructions, dict):
        if not instructions:
            raise ToolError(f"Question '{q_id}' has an empty 'instructions' object.")
        if instructions.get("type") == "text":
            text_val = instructions.get("text")
            if not isinstance(text_val, str) or not text_val.strip():
                raise ToolError(
                    f"Question '{q_id}' has an empty text block in 'instructions'."
                )
        return instructions

    if isinstance(instructions, list):
        if not instructions:
            raise ToolError(f"Question '{q_id}' has an empty 'instructions' list.")
        has_non_empty = False
        for idx, part in enumerate(instructions):
            if isinstance(part, str):
                if part.strip():
                    has_non_empty = True
            elif isinstance(part, dict):
                if part.get("type") == "text":
                    text_val = part.get("text")
                    if not isinstance(text_val, str) or not text_val.strip():
                        raise ToolError(
                            f"Question '{q_id}' instructions[{idx}] has empty text."
                        )
                    has_non_empty = True
                elif part:
                    has_non_empty = True
            else:
                raise ToolError(
                    f"Question '{q_id}' instructions[{idx}] must be a string or content object."
                )
        if not has_non_empty:
            raise ToolError(
                f"Question '{q_id}' has only whitespace in 'instructions'."
            )
        return instructions

    raise ToolError(
        f"Question '{q_id}' has invalid 'instructions' type ({type(instructions).__name__}). "
        "Expected a non-empty string, content dict, or list of content items."
    )


def _validate_and_normalize_noul_criteria(
    q_id: str, raw_criteria: Any
) -> dict[str, str] | None:
    if raw_criteria is None:
        return None
    if not isinstance(raw_criteria, dict):
        raise ToolError(
            f"Question '{q_id}' (type 'noul') 'criteria' must be a JSON object with optional "
            "'true_description' and 'false_description' string fields."
        )
    unknown_keys = sorted(k for k in raw_criteria if k not in ALLOWED_NOUL_CRITERIA_KEYS)
    if unknown_keys:
        raise ToolError(
            f"Question '{q_id}' (type 'noul') has unknown criteria key(s): {unknown_keys}. "
            "Allowed keys: 'true_description', 'false_description' (or shorthand 'true'/'false', 'yes'/'no')."
        )

    mapped: dict[str, str] = {}
    for key, val in raw_criteria.items():
        if val is None:
            continue
        if not isinstance(val, str):
            raise ToolError(
                f"Question '{q_id}' (type 'noul') criteria['{key}'] must be a string "
                f"(got {type(val).__name__})."
            )
        if not val.strip():
            raise ToolError(
                f"Question '{q_id}' (type 'noul') criteria['{key}'] cannot be blank."
            )
        if key in ("true", "yes", "true_description"):
            if "true_description" not in mapped or key == "true_description":
                mapped["true_description"] = val
        elif key in ("false", "no", "false_description") and (
            "false_description" not in mapped or key == "false_description"
        ):
            mapped["false_description"] = val
    return mapped or None


def _validate_and_normalize_choice_criteria(q_id: str, raw_criteria: Any) -> dict[str, str]:
    if raw_criteria is None:
        raise ToolError(
            f"Question '{q_id}' (type 'choice') is missing required 'criteria' dict "
            f"(mapping {MIN_CRITERIA_COUNT} to {MAX_CRITERIA_COUNT} option IDs to descriptions)."
        )
    if not isinstance(raw_criteria, dict):
        raise ToolError(
            f"Question '{q_id}' (type 'choice') 'criteria' must be a dict mapping option IDs "
            f"to descriptions (got {type(raw_criteria).__name__})."
        )
    count = len(raw_criteria)
    if count < MIN_CRITERIA_COUNT or count > MAX_CRITERIA_COUNT:
        raise ToolError(
            f"Question '{q_id}' (type 'choice') 'criteria' must contain between "
            f"{MIN_CRITERIA_COUNT} and {MAX_CRITERIA_COUNT} options (got {count})."
        )

    normalized: dict[str, str] = {}
    for opt_id, desc in raw_criteria.items():
        if not isinstance(opt_id, str) or not opt_id or opt_id != opt_id.strip() or _contains_control_char(opt_id):
            raise ToolError(
                f"Question '{q_id}' choice option ID {opt_id!r} must be a non-empty string "
                "with no leading/trailing whitespace or control characters."
            )
        if desc is None:
            normalized[opt_id] = opt_id
            continue
        if not isinstance(desc, str):
            raise ToolError(
                f"Question '{q_id}' choice option '{opt_id}' description must be a string "
                f"(got {type(desc).__name__})."
            )
        normalized[opt_id] = desc if desc.strip() else opt_id
    return normalized


def _validate_score_criteria(q_id: str, raw_criteria: Any) -> list[str]:
    if raw_criteria is None:
        raise ToolError(
            f"Question '{q_id}' (type 'score') is missing required 'criteria' list "
            f"({MIN_CRITERIA_COUNT} to {MAX_CRITERIA_COUNT} ordered level descriptions)."
        )
    if not isinstance(raw_criteria, list):
        raise ToolError(
            f"Question '{q_id}' (type 'score') 'criteria' must be a list of ordered level "
            f"description strings (got {type(raw_criteria).__name__})."
        )
    count = len(raw_criteria)
    if count < MIN_CRITERIA_COUNT or count > MAX_CRITERIA_COUNT:
        raise ToolError(
            f"Question '{q_id}' (type 'score') 'criteria' must contain between "
            f"{MIN_CRITERIA_COUNT} and {MAX_CRITERIA_COUNT} levels (got {count})."
        )
    validated: list[str] = []
    for idx, level in enumerate(raw_criteria):
        if not isinstance(level, str) or not level.strip():
            raise ToolError(
                f"Question '{q_id}' (type 'score') criteria[{idx}] must be a non-empty string."
            )
        validated.append(level)
    return validated


def validate_and_normalize_questions(
    questions: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Validate and normalize Decisions API question definitions before sending.

    Hybrid strategy:
    - Strictly rejects schema violations (bad IDs, missing/unknown keys, count out of range,
      wrong types) with actionable hints so callers can self-correct without an API round-trip.
    - Transparently normalizes harmless LLM quirks:
      * ``instruction`` (singular) -> ``instructions`` when ``instructions`` is absent.
      * ``noul`` shorthand criteria keys (``true``/``yes``, ``false``/``no``) ->
        ``true_description`` / ``false_description``.
      * ``choice`` criteria values of ``None`` (or blank) -> option key name.
    """
    if not isinstance(questions, dict) or not questions:
        raise ToolError(
            "Invalid 'questions': expected a non-empty dict keyed by question ID "
            "(1 to 1,000 questions)."
        )
    if len(questions) > MAX_QUESTIONS:
        raise ToolError(
            f"Too many questions ({len(questions)}). "
            f"Gemini Decisions API supports at most {MAX_QUESTIONS} questions per request."
        )

    normalized: dict[str, dict[str, Any]] = {}
    for q_id, raw_cfg in questions.items():
        if not isinstance(q_id, str) or not QUESTION_ID_RE.match(q_id):
            raise ToolError(
                f"Invalid question ID {q_id!r}: must be 1-64 characters matching [A-Za-z0-9_-]."
            )
        if not isinstance(raw_cfg, dict):
            raise ToolError(f"Question '{q_id}' must be a dict (got {type(raw_cfg).__name__}).")

        cfg = dict(raw_cfg)

        # Hybrid normalization: accept singular 'instruction' if 'instructions' is absent
        if "instruction" in cfg and ("instructions" not in cfg or cfg["instructions"] is None):
            cfg["instructions"] = cfg.pop("instruction")

        unknown_keys = sorted(k for k in cfg if k not in ALLOWED_QUESTION_KEYS)
        if unknown_keys:
            hint = ""
            if "instruction" in unknown_keys:
                hint = " (remove duplicate 'instruction'; use plural 'instructions' only)"
            raise ToolError(
                f"Question '{q_id}' contains unknown key(s): {unknown_keys}{hint}. "
                f"Allowed keys: {sorted(ALLOWED_QUESTION_KEYS)}."
            )

        q_type = cfg.get("type")
        if not isinstance(q_type, str) or q_type.strip() not in ALLOWED_QUESTION_TYPES:
            raise ToolError(
                f"Question '{q_id}' has missing or unsupported 'type' {q_type!r}. "
                "Expected one of: 'noul', 'choice', 'score'."
            )
        q_type = q_type.strip()
        cfg["type"] = q_type

        if "instructions" not in cfg or cfg["instructions"] is None:
            raise ToolError(
                f"Question '{q_id}' is missing required 'instructions'."
            )
        cfg["instructions"] = _validate_instructions(q_id, cfg["instructions"])

        if q_type == "noul":
            noul_criteria = _validate_and_normalize_noul_criteria(q_id, cfg.get("criteria"))
            if noul_criteria is not None:
                cfg["criteria"] = noul_criteria
            else:
                cfg.pop("criteria", None)
        elif q_type == "choice":
            cfg["criteria"] = _validate_and_normalize_choice_criteria(q_id, cfg.get("criteria"))
        elif q_type == "score":
            cfg["criteria"] = _validate_score_criteria(q_id, cfg.get("criteria"))

        normalized[q_id] = cfg

    return normalized
