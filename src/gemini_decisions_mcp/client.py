"""Google Gemini Decisions API client, API key resolution, and resilient retry handling."""

from __future__ import annotations

import asyncio
import errno
import hashlib
import inspect
import json
import logging
import os
import random
import re
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from google import genai
from mcp.server.mcpserver.exceptions import ToolError

from .mime import (
    InputPlan,
    _build_media_content,
    _check_mime_matches_media_type,
    build_uri_media_content,
)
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
DEFAULT_UPLOAD_TIMEOUT_SECONDS = 120.0
DEFAULT_DELETE_UPLOADED_FILES = False
DEFAULT_UPLOAD_POLL_INTERVAL = 1.0
_CACHE_EXPIRY_BUFFER_SECONDS = 300.0
_DEFAULT_FILES_TTL_SECONDS = 47 * 3600.0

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


def _compute_file_sha256(path: Path) -> str:
    """Stream-compute SHA-256 hex digest of a local file without loading it fully into RAM."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _api_key_fingerprint(api_key: str) -> str:
    """Return a short non-reversible fingerprint to isolate upload caches per API key."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]


def _file_state_name(file_obj: Any) -> str:
    """Normalize a Files API File.state enum or string to uppercase (e.g. ACTIVE/PROCESSING/FAILED)."""
    raw = getattr(file_obj, "state", None)
    if raw is None and isinstance(file_obj, Mapping):
        raw = file_obj.get("state")
    if raw is None:
        return "ACTIVE"
    val = getattr(raw, "value", raw)
    text = str(val).strip().upper()
    if "." in text:
        text = text.rsplit(".", 1)[-1]
    return text or "ACTIVE"


def _file_field(file_obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(file_obj, Mapping):
        return file_obj.get(name, default)
    return getattr(file_obj, name, default)


def _parse_expiration_epoch(value: Any) -> float | None:
    """Convert a datetime or ISO-8601 string expiration_time into UTC epoch seconds."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return dt.timestamp()
    if isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.timestamp()
        except ValueError:
            return None
    return None


@dataclass
class _CachedUploadedFile:
    name: str
    uri: str
    mime_type: str
    expires_at: float


@dataclass
class PreparedInput:
    """Resolved GenAI input payload and transport telemetry produced from an InputPlan."""

    input_data: Any
    uploaded_file_names: list[str] = field(default_factory=list)
    auto_uploaded: list[dict[str, Any]] = field(default_factory=list)
    resolved_files: list[dict[str, Any]] = field(default_factory=list)
    remote_uris: list[str] = field(default_factory=list)

    @property
    def used_cached_uploads(self) -> list[str]:
        return [
            entry["file_name"]
            for entry in self.auto_uploaded
            if entry.get("cached") and entry.get("file_name")
        ]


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
        upload_timeout_seconds: float | None = None,
        delete_uploaded_files: bool | None = None,
        upload_poll_interval: float = DEFAULT_UPLOAD_POLL_INTERVAL,
        upload_cache_store: Any | None = None,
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

        if upload_timeout_seconds is None:
            raw_upload_timeout = os.environ.get("GEMINI_DECISION_UPLOAD_TIMEOUT")
            if raw_upload_timeout is not None and raw_upload_timeout.strip():
                try:
                    upload_timeout_seconds = float(raw_upload_timeout.strip())
                except ValueError:
                    upload_timeout_seconds = DEFAULT_UPLOAD_TIMEOUT_SECONDS
            else:
                upload_timeout_seconds = DEFAULT_UPLOAD_TIMEOUT_SECONDS
        self.upload_timeout_seconds = max(0.0, float(upload_timeout_seconds))

        if delete_uploaded_files is None:
            delete_uploaded_files = _parse_bool_env(
                "GEMINI_DECISION_DELETE_UPLOADED_FILES", DEFAULT_DELETE_UPLOADED_FILES
            )
        self.delete_uploaded_files = bool(delete_uploaded_files)
        self.upload_poll_interval = max(0.0, float(upload_poll_interval))

        self._clients: dict[str, genai.Client] = {}
        self._upload_cache: dict[tuple[str, str, str], _CachedUploadedFile] = {}
        self.upload_cache_store = upload_cache_store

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

    async def _wait_for_file_active(
        self,
        client: Any,
        file_obj: Any,
        *,
        file_name: str,
        wait_timeout: float | None = None,
    ) -> Any:
        """Wait until a Gemini Files API resource transitions from PROCESSING to ACTIVE."""
        timeout = (
            self.upload_timeout_seconds
            if wait_timeout is None
            else max(0.0, float(wait_timeout))
        )
        deadline = time.monotonic() + timeout if timeout > 0 else None
        poll_delay = self.upload_poll_interval

        current = file_obj
        while True:
            state = _file_state_name(current)
            if state == "ACTIVE":
                return current
            if state == "FAILED":
                err = _file_field(current, "error")
                detail = sanitize_error_message(str(err)) if err else "unknown processing error"
                raise ToolError(
                    f"Gemini Files API resource '{file_name}' failed processing: {detail}"
                )
            if state != "PROCESSING":
                raise ToolError(
                    f"Gemini Files API resource '{file_name}' is in unexpected state '{state}'."
                )

            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ToolError(
                        f"Timed out waiting for Gemini Files API resource '{file_name}' "
                        f"to become ACTIVE after {timeout:.1f}s."
                    )
                sleep_for = min(poll_delay, remaining)
            else:
                sleep_for = poll_delay

            if sleep_for > 0:
                await asyncio.sleep(sleep_for)
            poll_delay = min(5.0, max(poll_delay * 1.5, 0.05)) if poll_delay > 0 else 0.0

            try:
                current = await asyncio.to_thread(client.files.get, name=file_name)
            except Exception as exc:
                raise ToolError(
                    f"Failed while polling Gemini Files API resource '{file_name}': "
                    f"{sanitize_error_message(str(exc))}"
                ) from exc

    async def resolve_file_ref(
        self,
        file_name: str,
        *,
        api_key: str | None = None,
        wait_timeout: float | None = None,
    ) -> tuple[str, str, str]:
        """Resolve a 'files/<id>' reference via client.files.get() and ensure it is ACTIVE."""
        client = self.get_client(api_key)
        try:
            file_obj = await asyncio.to_thread(client.files.get, name=file_name)
        except Exception as exc:
            raise ToolError(
                f"Failed to resolve Gemini Files API resource '{file_name}': "
                f"{sanitize_error_message(str(exc))}"
            ) from exc

        file_obj = await self._wait_for_file_active(
            client, file_obj, file_name=file_name, wait_timeout=wait_timeout
        )
        resolved_name = str(_file_field(file_obj, "name") or file_name)
        uri = _file_field(file_obj, "uri")
        mime_type = _file_field(file_obj, "mime_type")
        if not isinstance(uri, str) or not uri.strip():
            raise ToolError(
                f"Gemini Files API resource '{resolved_name}' did not return a valid 'uri'."
            )
        if not isinstance(mime_type, str) or not mime_type.strip():
            raise ToolError(
                f"Gemini Files API resource '{resolved_name}' did not return a valid 'mime_type'."
            )
        return resolved_name, uri.strip(), mime_type.strip()

    def evict_cached_file(self, file_name: str) -> None:
        """Remove any cached upload entry matching the given Files API resource name."""
        stale_keys = [k for k, entry in self._upload_cache.items() if entry.name == file_name]
        for key in stale_keys:
            self._upload_cache.pop(key, None)
        if self.upload_cache_store is not None:
            try:
                self.upload_cache_store.delete_uploaded_file_by_name(file_name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Failed to evict persisted upload cache entry '%s': %s", file_name, exc
                )

    async def upload_file_with_cache(
        self,
        path: Path,
        mime_type: str,
        *,
        api_key: str | None = None,
        delete_after: bool | None = None,
        bypass_cache: bool = False,
    ) -> tuple[str, str, str, bool]:
        """Upload a local file via Gemini Files API, reusing SHA-256 cached uploads when allowed."""
        resolved_key = resolve_api_key(api_key, self.default_api_key)
        should_delete = self.delete_uploaded_files if delete_after is None else bool(delete_after)
        key_fp = _api_key_fingerprint(resolved_key)
        sha256 = await asyncio.to_thread(_compute_file_sha256, path)
        cache_key = (sha256, mime_type, key_fp)

        if not should_delete and not bypass_cache:
            cached = self._upload_cache.get(cache_key)
            if cached is not None:
                if cached.expires_at - _CACHE_EXPIRY_BUFFER_SECONDS > time.time():
                    logger.info(
                        "Reusing cached Gemini Files API upload '%s' for '%s'",
                        cached.name,
                        path.name,
                    )
                    return cached.name, cached.uri, cached.mime_type, True
                self._upload_cache.pop(cache_key, None)

            if self.upload_cache_store is not None:
                try:
                    persisted = await asyncio.to_thread(
                        self.upload_cache_store.get_uploaded_file,
                        sha256,
                        mime_type,
                        key_fp,
                        min_valid_until=time.time() + _CACHE_EXPIRY_BUFFER_SECONDS,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to read persisted upload cache: %s", exc)
                    persisted = None
                if persisted is not None:
                    entry = _CachedUploadedFile(
                        name=persisted["name"],
                        uri=persisted["uri"],
                        mime_type=persisted["mime_type"],
                        expires_at=float(persisted["expires_at"]),
                    )
                    self._upload_cache[cache_key] = entry
                    logger.info(
                        "Reusing SQLite-persisted Gemini Files API upload '%s' for '%s'",
                        entry.name,
                        path.name,
                    )
                    return entry.name, entry.uri, entry.mime_type, True

        client = self.get_client(resolved_key)
        try:
            file_obj = await asyncio.to_thread(
                client.files.upload,
                file=str(path),
                config={"mime_type": mime_type, "display_name": path.name},
            )
        except Exception as exc:
            raise ToolError(
                f"Failed to upload '{path.name}' to Gemini Files API: "
                f"{sanitize_error_message(str(exc))}"
            ) from exc

        uploaded_name = str(_file_field(file_obj, "name") or path.name)
        file_obj = await self._wait_for_file_active(client, file_obj, file_name=uploaded_name)
        uploaded_name = str(_file_field(file_obj, "name") or uploaded_name)
        uri = _file_field(file_obj, "uri")
        resolved_mime = str(_file_field(file_obj, "mime_type") or mime_type).strip()
        if not isinstance(uri, str) or not uri.strip():
            raise ToolError(
                f"Gemini Files API upload for '{path.name}' did not return a valid 'uri'."
            )

        if not should_delete:
            expires_at = _parse_expiration_epoch(_file_field(file_obj, "expiration_time")) or (
                time.time() + _DEFAULT_FILES_TTL_SECONDS
            )
            self._upload_cache[cache_key] = _CachedUploadedFile(
                name=uploaded_name,
                uri=uri.strip(),
                mime_type=resolved_mime,
                expires_at=expires_at,
            )
            if self.upload_cache_store is not None:
                try:
                    await asyncio.to_thread(
                        self.upload_cache_store.put_uploaded_file,
                        sha256=sha256,
                        mime_type=mime_type,
                        api_key_fp=key_fp,
                        file_name=uploaded_name,
                        uri=uri.strip(),
                        expires_at=expires_at,
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Failed to persist upload cache entry: %s", exc)

        return uploaded_name, uri.strip(), resolved_mime, False

    async def delete_files(
        self,
        file_names: list[str],
        *,
        api_key: str | None = None,
    ) -> None:
        """Best-effort delete temporary Files API uploads and evict them from local cache."""
        if not file_names:
            return
        try:
            client = self.get_client(api_key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Skipping Files API cleanup (client unavailable): %s", exc)
            return

        for file_name in file_names:
            self.evict_cached_file(file_name)
            try:
                await asyncio.to_thread(client.files.delete, name=file_name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Failed to delete temporary Gemini Files API resource '%s': %s",
                    file_name,
                    sanitize_error_message(str(exc)),
                )

    async def prepare_input(
        self,
        plan: InputPlan,
        *,
        api_key: str | None = None,
        bypass_cache: bool = False,
    ) -> PreparedInput:
        """Materialize an InputPlan into GenAI content objects, resolving Files API refs and uploads."""
        materialized: list[Any] = []
        uploaded_file_names: list[str] = []
        auto_uploaded: list[dict[str, Any]] = []
        resolved_files: list[dict[str, Any]] = []
        remote_uris: list[str] = []

        try:
            for item in plan.items:
                if item.transport == "inline_text":
                    materialized.append(item.content)
                    continue

                if item.transport == "remote_uri":
                    materialized.append(item.content)
                    if item.display_uri:
                        remote_uris.append(item.display_uri)
                    continue

                if item.transport == "inline_media":
                    if item.content is not None:
                        materialized.append(item.content)
                    elif item.local_path is not None and item.mime_type:
                        materialized.append(
                            _build_media_content(
                                item.local_path,
                                item.mime_type,
                                media_type=item.media_type,
                                extra_kwargs=item.extra_kwargs,
                            )
                        )
                    else:
                        raise ToolError(f"Cannot materialize inline media at index {item.index}.")
                    continue

                if item.transport == "files_api_ref":
                    assert item.file_name is not None
                    resolved_name, uri, resolved_mime = await self.resolve_file_ref(
                        item.file_name, api_key=api_key
                    )
                    effective_mime = item.mime_type or resolved_mime
                    if item.media_type:
                        _check_mime_matches_media_type(item.media_type, effective_mime)
                    materialized.append(
                        build_uri_media_content(
                            uri,
                            effective_mime,
                            media_type=item.media_type,
                            extra_kwargs=item.extra_kwargs,
                        )
                    )
                    resolved_files.append(
                        {
                            "file_name": resolved_name,
                            "mime_type": effective_mime,
                        }
                    )
                    continue

                if item.transport == "auto_upload":
                    assert item.local_path is not None and item.mime_type is not None
                    uploaded_name, uri, resolved_mime, was_cached = (
                        await self.upload_file_with_cache(
                            item.local_path,
                            item.mime_type,
                            api_key=api_key,
                            delete_after=self.delete_uploaded_files,
                            bypass_cache=bypass_cache,
                        )
                    )
                    if self.delete_uploaded_files and not was_cached:
                        uploaded_file_names.append(uploaded_name)
                    materialized.append(
                        build_uri_media_content(
                            uri,
                            resolved_mime,
                            media_type=item.media_type,
                            extra_kwargs=item.extra_kwargs,
                        )
                    )
                    auto_uploaded.append(
                        {
                            "path": str(item.local_path),
                            "file_name": uploaded_name,
                            "mime_type": resolved_mime,
                            "raw_bytes": item.raw_bytes,
                            "cached": was_cached,
                        }
                    )
                    continue

                raise ToolError(f"Unsupported transport kind '{item.transport}'.")
        except Exception:
            if self.delete_uploaded_files and uploaded_file_names:
                await self.delete_files(uploaded_file_names, api_key=api_key)
            raise

        input_data: Any = materialized if plan.is_list else materialized[0]
        return PreparedInput(
            input_data=input_data,
            uploaded_file_names=uploaded_file_names,
            auto_uploaded=auto_uploaded,
            resolved_files=resolved_files,
            remote_uris=remote_uris,
        )
