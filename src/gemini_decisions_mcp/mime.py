"""Strict multimodal MIME dispatching, remote URI validation, and input planning for Gemini Decisions API."""

from __future__ import annotations

import ipaddress
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from urllib.parse import unquote, urlsplit

from google.genai._gaos.types.interactions import (
    audiocontent,
    documentcontent,
    imagecontent,
    textcontent,
    videocontent,
)
from mcp.server.mcpserver.exceptions import ToolError

from .validation import sanitize_url_for_display

# Default cumulative inline request budget (base64-adjusted bytes for binary payloads).
DEFAULT_MAX_INLINE_BYTES = 20 * 1024 * 1024
# Maximum single-file upload size supported by the Gemini Files API (2 GiB).
DEFAULT_MAX_UPLOAD_BYTES = 2 * 1024 * 1024 * 1024
DEFAULT_AUTO_UPLOAD = True

FILES_API_NAME_RE = re.compile(r"^files/[A-Za-z0-9_-]{1,128}$")
_FILES_API_URL_RE = re.compile(
    r"^https://generativelanguage\.googleapis\.com/v\d+(?:alpha|beta)?/(files/[A-Za-z0-9_-]{1,128})$"
)

TransportKind = Literal[
    "inline_text",
    "inline_media",
    "auto_upload",
    "files_api_ref",
    "remote_uri",
]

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
    ".ini",
    ".cfg",
    ".conf",
    ".log",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".py",
    ".rs",
    ".go",
    ".java",
    ".kt",
    ".rb",
    ".php",
    ".swift",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".sh",
    ".bash",
    ".zsh",
    ".html",
    ".css",
    ".scss",
    ".vue",
    ".svelte",
    ".xml",
    ".sql",
    ".proto",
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


def resolve_auto_upload(auto_upload: bool | None = None) -> bool:
    """Resolve whether large local files should auto-upload via Gemini Files API."""
    if auto_upload is not None:
        return bool(auto_upload)
    raw = os.environ.get("GEMINI_DECISION_AUTO_UPLOAD")
    if raw is None or not raw.strip():
        return DEFAULT_AUTO_UPLOAD
    lowered = raw.strip().lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    return DEFAULT_AUTO_UPLOAD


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
            "Reduce file size, enable GEMINI_DECISION_AUTO_UPLOAD=true, pass a Files API "
            "reference (files/<id>) or HTTPS URI dict, or raise GEMINI_DECISION_MAX_INLINE_BYTES."
        )


def media_type_for_mime(mime: str) -> str:
    """Map a MIME type to one of the Decisions API media content families."""
    lowered = mime.strip().lower()
    if lowered.startswith("image/"):
        return "image"
    if lowered.startswith("audio/"):
        return "audio"
    if lowered.startswith("video/"):
        return "video"
    return "document"


def _check_mime_matches_media_type(media_type: str, mime: str) -> None:
    """Reject obvious mismatches between declared media type and MIME type."""
    lowered = mime.strip().lower()
    if not lowered or "/" not in lowered:
        raise ToolError(f"Invalid MIME type {mime!r} for '{media_type}' content block.")
    if media_type == "image" and not lowered.startswith("image/"):
        raise ToolError(
            f"MIME type '{mime}' does not match content type 'image'. "
            "Use type='document'/'audio'/'video' or provide an image/* MIME type."
        )
    if media_type == "audio" and not lowered.startswith("audio/"):
        raise ToolError(
            f"MIME type '{mime}' does not match content type 'audio'. "
            "Use type='document'/'image'/'video' or provide an audio/* MIME type."
        )
    if media_type == "video" and not lowered.startswith("video/"):
        raise ToolError(
            f"MIME type '{mime}' does not match content type 'video'. "
            "Use type='document'/'image'/'audio' or provide a video/* MIME type."
        )
    if media_type == "document" and lowered.startswith(("image/", "audio/", "video/")):
        raise ToolError(
            f"MIME type '{mime}' does not match content type 'document'. "
            f"Use type='{media_type_for_mime(lowered)}' instead."
        )


def extract_files_api_name(value: str) -> str | None:
    """Return canonical 'files/<id>' if value is a Files API resource name or Gemini Files URL."""
    stripped = value.strip()
    if FILES_API_NAME_RE.match(stripped):
        return stripped
    # Match full Gemini Developer API Files URL (ignore query params if any).
    base = stripped.split("?", 1)[0].split("#", 1)[0]
    match = _FILES_API_URL_RE.match(base)
    if match:
        return match.group(1)
    return None


def _is_disallowed_remote_host(hostname: str) -> bool:
    """Return True if hostname targets localhost, private/loopback/link-local IPs, or internal TLDs."""
    host = hostname.strip().lower().rstrip(".")
    if not host:
        return True
    if host in {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}:
        return True
    if host.endswith((".localhost", ".local", ".internal")):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_remote_uri(uri: str) -> tuple[str, str | None]:
    """Validate an HTTPS media URI and optionally infer its MIME type from the URL path.

    Never performs outbound HTTP requests. Rejects non-HTTPS schemes, embedded credentials,
    and localhost/private/link-local literal IP hosts.
    """
    if not isinstance(uri, str) or not uri.strip():
        raise ToolError("Remote media 'uri' must be a non-empty HTTPS URL string.")
    cleaned = uri.strip()
    if any(ch in cleaned for ch in ("\n", "\r", "\x00")):
        raise ToolError("Remote media 'uri' contains invalid control characters.")

    try:
        parts = urlsplit(cleaned)
    except ValueError as exc:
        raise ToolError(f"Invalid remote media URI: {exc}") from exc

    scheme = parts.scheme.lower()
    if scheme != "https":
        safe = sanitize_url_for_display(cleaned, redact_all_query=True)
        raise ToolError(
            f"Unsupported URI scheme '{scheme or 'none'}' in '{safe}'. "
            "Only 'https://' media URIs or Gemini Files API names ('files/<id>') are allowed."
        )
    if parts.username is not None or parts.password is not None:
        raise ToolError(
            "Remote media 'uri' must not contain embedded username/password credentials."
        )
    if not parts.hostname or _is_disallowed_remote_host(parts.hostname):
        raise ToolError(
            f"Remote media host '{parts.hostname or ''}' is not allowed. "
            "Use a public HTTPS host or upload local files directly."
        )

    inferred_mime: str | None = None
    decoded_path = unquote(parts.path or "")
    suffix = PurePosixPath(decoded_path).suffix.lower()
    if suffix in STRICT_MIME_REGISTRY:
        inferred_mime = STRICT_MIME_REGISTRY[suffix]

    return cleaned, inferred_mime


def _safe_existing_file(candidate: str | Path) -> Path | None:
    """Return Path if candidate refers to an existing regular file, safely ignoring long/invalid strings."""
    if isinstance(candidate, Path):
        try:
            return candidate if candidate.exists() and candidate.is_file() else None
        except OSError:
            return None
    if (
        not candidate
        or "\n" in candidate
        or "\r" in candidate
        or "\x00" in candidate
        or len(candidate) > 4096
    ):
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


def _extract_extra_kwargs(content_cls: Any, item: dict[str, Any], skip_keys: set[str]) -> dict[str, Any]:
    extra_kwargs: dict[str, Any] = {}
    allowed_fields = getattr(content_cls, "model_fields", {})
    for key, val in item.items():
        if key in skip_keys or val is None:
            continue
        if not allowed_fields or key in allowed_fields:
            extra_kwargs[key] = val
    return extra_kwargs


def _build_media_content(
    path: Path,
    mime: str,
    *,
    media_type: str | None = None,
    extra_kwargs: dict[str, Any] | None = None,
) -> Any:
    """Instantiate the GenAI content class corresponding to a local file and strict MIME type."""
    resolved_type = media_type or media_type_for_mime(mime)
    content_cls = _CONTENT_CLASS_BY_TYPE.get(resolved_type, documentcontent.DocumentContent)
    kwargs: dict[str, Any] = {"data": path, "mime_type": mime}
    if extra_kwargs:
        allowed_fields = getattr(content_cls, "model_fields", {})
        for k, v in extra_kwargs.items():
            if v is not None and (not allowed_fields or k in allowed_fields):
                kwargs[k] = v
    return content_cls(**kwargs)


def build_uri_media_content(
    uri: str,
    mime: str | None,
    *,
    media_type: str | None = None,
    extra_kwargs: dict[str, Any] | None = None,
) -> Any:
    """Instantiate the GenAI content class for a remote HTTPS or Gemini Files API URI."""
    resolved_type = media_type or (media_type_for_mime(mime) if mime else "document")
    content_cls = _CONTENT_CLASS_BY_TYPE.get(resolved_type, documentcontent.DocumentContent)
    kwargs: dict[str, Any] = {"uri": uri}
    if mime:
        kwargs["mime_type"] = mime
    if extra_kwargs:
        allowed_fields = getattr(content_cls, "model_fields", {})
        for k, v in extra_kwargs.items():
            if v is not None and (not allowed_fields or k in allowed_fields):
                kwargs[k] = v
    return content_cls(**kwargs)


@dataclass
class PlannedInputItem:
    """Pre-flight plan for a single input element."""

    index: int
    transport: TransportKind
    content: Any | None = None
    media_type: str | None = None
    mime_type: str | None = None
    local_path: Path | None = None
    raw_bytes: int = 0
    inline_cost_bytes: int = 0
    file_name: str | None = None
    uri: str | None = None
    display_uri: str | None = None
    extra_kwargs: dict[str, Any] = field(default_factory=dict)
    can_auto_upload: bool = False

    def to_summary_dict(self) -> dict[str, Any]:
        info: dict[str, Any] = {
            "index": self.index,
            "transport": self.transport,
            "raw_bytes": self.raw_bytes,
            "inline_cost_bytes": self.inline_cost_bytes,
        }
        if self.media_type:
            info["media_type"] = self.media_type
        if self.mime_type:
            info["mime_type"] = self.mime_type
        if self.local_path is not None:
            info["path"] = str(self.local_path)
        if self.file_name:
            info["file_name"] = self.file_name
        if self.display_uri:
            info["uri"] = self.display_uri
        if self.extra_kwargs:
            info["options"] = dict(self.extra_kwargs)
        return info


@dataclass
class InputPlan:
    """Pre-flight plan across all input items."""

    items: list[PlannedInputItem]
    is_list: bool
    max_inline_bytes: int
    auto_upload_enabled: bool
    total_inline_bytes: int

    @property
    def needs_remote_resolution(self) -> bool:
        return any(item.transport in {"files_api_ref", "auto_upload"} for item in self.items)

    @property
    def auto_upload_items(self) -> list[PlannedInputItem]:
        return [item for item in self.items if item.transport == "auto_upload"]

    @property
    def files_api_ref_items(self) -> list[PlannedInputItem]:
        return [item for item in self.items if item.transport == "files_api_ref"]

    @property
    def remote_uri_items(self) -> list[PlannedInputItem]:
        return [item for item in self.items if item.transport == "remote_uri"]

    def materialize_sync(self) -> Any:
        """Materialize inline/remote_uri items without performing any network calls."""
        materialized: list[Any] = []
        for item in self.items:
            if item.transport == "files_api_ref":
                raise ToolError(
                    f"Files API reference '{item.file_name}' requires async resolution via "
                    "DecisionsClient / MCP server."
                )
            if item.transport == "auto_upload":
                raise ToolError(
                    f"Large local file '{item.local_path}' requires async Files API upload via "
                    "DecisionsClient / MCP server."
                )
            if item.content is not None:
                materialized.append(item.content)
            elif item.transport == "inline_media" and item.local_path is not None and item.mime_type:
                materialized.append(
                    _build_media_content(
                        item.local_path,
                        item.mime_type,
                        media_type=item.media_type,
                        extra_kwargs=item.extra_kwargs,
                    )
                )
            else:
                raise ToolError(f"Cannot materialize input item at index {item.index}.")
        return materialized if self.is_list else materialized[0]

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "item_count": len(self.items),
            "total_inline_bytes": self.total_inline_bytes,
            "max_inline_bytes": self.max_inline_bytes,
            "auto_upload_enabled": self.auto_upload_enabled,
            "would_auto_upload": [
                {
                    "index": item.index,
                    "path": str(item.local_path),
                    "mime_type": item.mime_type,
                    "raw_bytes": item.raw_bytes,
                }
                for item in self.auto_upload_items
            ],
            "files_api_refs": [
                item.file_name for item in self.files_api_ref_items if item.file_name
            ],
            "remote_uris": [
                item.display_uri for item in self.remote_uri_items if item.display_uri
            ],
            "items": [item.to_summary_dict() for item in self.items],
        }


def _inspect_item(item: Any, index: int) -> PlannedInputItem:
    """Inspect one input item without eagerly base64-encoding large local binary files."""
    if item is None:
        raise ToolError("Input state cannot be empty.")

    if isinstance(item, (str, Path)):
        path = _safe_existing_file(item)
        if path is not None:
            raw_size = _check_non_empty_local_file(path)
            ext = path.suffix.lower()
            if ext in STRICT_MIME_REGISTRY:
                mime = STRICT_MIME_REGISTRY[ext]
                return PlannedInputItem(
                    index=index,
                    transport="inline_media",
                    content=None,  # Built lazily only if not promoted to auto_upload
                    media_type=media_type_for_mime(mime),
                    mime_type=mime,
                    local_path=path,
                    raw_bytes=raw_size,
                    inline_cost_bytes=_base64_encoded_size(raw_size),
                    can_auto_upload=True,
                )
            if ext in TEXT_EXTENSIONS:
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except Exception as exc:
                    raise ToolError(f"Failed to read text file '{path}': {exc}") from exc
                if not text.strip():
                    raise ToolError(f"Input text file '{path}' is empty or whitespace-only.")
                encoded_len = len(text.encode("utf-8"))
                return PlannedInputItem(
                    index=index,
                    transport="inline_text",
                    content=textcontent.TextContent(text=text),
                    mime_type="text/plain",
                    local_path=path,
                    raw_bytes=raw_size,
                    inline_cost_bytes=encoded_len,
                )
            raise ToolError(
                f"Unsupported file extension '{ext}' for file '{path}'. "
                "To prevent misclassification, unknown binary files cannot be sent as "
                "application/octet-stream. Please convert to one of: "
                f"{sorted(STRICT_MIME_REGISTRY.keys())}"
            )

        text = str(item)
        if not text.strip():
            raise ToolError("Input state text cannot be empty or whitespace-only.")

        # Hybrid disambiguation: standalone 'files/<id>' resolves via Files API;
        # bare https:// URLs stay plain text so URL/phishing text evaluation is unaffected.
        stripped = text.strip()
        if isinstance(item, str) and FILES_API_NAME_RE.match(stripped):
            return PlannedInputItem(
                index=index,
                transport="files_api_ref",
                file_name=stripped,
                display_uri=stripped,
            )

        encoded_len = len(text.encode("utf-8"))
        return PlannedInputItem(
            index=index,
            transport="inline_text",
            content=textcontent.TextContent(text=text),
            mime_type="text/plain",
            raw_bytes=encoded_len,
            inline_cost_bytes=encoded_len,
        )

    if isinstance(item, dict):
        if not item:
            raise ToolError("Input state dict cannot be empty.")
        item_type = item.get("type")

        if item_type == "file":
            raw_ref = item.get("name") or item.get("uri")
            if not isinstance(raw_ref, str) or not raw_ref.strip():
                raise ToolError(
                    "File reference dict (type='file') requires a 'name' or 'uri' "
                    "matching 'files/<id>'."
                )
            file_name = extract_files_api_name(raw_ref)
            if not file_name:
                safe_ref = sanitize_url_for_display(raw_ref, redact_all_query=True)
                raise ToolError(
                    f"Invalid Files API reference '{safe_ref}'. "
                    "Expected 'files/<id>' (e.g. 'files/abc123') or a Gemini Files API URL."
                )
            mime = item.get("mime_type")
            if mime is not None and (not isinstance(mime, str) or not mime.strip()):
                raise ToolError("Optional 'mime_type' in file dict must be a non-empty string.")
            extra_kwargs = {
                k: v
                for k, v in item.items()
                if k not in {"type", "name", "uri", "mime_type"} and v is not None
            }
            return PlannedInputItem(
                index=index,
                transport="files_api_ref",
                media_type=media_type_for_mime(mime) if isinstance(mime, str) else None,
                mime_type=mime.strip() if isinstance(mime, str) else None,
                file_name=file_name,
                display_uri=file_name,
                extra_kwargs=extra_kwargs,
            )

        if item_type in _CONTENT_CLASS_BY_TYPE:
            data = item.get("data")
            uri = item.get("uri")
            mime = item.get("mime_type")
            content_cls = _CONTENT_CLASS_BY_TYPE[item_type]

            if data is not None and uri is not None:
                raise ToolError(
                    f"Media content block '{item_type}' cannot specify both 'data' and 'uri'."
                )

            if uri is not None:
                if not isinstance(uri, str) or not uri.strip():
                    raise ToolError(f"Media content block '{item_type}' has empty 'uri'.")
                extra_kwargs = _extract_extra_kwargs(
                    content_cls, item, skip_keys={"type", "data", "uri", "mime_type"}
                )
                file_name = extract_files_api_name(uri)
                if file_name is not None:
                    if mime is not None:
                        if not isinstance(mime, str) or not mime.strip():
                            raise ToolError(
                                f"Media content block '{item_type}' has invalid 'mime_type'."
                            )
                        _check_mime_matches_media_type(item_type, mime)
                    return PlannedInputItem(
                        index=index,
                        transport="files_api_ref",
                        media_type=item_type,
                        mime_type=mime.strip() if isinstance(mime, str) else None,
                        file_name=file_name,
                        display_uri=file_name,
                        extra_kwargs=extra_kwargs,
                    )

                validated_uri, inferred_mime = validate_remote_uri(uri)
                resolved_mime: str | None = None
                if mime is not None:
                    if not isinstance(mime, str) or not mime.strip():
                        raise ToolError(
                            f"Media content block '{item_type}' has invalid 'mime_type'."
                        )
                    resolved_mime = mime.strip()
                    _check_mime_matches_media_type(item_type, resolved_mime)
                elif inferred_mime is not None:
                    _check_mime_matches_media_type(item_type, inferred_mime)
                    resolved_mime = inferred_mime

                return PlannedInputItem(
                    index=index,
                    transport="remote_uri",
                    content=build_uri_media_content(
                        validated_uri,
                        resolved_mime,
                        media_type=item_type,
                        extra_kwargs=extra_kwargs,
                    ),
                    media_type=item_type,
                    mime_type=resolved_mime,
                    uri=validated_uri,
                    display_uri=sanitize_url_for_display(validated_uri, redact_all_query=True),
                    extra_kwargs=extra_kwargs,
                )

            if data is None:
                raise ToolError(
                    f"Media content block '{item_type}' requires either 'data' or 'uri'."
                )

            path = _safe_existing_file(data) if isinstance(data, (str, Path)) else None
            if path is not None:
                raw_size = _check_non_empty_local_file(path)
                resolved_mime = mime or STRICT_MIME_REGISTRY.get(path.suffix.lower())
                if not resolved_mime:
                    raise ToolError(
                        f"Missing or unknown MIME type for '{path}'. "
                        "Provide 'mime_type' explicitly or use a supported extension."
                    )
                _check_mime_matches_media_type(item_type, resolved_mime)
                extra_kwargs = _extract_extra_kwargs(
                    content_cls, item, skip_keys={"type", "data", "uri", "mime_type"}
                )
                return PlannedInputItem(
                    index=index,
                    transport="inline_media",
                    content=None,
                    media_type=item_type,
                    mime_type=resolved_mime,
                    local_path=path,
                    raw_bytes=raw_size,
                    inline_cost_bytes=_base64_encoded_size(raw_size),
                    extra_kwargs=extra_kwargs,
                    can_auto_upload=True,
                )
            if isinstance(data, bytes):
                if len(data) == 0:
                    raise ToolError(f"Inline '{item_type}' data cannot be empty.")
                if isinstance(mime, str) and mime.strip():
                    _check_mime_matches_media_type(item_type, mime)
                return PlannedInputItem(
                    index=index,
                    transport="inline_media",
                    content=item,
                    media_type=item_type,
                    mime_type=mime if isinstance(mime, str) else None,
                    raw_bytes=len(data),
                    inline_cost_bytes=_base64_encoded_size(len(data)),
                )
            if isinstance(data, str):
                if not data.strip():
                    raise ToolError(f"Inline '{item_type}' data cannot be empty.")
                if isinstance(mime, str) and mime.strip():
                    _check_mime_matches_media_type(item_type, mime)
                encoded_len = len(data.encode("utf-8"))
                return PlannedInputItem(
                    index=index,
                    transport="inline_media",
                    content=item,
                    media_type=item_type,
                    mime_type=mime if isinstance(mime, str) else None,
                    raw_bytes=encoded_len,
                    inline_cost_bytes=encoded_len,
                )
            raise ToolError(
                f"Inline '{item_type}' data must be a file path, bytes, or base64 string."
            )

        if item_type == "text" and "text" in item:
            text_val = item["text"]
            if not isinstance(text_val, str) or not text_val.strip():
                raise ToolError("Text content block cannot be empty or whitespace-only.")
            encoded_len = len(text_val.encode("utf-8"))
            return PlannedInputItem(
                index=index,
                transport="inline_text",
                content=item,
                mime_type="text/plain",
                raw_bytes=encoded_len,
                inline_cost_bytes=encoded_len,
            )

        serialized = json.dumps(item, ensure_ascii=False, indent=2)
        encoded_len = len(serialized.encode("utf-8"))
        return PlannedInputItem(
            index=index,
            transport="inline_text",
            content=textcontent.TextContent(text=serialized),
            mime_type="application/json",
            raw_bytes=encoded_len,
            inline_cost_bytes=encoded_len,
        )

    text = str(item)
    if not text.strip():
        raise ToolError("Input state cannot be empty or whitespace-only.")
    encoded_len = len(text.encode("utf-8"))
    return PlannedInputItem(
        index=index,
        transport="inline_text",
        content=textcontent.TextContent(text=text),
        mime_type="text/plain",
        raw_bytes=encoded_len,
        inline_cost_bytes=encoded_len,
    )


def plan_input(
    state: str | dict[str, Any] | list[Any],
    *,
    max_inline_bytes: int | None = None,
    auto_upload: bool | None = None,
) -> InputPlan:
    """Inspect input state and build an offline transport plan (inline / auto_upload / files_api_ref / remote_uri)."""
    limit = resolve_max_inline_bytes(max_inline_bytes)
    allow_auto_upload = resolve_auto_upload(auto_upload)

    if isinstance(state, list):
        if not state:
            raise ToolError("Input state list cannot be empty.")
        raw_items = state
        is_list = True
    else:
        raw_items = [state]
        is_list = False

    planned = [_inspect_item(elem, idx) for idx, elem in enumerate(raw_items)]
    total_inline = sum(item.inline_cost_bytes for item in planned)

    if limit > 0 and total_inline > limit and allow_auto_upload:
        candidates = sorted(
            (item for item in planned if item.can_auto_upload and item.local_path is not None),
            key=lambda it: it.inline_cost_bytes,
            reverse=True,
        )
        for cand in candidates:
            if total_inline <= limit:
                break
            if cand.raw_bytes > DEFAULT_MAX_UPLOAD_BYTES:
                raise ToolError(
                    f"Input file '{cand.local_path}' ({_format_mb(cand.raw_bytes)}) exceeds "
                    f"the Gemini Files API maximum upload size ({_format_mb(DEFAULT_MAX_UPLOAD_BYTES)})."
                )
            total_inline -= cand.inline_cost_bytes
            cand.transport = "auto_upload"
            cand.content = None
            cand.inline_cost_bytes = 0

    context = "Cumulative inline input" if is_list else "Input"
    _check_inline_budget(total_inline, limit, context=context)

    return InputPlan(
        items=planned,
        is_list=is_list,
        max_inline_bytes=limit,
        auto_upload_enabled=allow_auto_upload,
        total_inline_bytes=total_inline,
    )


def normalize_input_item(item: Any, *, max_inline_bytes: int | None = None) -> Any:
    """Normalize a single input item synchronously into a multimodal GenAI content object."""
    plan = plan_input(item, max_inline_bytes=max_inline_bytes, auto_upload=False)
    return plan.materialize_sync()


def normalize_input(
    state: str | dict[str, Any] | list[Any],
    *,
    max_inline_bytes: int | None = None,
) -> Any:
    """Normalize input state synchronously (single item or list) for Decisions API input."""
    plan = plan_input(state, max_inline_bytes=max_inline_bytes, auto_upload=False)
    return plan.materialize_sync()
