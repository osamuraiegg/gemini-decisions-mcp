"""Gemini Decisions API MCP Server and client toolkit."""

from .client import (
    DEFAULT_MODEL,
    DecisionsClient,
    load_env_file,
    resolve_api_key,
    resolve_default_model,
)
from .formatting import (
    format_answer,
    format_choice_answer,
    format_noul_answer,
    format_score_answer,
)
from .mime import STRICT_MIME_REGISTRY, TEXT_EXTENSIONS, normalize_input, normalize_input_item
from .server import create_server, main
from .store import DecisionStore, extract_state_metadata, resolve_data_dir
from .ui_loader import APP_MIME_TYPE, APP_URI, load_app_html

__all__ = [
    "APP_MIME_TYPE",
    "APP_URI",
    "DEFAULT_MODEL",
    "STRICT_MIME_REGISTRY",
    "TEXT_EXTENSIONS",
    "DecisionStore",
    "DecisionsClient",
    "create_server",
    "extract_state_metadata",
    "format_answer",
    "format_choice_answer",
    "format_noul_answer",
    "format_score_answer",
    "load_app_html",
    "load_env_file",
    "main",
    "normalize_input",
    "normalize_input_item",
    "resolve_api_key",
    "resolve_data_dir",
    "resolve_default_model",
]
