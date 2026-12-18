"""Google Gemini Decisions API client, API key resolution, and resilient retry handling."""

from __future__ import annotations

import asyncio
import errno
import inspect
import json
import logging
import os
import random
import re
import sys
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from google import genai
from mcp.server.mcpserver.exceptions import ToolError

from .validation import sanitize_error_message

try:
    import httpx
except ImportError:  # pragma: no cover - google-genai>=3.10 may bundle httpx2 instead of httpx
    try:
        import httpx2 as httpx  # type: ignore[no-redef]
    except ImportError:  # pragma: no cover
        httpx = None  # type: ignore[assignment]

logger = logging.getLogger("gemini_decisions_mcp")
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(
        logging.Formatter("[%(asctime)s] [%(name)s] %(levelname)s: %(message)s", datefmt="%H:%M:%S")
    )
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO if os.environ.get("DECISION_DEBUG", "0") == "1" else logging.WARNING)

DEFAULT_MODEL = "gemini-decision-2"
DEFAULT_MAX_RETRIES = 2
DEFAULT_TIMEOUT_SECONDS = 15.0
DEFAULT_RETRY_BASE_DELAY = 0.5
DEFAULT_RETRY_MAX_DELAY = 4.0
DEFAULT_RETRY_CONNECTION_ERRORS = True

RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
SAFETY_BLOCK_CODES = frozenset(
    {
        "safety",
        "prohibited_content",
        "blocklist",
        "image_safety",
        "content_blocked",
        "jailbreak",
        "model_armor",
    }
)

# POSIX + Windows Winsock transient reset/abort errnos.
_TRANSIENT_ERRNOS = frozenset(
    {
        errno.ECONNRESET,
        errno.ECONNABORTED,
        errno.EPIPE,
        errno.ETIMEDOUT,
        10053,  # WSAECONNABORTED
        10054,  # WSAECONNRESET
    }
)

_HTTP_STATUS_RE = re.compile(r"(?:\bstatus(?:\s+code)?[:\s]+|\bhttp\s+)(\d{3})\b", re.IGNORECASE)
_LEADING_STATUS_RE = re.compile(r"^\s*(400|408|429|500|502|503|504)\b")


def _candidate_env_paths(env_file: Path | None = None) -> list[Path]:
    """Return candidate .env file paths in precedence order."""
    candidates: list[Path] = []
    if env_file is not None:
        candidates.append(env_file)
    custom_env = os.environ.get("GEMINI_DECISIONS_ENV_FILE")
    if custom_env:
        candidates.append(Path(custom_env).expanduser())
    candidates.append(Path.cwd() / ".env")
    candidates.append(Path.home() / ".gemini" / "config" / ".env")
    return candidates


def _is_unset_or_placeholder(value: str | None) -> bool:
    """Return True if an env value is missing, blank, or a template/dotenv placeholder."""
    if not value:
        return True
    stripped = value.strip()
    if not stripped:
        return True
    if (stripped.startswith("${") and stripped.endswith("}")) or stripped.startswith("$"):
        return True
    return stripped.lower() in {
        "your-gemini-api-key-here",
        "your_api_key",
        "dotenv",
        ".env",
        "env",
        "use-dotenv",
    }


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    return default


def load_env_file(env_file: Path | None = None) -> Path | None:
    """Load GEMINI_API_KEY and related settings from the first readable .env file.

    Existing non-placeholder process environment variables always take precedence.
    Returns the path loaded, or None if no .env file was loaded.
    """
    for path in _candidate_env_paths(env_file):
        if not path.exists() or not path.is_file():
            continue
        try:
            for raw_line in path.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                key = key.strip()
                val = val.strip().strip("'\"")
                if key and _is_unset_or_placeholder(os.environ.get(key)):
                    os.environ[key] = val
            return path
        except OSError as exc:
            logger.warning("Could not load .env file from %s: %s", path, exc)
    return None


def resolve_api_key(
    per_call_key: str | None = None,
    default_key: str | None = None,
    env_file: Path | None = None,
) -> str:
    """Resolve Gemini API key in precedence order: per-call, default, env/.env."""
    env_key = os.environ.get("GEMINI_API_KEY")
    if (
        _is_unset_or_placeholder(per_call_key)
        and _is_unset_or_placeholder(default_key)
        and _is_unset_or_placeholder(env_key)
    ):
        load_env_file(env_file=env_file)
        env_key = os.environ.get("GEMINI_API_KEY")

    for candidate in (per_call_key, default_key, env_key):
        if not _is_unset_or_placeholder(candidate):
            assert candidate is not None
            return candidate.strip()

    raise ToolError(
        "Missing Gemini API key. Set the GEMINI_API_KEY environment variable, "
        "add GEMINI_API_KEY=... to .env (or ~/.gemini/config/.env), or pass api_key directly."
    )


def resolve_default_model(model: str | None = None) -> str:
    """Resolve Decisions API model in precedence order: explicit arg, env, DEFAULT_MODEL."""
    if model and model.strip():
        return model.strip()
    env_model = os.environ.get("GEMINI_DECISION_MODEL")
    if env_model and not _is_unset_or_placeholder(env_model):
        return env_model.strip()
    return DEFAULT_MODEL


def _extract_status_code(exc: Exception) -> int | None:
    """Extract an HTTP status code from SDK exceptions or formatted messages."""
    for attr in ("status_code", "code"):
        val = getattr(exc, attr, None)
        if isinstance(val, int) and 100 <= val <= 599:
            return val
    for resp_attr in ("raw_response", "response"):
        resp = getattr(exc, resp_attr, None)
        if resp is not None:
            sc = getattr(resp, "status_code", None)
            if isinstance(sc, int) and 100 <= sc <= 599:
                return sc
    msg = str(exc)
    match = _HTTP_STATUS_RE.search(msg) or _LEADING_STATUS_RE.search(msg)
    if match:
        return int(match.group(1))
    return None


def _extract_headers(exc: Exception) -> Mapping[str, str] | None:
    """Extract HTTP response headers from an SDK exception when available."""
    for resp_attr in ("raw_response", "response"):
        resp = getattr(exc, resp_attr, None)
        headers = getattr(resp, "headers", None)
        if isinstance(headers, Mapping):
            return headers
    headers = getattr(exc, "headers", None)
    if isinstance(headers, Mapping):
        return headers
    return None


def _parse_retry_after(headers: Mapping[str, str] | None) -> float | None:
    """Parse HTTP Retry-After header (delta-seconds or HTTP-date) into delay seconds."""
    if not headers:
        return None
    raw_val: str | None = None
    for key, val in headers.items():
        if str(key).lower() == "retry-after":
            raw_val = str(val).strip()
            break
    if not raw_val:
        return None

    try:
        seconds = float(raw_val)
        return max(0.0, seconds)
    except ValueError:
        pass

    try:
        dt = parsedate_to_datetime(raw_val)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        delta = (dt - datetime.now(UTC)).total_seconds()
        return max(0.0, delta)
    except (TypeError, ValueError, OverflowError):
        return None


def _extract_error_json(exc: Exception) -> dict[str, Any] | None:
    """Extract parsed JSON error body from an SDK exception when present."""
    for attr in ("response_json", "details"):
        val = getattr(exc, attr, None)
        if isinstance(val, dict):
            return val

    candidates: list[str] = []
    body = getattr(exc, "body", None)
    if isinstance(body, str) and body.strip():
        candidates.append(body)
    for resp_attr in ("raw_response", "response"):
        resp = getattr(exc, resp_attr, None)
        if resp is not None:
            text = getattr(resp, "text", None)
            if isinstance(text, str) and text.strip():
                candidates.append(text)
    msg = str(exc)
    if "{" in msg and "}" in msg:
        candidates.append(msg[msg.find("{") : msg.rfind("}") + 1])

    for raw in candidates:
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _extract_safety_block_info(exc: Exception) -> tuple[str, str | None] | None:
    """Return (code, message) if an HTTP 400 error indicates a non-retryable safety block."""
    status = _extract_status_code(exc)
    if status is not None and status != 400:
        return None
    parsed = _extract_error_json(exc)
    if not parsed:
        return None
    err_obj = parsed.get("error") if isinstance(parsed.get("error"), dict) else parsed
    if not isinstance(err_obj, dict):
        return None
    code = err_obj.get("code") or err_obj.get("reason")
    if isinstance(code, str) and code.strip().lower() in SAFETY_BLOCK_CODES:
        msg = err_obj.get("message")
        return code.strip().lower(), str(msg) if msg else None
    return None


def _is_rate_limit_error(exc: Exception) -> bool:
    """Return True if an exception represents an HTTP 429 / RESOURCE_EXHAUSTED rate limit."""
    if _extract_status_code(exc) == 429:
        return True
    msg = str(exc).lower()
    return "429" in msg or "resource_exhausted" in msg or "rate limit" in msg


def _is_connection_or_timeout_error(exc: Exception) -> bool:
    """Return True if an exception represents a transient network, timeout, or keep-alive drop."""
    queue: list[BaseException] = [exc]
    seen: set[int] = set()
    while queue:
        cur = queue.pop(0)
        if id(cur) in seen:
            continue
        seen.add(id(cur))

        if isinstance(cur, (ConnectionError, TimeoutError)):
            return True
        if httpx is not None and isinstance(cur, (httpx.TransportError, httpx.TimeoutException)):
            return True
        if isinstance(cur, OSError) and getattr(cur, "errno", None) in _TRANSIENT_ERRNOS:
            return True
        if type(cur).__name__ in {"NoResponseError", "RemoteProtocolError", "ReadTimeout"}:
            return True

        for nxt in (getattr(cur, "__cause__", None), getattr(cur, "__context__", None)):
            if isinstance(nxt, BaseException):
                queue.append(nxt)
    return False


def _is_retryable_error(exc: Exception, *, retry_connection_errors: bool = True) -> bool:
    """Return True if an error is safe and worthwhile to retry for idempotent Decisions calls."""
    if _extract_safety_block_info(exc) is not None:
        return False
    status = _extract_status_code(exc)
    if status in RETRYABLE_STATUS_CODES:
        return True
    if _is_rate_limit_error(exc):
        return True
    return bool(retry_connection_errors and _is_connection_or_timeout_error(exc))


def _supports_timeout_kwarg(fn: Any) -> bool:
    """Return True if callable accepts a ``timeout`` keyword argument."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            return True
        if param.name == "timeout" and param.kind in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return True
    return False


def _compute_backoff_delay(attempt: int, base_delay: float, max_delay: float) -> float:
    """Return jittered exponential backoff delay in seconds."""
    if base_delay <= 0:
        return 0.0
    raw = min(max_delay, base_delay * (2**attempt))
    return raw * random.uniform(0.75, 1.0)


class DecisionsClient:
    """Async wrapper around the Google GenAI Decisions API (gemini-decision-2)."""

    def __init__(
        self,
        default_api_key: str | None = None,
        max_retries: int | None = None,
        retry_base_delay: float = DEFAULT_RETRY_BASE_DELAY,
        retry_max_delay: float = DEFAULT_RETRY_MAX_DELAY,
        timeout_seconds: float | None = None,
        retry_connection_errors: bool | None = None,
    ) -> None:
        self.default_api_key = default_api_key
        if max_retries is None:
            try:
                max_retries = max(
                    0, int(os.environ.get("GEMINI_DECISION_MAX_RETRIES", str(DEFAULT_MAX_RETRIES)))
                )
            except ValueError:
                max_retries = DEFAULT_MAX_RETRIES
        self.max_retries = max(0, max_retries)
        self.retry_base_delay = max(0.0, float(retry_base_delay))
        self.retry_max_delay = max(self.retry_base_delay, float(retry_max_delay))

        if timeout_seconds is None:
            raw_timeout = os.environ.get("GEMINI_DECISION_TIMEOUT")
            if raw_timeout is not None and raw_timeout.strip():
                try:
                    timeout_seconds = float(raw_timeout.strip())
                except ValueError:
                    timeout_seconds = DEFAULT_TIMEOUT_SECONDS
            else:
                timeout_seconds = DEFAULT_TIMEOUT_SECONDS
        self.timeout_seconds = max(0.0, float(timeout_seconds))

        if retry_connection_errors is None:
            retry_connection_errors = _parse_bool_env(
                "GEMINI_DECISION_RETRY_CONNECTION_ERRORS", DEFAULT_RETRY_CONNECTION_ERRORS
            )
        self.retry_connection_errors = bool(retry_connection_errors)
        self._clients: dict[str, genai.Client] = {}

    def get_client(self, api_key: str | None = None) -> genai.Client:
        """Return a cached GenAI v1beta client for the resolved API key (HTTP keep-alive)."""
        resolved_key = resolve_api_key(api_key, self.default_api_key)
        client = self._clients.get(resolved_key)
        if client is None:
            client = genai.Client(api_key=resolved_key, http_options={"api_version": "v1beta"})
            self._clients[resolved_key] = client
        return client

    def _raise_formatted_error(
        self, exc: Exception, *, budget_exhausted_reason: str | None = None
    ) -> None:
        sanitized = sanitize_error_message(str(exc))

        safety_block = _extract_safety_block_info(exc)
        if safety_block is not None:
            code, block_msg = safety_block
            detail = f": {sanitize_error_message(block_msg)}" if block_msg else ""
            raise ToolError(
                f"Gemini Decisions API blocked the request by safety filter (code={code}{detail}). "
                "Re-sending the same input will not succeed; revise or redact the input or question."
            ) from exc

        extra = f" ({budget_exhausted_reason})" if budget_exhausted_reason else ""
        if _is_rate_limit_error(exc):
            raise ToolError(
                f"Gemini Decisions API rate limit reached (429 / RESOURCE_EXHAUSTED){extra}. "
                "If using the AI Studio Free Tier, wait briefly, bundle questions into "
                "fewer decision_evaluate calls, or link a Paid Tier billing account. "
                f"Original error: {sanitized}"
            ) from exc

        status = _extract_status_code(exc)
        if status in {408, 500, 502, 503, 504} or _is_connection_or_timeout_error(exc):
            kind = f"HTTP {status}" if status is not None else "network/timeout"
            raise ToolError(
                f"Gemini Decisions API transient {kind} error after retries{extra}: {sanitized}"
            ) from exc

        raise ToolError(f"Gemini Decisions API error: {sanitized}") from exc

    async def create_decision(
        self,
        input_data: Any,
        questions: dict[str, Any],
        model: str | None = None,
        api_key: str | None = None,
    ) -> Any:
        """Execute a Decisions API evaluation via google-genai SDK with budgeted retries."""
        client = self.get_client(api_key)
        resolved_model = resolve_default_model(model)
        create_fn = client.decisions.create
        pass_timeout = _supports_timeout_kwarg(create_fn)
        deadline = time.monotonic() + self.timeout_seconds if self.timeout_seconds > 0 else None

        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            remaining: float | None = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0 and attempt > 0 and last_exc is not None:
                    self._raise_formatted_error(
                        last_exc,
                        budget_exhausted_reason=(
                            f"timeout budget of {self.timeout_seconds:.1f}s exhausted"
                        ),
                    )

            def _call_api(attempt_timeout: float | None = remaining) -> Any:
                kwargs: dict[str, Any] = {
                    "model": resolved_model,
                    "input": input_data,
                    "questions": questions,
                }
                if pass_timeout and attempt_timeout is not None and attempt_timeout > 0:
                    kwargs["timeout"] = attempt_timeout
                return create_fn(**kwargs)

            try:
                return await asyncio.to_thread(_call_api)
            except Exception as exc:  # noqa: BLE001 - wrap any SDK/network error into sanitized ToolError
                last_exc = exc
                if _extract_safety_block_info(exc) is not None:
                    logger.warning("Decisions API request blocked by safety filter: %s", exc)
                    self._raise_formatted_error(exc)

                retryable = _is_retryable_error(
                    exc, retry_connection_errors=self.retry_connection_errors
                )
                if retryable and attempt < self.max_retries:
                    remaining_now = deadline - time.monotonic() if deadline is not None else None
                    if remaining_now is not None and remaining_now <= 0:
                        logger.error("Decisions API timeout budget exhausted: %s", exc)
                        self._raise_formatted_error(
                            exc,
                            budget_exhausted_reason=(
                                f"timeout budget of {self.timeout_seconds:.1f}s exhausted"
                            ),
                        )

                    retry_after = _parse_retry_after(_extract_headers(exc))
                    if retry_after is not None:
                        if remaining_now is not None and retry_after >= remaining_now:
                            logger.warning(
                                "Decisions API Retry-After (%.2fs) exceeds remaining budget (%.2fs); aborting",
                                retry_after,
                                remaining_now,
                            )
                            self._raise_formatted_error(
                                exc,
                                budget_exhausted_reason=(
                                    f"Retry-After {retry_after:.1f}s exceeds remaining "
                                    f"timeout budget ({remaining_now:.1f}s)"
                                ),
                            )
                        delay = retry_after
                    else:
                        delay = _compute_backoff_delay(
                            attempt, self.retry_base_delay, self.retry_max_delay
                        )
                        if remaining_now is not None and delay >= remaining_now:
                            logger.warning(
                                "Decisions API backoff (%.2fs) exceeds remaining budget (%.2fs); aborting",
                                delay,
                                remaining_now,
                            )
                            self._raise_formatted_error(
                                exc,
                                budget_exhausted_reason=(
                                    f"timeout budget of {self.timeout_seconds:.1f}s exhausted"
                                ),
                            )

                    logger.warning(
                        "Decisions API transient failure (attempt %d/%d); retrying in %.2fs: %s",
                        attempt + 1,
                        self.max_retries + 1,
                        delay,
                        sanitize_error_message(str(exc)),
                    )
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue

                logger.error("Decisions API request failed: %s", sanitize_error_message(str(exc)))
                self._raise_formatted_error(exc)

        assert last_exc is not None
        self._raise_formatted_error(last_exc)
