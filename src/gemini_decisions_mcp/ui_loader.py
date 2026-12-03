"""Loader for the bundled single-file MCP App HTML resource."""

from __future__ import annotations

import os
from importlib import resources
from pathlib import Path

APP_URI = "ui://gemini-decisions/app.html"
APP_MIME_TYPE = "text/html;profile=mcp-app"

_FALLBACK_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Gemini Decisions App</title>
  <style>
    body { font-family: system-ui, sans-serif; padding: 20px; color: #1f2937; }
    code { background: #f3f4f6; padding: 2px 6px; border-radius: 4px; }
  </style>
</head>
<body>
  <h2>Gemini Decisions MCP App UI is not built yet</h2>
  <p>Run <code>cd ui &amp;&amp; npm install &amp;&amp; npm run build</code> to generate
     <code>src/gemini_decisions_mcp/assets/app.html</code>.</p>
</body>
</html>
"""


def load_app_html(app_html_path: str | Path | None = None) -> str:
    """Return the single-file MCP App HTML document.

    Precedence:
    1. Explicit ``app_html_path`` argument (useful for tests or CLI ``--app-html``).
    2. ``GEMINI_DECISIONS_APP_HTML`` environment variable (hot-reload during UI development).
    3. Bundled package asset ``gemini_decisions_mcp/assets/app.html``.
    4. Fallback placeholder HTML when the UI bundle has not been built yet.
    """
    candidates: list[Path] = []
    if app_html_path is not None:
        candidates.append(Path(app_html_path).expanduser())
    env_path = os.environ.get("GEMINI_DECISIONS_APP_HTML")
    if env_path and env_path.strip():
        candidates.append(Path(env_path.strip()).expanduser())

    for path in candidates:
        if path.exists() and path.is_file():
            return path.read_text(encoding="utf-8")

    try:
        asset = resources.files("gemini_decisions_mcp").joinpath("assets/app.html")
        if asset.is_file():
            return asset.read_text(encoding="utf-8")
    except (OSError, ModuleNotFoundError):
        return _FALLBACK_HTML

    return _FALLBACK_HTML
