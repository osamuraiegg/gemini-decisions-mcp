"""Strict multimodal MIME dispatching and input normalization for Gemini Decisions API."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from google.genai._gaos.types.interactions import (
    audiocontent,
    documentcontent,
    imagecontent,
    textcontent,
    videocontent,
)
from mcp.server.mcpserver.exceptions import ToolError

# Default cumulative inline request budget (base64-adjusted bytes for binary payloads).
DEFAULT_MAX_INLINE_BYTES = 20 * 1024 * 1024

# Strict MIME registry matching Google GenAI specifications exactly.
# Ambiguous MIME types like application/octet-stream or wrong Office MIME types
# can cause silent model degradation or off-target answers without raising errors.
STRICT_MIME_REGISTRY: dict[str, str] = {
    # Spreadsheets & Data
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".csv": "text/csv",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    # Documents
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".dotx": "application/vnd.openxmlformats-officedocument.wordprocessingml.template",
    ".odt": "application/vnd.oasis.opendocument.text",
    # Presentations
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/ms-powerpoint",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    # Images
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
    ".heic": "image/heic",
    ".heif": "image/heif",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
    # Audio
    ".wav": "audio/wav",
    ".mp3": "audio/mp3",
    ".m4a": "audio/m4a",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".aiff": "audio/aiff",
    ".aif": "audio/aiff",
    ".weba": "audio/webm",
    # Video
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/mov",
    ".avi": "video/avi",
    ".wmv": "video/wmv",
    ".mpeg": "video/mpeg",
    ".mpg": "video/mpg",
    ".flv": "video/x-flv",
    ".3gp": "video/3gpp",
}

TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".json",
    ".tsv",
    ".yaml",
    ".yml",
    ".toml",
    ".ts",
    ".js",
    ".py",
    ".rs",
    ".go",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".sh",
    ".bash",
    ".zsh",
    ".html",
    ".css",
    ".xml",
    ".sql",
}

_CONTENT_CLASS_BY_TYPE = {
    "document": documentcontent.DocumentContent,
    "image": imagecontent.ImageContent,
    "audio": audiocontent.AudioContent,
    "video": videocontent.VideoContent,
}


def resolve_max_inline_bytes(max_inline_bytes: int | None = None) -> int:
    """Resolve cumulative inline payload budget in bytes (<=0 disables limit)."""
    if max_inline_bytes is not None:
        return int(max_inline_bytes)
    raw = os.environ.get("GEMINI_DECISION_MAX_INLINE_BYTES")
    if raw is not None and raw.strip():
        try:
            return int(raw.strip())
        except ValueError:
            return DEFAULT_MAX_INLINE_BYTES
    return DEFAULT_MAX_INLINE_BYTES


def _base64_encoded_size(raw_bytes: int) -> int:
    """Return base64-encoded byte length for raw binary bytes."""
    if raw_bytes <= 0:
        return 0
    return ((raw_bytes + 2) // 3) * 4


def _format_mb(byte_count: int) -> str:
    return f"{byte_count / (1024 * 1024):.1f} MB"


def _check_inline_budget(total_bytes: int, limit_bytes: int, context: str = "Input") -> None:
    if limit_bytes > 0 and total_bytes > limit_bytes:
        raise ToolError(
            f"{context} exceeds the inline payload limit ({_format_mb(total_bytes)} > "
            f"{_format_mb(limit_bytes)} base64-adjusted). "
            "Reduce file size, pass a Files API URI dict, or raise GEMINI_DECISION_MAX_INLINE_BYTES."
        )


def _safe_existing_file(candidate: str | Path) -> Path | None:
    """Return Path if candidate refers to an existing regular file, safely ignoring long/invalid strings."""
    if isinstance(candidate, Path):
        try:
            return candidate if candidate.exists() and candidate.is_file() else None
        except OSError:
            return None
    if not candidate or "\n" in candidate or "\r" in candidate or "\x00" in candidate or len(candidate) > 4096:
        return None
    try:
        path = Path(candidate)
        return path if path.exists() and path.is_file() else None
    except OSError:
        return None


def _check_non_empty_local_file(path: Path) -> int:
    """Verify a local file is non-empty and return its raw byte size."""
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ToolError(f"Cannot access input file '{path}': {exc}") from exc
    if size == 0:
        raise ToolError(f"Input file '{path}' is empty (0 bytes).")
    return size


def _build_media_content(path: Path, mime: str) -> Any:
    """Instantiate the GenAI content class corresponding to a strict MIME type."""
    if mime.startswith("image/"):
        return imagecontent.ImageContent(data=path, mime_type=mime)
    if mime.startswith("audio/"):
        return audiocontent.AudioContent(data=path, mime_type=mime)
    if mime.startswith("video/"):
        return videocontent.VideoContent(data=path, mime_type=mime)
    return documentcontent.DocumentContent(data=path, mime_type=mime)


def _normalize_item_with_cost(item: Any) -> tuple[Any, int]:
    """Normalize one input item and return (content_object, inline_cost_bytes)."""
    if item is None:
        raise ToolError("Input state cannot be empty.")

    if isinstance(item, (str, Path)):
        path = _safe_existing_file(item)
        if path is not None:
            raw_size = _check_non_empty_local_file(path)
            ext = path.suffix.lower()
            if ext in STRICT_MIME_REGISTRY:
                return _build_media_content(path, STRICT_MIME_REGISTRY[ext]), _base64_encoded_size(
                    raw_size
                )
            if ext in TEXT_EXTENSIONS:
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except Exception as exc:
                    raise ToolError(f"Failed to read text file '{path}': {exc}") from exc
                if not text.strip():
                    raise ToolError(f"Input text file '{path}' is empty or whitespace-only.")
                return textcontent.TextContent(text=text), len(text.encode("utf-8"))
            raise ToolError(
                f"Unsupported file extension '{ext}' for file '{path}'. "
                "To prevent misclassification, unknown binary files cannot be sent as "
                "application/octet-stream. Please convert to one of: "
                f"{sorted(STRICT_MIME_REGISTRY.keys())}"
            )
        text = str(item)
        if not text.strip():
            raise ToolError("Input state text cannot be empty or whitespace-only.")
        return textcontent.TextContent(text=text), len(text.encode("utf-8"))

    if isinstance(item, dict):
        if not item:
            raise ToolError("Input state dict cannot be empty.")
        item_type = item.get("type")
        if item_type in _CONTENT_CLASS_BY_TYPE:
            data = item.get("data")
            mime = item.get("mime_type")
            path = _safe_existing_file(data) if isinstance(data, (str, Path)) else None
            if path is not None:
                raw_size = _check_non_empty_local_file(path)
                mime = mime or STRICT_MIME_REGISTRY.get(path.suffix.lower())
                if not mime:
                    raise ToolError(
                        f"Missing or unknown MIME type for '{path}'. "
                        "Provide 'mime_type' explicitly or use a supported extension."
                    )
                content_cls = _CONTENT_CLASS_BY_TYPE[item_type]
                extra_kwargs: dict[str, Any] = {}
                allowed_fields = getattr(content_cls, "model_fields", {})
                for key, val in item.items():
                    if key in ("type", "data", "mime_type") or val is None:
                        continue
                    if not allowed_fields or key in allowed_fields:
                        extra_kwargs[key] = val
                return (
                    content_cls(data=path, mime_type=mime, **extra_kwargs),
                    _base64_encoded_size(raw_size),
                )
            if isinstance(data, bytes):
                if len(data) == 0:
                    raise ToolError(f"Inline '{item_type}' data cannot be empty.")
                return item, _base64_encoded_size(len(data))
            if isinstance(data, str):
                if not data.strip():
                    raise ToolError(f"Inline '{item_type}' data cannot be empty.")
                return item, len(data.encode("utf-8"))
            return item, 0
        if item_type == "text" and "text" in item:
            text_val = item["text"]
            if not isinstance(text_val, str) or not text_val.strip():
                raise ToolError("Text content block cannot be empty or whitespace-only.")
            return item, len(text_val.encode("utf-8"))
        serialized = json.dumps(item, ensure_ascii=False, indent=2)
        return textcontent.TextContent(text=serialized), len(serialized.encode("utf-8"))

    text = str(item)
    if not text.strip():
        raise ToolError("Input state cannot be empty or whitespace-only.")
    return textcontent.TextContent(text=text), len(text.encode("utf-8"))


def normalize_input_item(item: Any, *, max_inline_bytes: int | None = None) -> Any:
    """Normalize a single input item into a multimodal GenAI content object."""
    limit = resolve_max_inline_bytes(max_inline_bytes)
    normalized, cost = _normalize_item_with_cost(item)
    _check_inline_budget(cost, limit, context="Input item")
    return normalized


def normalize_input(
    state: str | dict[str, Any] | list[Any],
    *,
    max_inline_bytes: int | None = None,
) -> Any:
    """Normalize input state (single item or list) for Decisions API input."""
    limit = resolve_max_inline_bytes(max_inline_bytes)
    if isinstance(state, list):
        if not state:
            raise ToolError("Input state list cannot be empty.")
        normalized_items: list[Any] = []
        total_cost = 0
        for elem in state:
            item_obj, cost = _normalize_item_with_cost(elem)
            total_cost += cost
            _check_inline_budget(total_cost, limit, context="Cumulative inline input")
            normalized_items.append(item_obj)
        return normalized_items
    normalized, cost = _normalize_item_with_cost(state)
    _check_inline_budget(cost, limit, context="Input")
    return normalized
