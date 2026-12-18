<h1>
  <img src="./assets/logo.svg" width="40" height="40" align="absmiddle" alt="Gemini Decisions logo" />
  gemini-decisions-mcp
</h1>

**English** | [日本語](./README.ja.md)

[Features](#features--capabilities) | [Installation](#installation--configuration) | [Usage](#usage--verification) | [MCP Tools](#mcp-tools) | [Architecture & Benchmarks](#architecture--benchmarks) | [Links](#official-documentation--related-links)

An MCP (Model Context Protocol) server, interactive Antigravity MCP App & Plugin, Agent Skill (`/gemini-decisions`), and Python toolkit for Google Gemini Decisions API (`gemini-decision-2`), built for ultra-low-latency, calibrated, zero-output-token multimodal judgments.

---

## Features & Capabilities

Traditional generative LLMs are suboptimal for routing, classification, compliance gates, and rubric checks: they generate tokens sequentially (slow), incur output token fees, require fragile JSON parsing, and often emit poorly calibrated confidence scores.

`gemini-decision-2` acts as a fast, intuitive decision engine (System One).

- Zero Output Tokens (`output_tokens = 0`): Evaluates probabilities directly in a single forward pass with $0 output token cost. `noul` spans the full `[0, 1]` range, and `score` uses spread-aware `confidence`.
- Ultra-Low Latency & Frontier Accuracy (~120–170 ms spec; Artificial Analysis Decision Index 79): Scores hundreds of questions over shared multimodal context in milliseconds with persistent HTTP keep-alive.
- 256K Shared Context (262,144 tokens): Feed entire source files, long PDF specs, or multi-file comparisons at once.
- Up to 1,000 Parallel Questions: Evaluate `noul` (Yes/No), `choice` (2–255 options), and `score` (ordered rubric) simultaneously in one request.
- Full Multimodal Input with Strict MIME Dispatching: Natively handles `.xlsx`, `.xls`, `.csv`, `.ods`, `.docx`, `.pptx`, `.pdf`, images, audio, and video without silent `application/octet-stream` degradation.
- Zero Local GPU/RAM Footprint: Replaces heavy local decision servers (~10 GB+ RAM/VRAM) with an on-demand stdio MCP server (~30–50 MB RAM).

### Interactive MCP App UI & Antigravity Plugin

This repository is structured directly as an Antigravity Plugin (`plugin.json` + `mcp_config.json` at the repository root) and ships a self-contained single-file MCP App (`ui://gemini-decisions/app.html`, SEP-1865 + Antigravity extensions) backed by local SQLite persistence (`--data-dir` / `${PLUGIN_DATA}`).

- Inline Cards: `decision_noul`, `decision_choice`, `decision_score`, and `decision_evaluate` render calibrated gauges, probability distribution bars, interactive PASS/FAIL threshold sliders, referenced file jump chips (`toggle-aux-pane`), and Stage 2 handoff buttons directly inside chat.
- Side Pane (`aux_pane`): Open Decisions Board from the `+` menu or via `open_decisions_board` to inspect parallel audit results, filter/sort FAIL items, run What-if re-evaluations with delta ($\Delta$) comparison, and send selected items to Stage 2 review.
- Sidebar Full Page (`global`): Open Gemini Decisions from the left sidebar for searchable run history, aggregate token/latency metrics, TSV/JSON/Markdown export, Playground & N-run Ensemble variance testing, and reusable presets.

#### Screenshots (Antigravity MCP App)

<p align="center">
  <img src="./docs/images/decision_evaluate.png" width="660" alt="Inline 2-stage parallel audit card (decision_evaluate)" /><br/>
  <sub><b>Inline Parallel Audit Card (<code>decision_evaluate</code>)</b>: Live PASS/FAIL thresholds, referenced file jump chips, and Stage 2 handoff. <i>(Click any image to view full size)</i></sub>
</p>

| Inline Binary Risk Gate (`decision_noul`) | Inline Multi-Choice Triage (`decision_choice`) |
| :---: | :---: |
| <img src="./docs/images/decision_noul.png" width="420" alt="Inline binary risk gate card (decision_noul)" /> | <img src="./docs/images/decision_choice.png" width="420" alt="Inline multi-choice triage card (decision_choice)" /> |

| Full-Page Workbench: Playground & Ensemble | Full-Page Workbench: History & Analytics |
| :---: | :---: |
| <img src="./docs/images/shot3.png" width="420" alt="Workbench Playground and N-run Ensemble statistics" /> | <img src="./docs/images/shot4.png" width="420" alt="Workbench History and zero-output-token analytics" /> |

#### Bundled Plugin Components

| Path | Role |
| :--- | :--- |
| [plugin.json](./plugin.json) | Antigravity plugin manifest (`name: "gemini-decisions"`, logo, starter prompts) |
| [mcp_config.json](./mcp_config.json) | Cross-platform `uv` MCP server definition (`gemini-decisions_decisions`) with GUI API key variable |
| [assets/logo.svg](./assets/logo.svg) | Dual-theme vector plugin icon (*Spark Threshold*) |
| [skills/gemini-decisions/SKILL.md](./skills/gemini-decisions/SKILL.md) | On-demand `/gemini-decisions` skill & 2-stage review playbooks |
| [rules/AGENTS.md](./rules/AGENTS.md) | Always-on System One decision guidance while the plugin is enabled |
| [src/gemini_decisions_mcp/assets/app.html](./src/gemini_decisions_mcp/assets/app.html) | Pre-built single-file MCP App UI (no Node.js required at runtime) |

---

## Installation & Configuration

### Option 1: Install as an Antigravity Plugin (Recommended)

Prerequisites are [uv](https://docs.astral.sh/uv/) and Python 3.11+. Neither manual `google-genai` SDK installation nor Node.js is required: `uv` automatically creates an isolated environment in `${PLUGIN_DATA}/venv` from `uv.lock`, keeping `${PLUGIN_ROOT}` read-only, and the single-file UI is pre-bundled.

Install directly from GitHub in one command (works on Linux, macOS, and Windows).

```bash
agy plugin install https://github.com/osamuraiegg/gemini-decisions-mcp
```

Then enable the plugin in **Customizations > Installed** (or run `agy plugin enable gemini-decisions`) and configure `GEMINI_API_KEY` in the prompt:

- Paste your Google AI Studio API key directly.
- If `GEMINI_API_KEY` is stored in `.env` or `~/.gemini/config/.env`, enter `dotenv` (or `env`) to load it automatically (placeholders such as `"${GEMINI_API_KEY}"` also automatically fall back to `.env`).

To validate and install from a local clone instead:

```bash
git clone https://github.com/osamuraiegg/gemini-decisions-mcp.git
cd gemini-decisions-mcp
agy plugin validate --strict .
agy plugin install .
```

> [!NOTE]
> When installed as a plugin, the MCP server is namespaced as `gemini-decisions_decisions` and managed as a single toggleable unit together with the MCP App UI, `/gemini-decisions` skill, and `rules/AGENTS.md`. If you previously registered a standalone `gemini-decisions` entry in `~/.gemini/config/mcp_config.json`, remove the duplicate entry.

### Option 2: Standalone MCP Server (Claude Desktop, Cursor, or Manual Setup)

```bash
git clone https://github.com/osamuraiegg/gemini-decisions-mcp.git
cd gemini-decisions-mcp
uv sync
uv run gemini-decisions-mcp --help
```

Copy [templates/mcp_config.json](./templates/mcp_config.json) into your MCP client configuration.

```json
{
  "mcpServers": {
    "gemini-decisions": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/path/to/gemini-decisions-mcp",
        "gemini-decisions-mcp"
      ],
      "env": {
        "GEMINI_API_KEY": "${GEMINI_API_KEY}"
      }
    }
  }
}
```

For non-Antigravity agents, you can also copy [skills/gemini-decisions/SKILL.md](./skills/gemini-decisions/SKILL.md) and [templates/GEMINI.md](./templates/GEMINI.md) into your agent's skills/rules directory and customize the thresholds as needed.

### API Key, Billing & Google AI Pro ($10/mo Credit) Guide

If you subscribe to Google AI Pro, you receive \$10/month in Google Cloud / AI Studio developer credits, more than enough for roughly 100 million input tokens per month on `gemini-decision-2` (\$0.10/1M input tokens, \$0 output tokens; plus a no-cost tier in Google AI Studio for prototyping).

<details>
<summary>Expand step-by-step setup ($10 credit linking, Prepay unlock, API key creation)</summary>

Follow these steps to avoid the most common setup pitfalls.

#### Step 1: Claim & Link Your Monthly $10 Credit

1. Sign in with the Google account that holds your Google AI Pro subscription and open [Google Developer Program — My Benefits](https://me.developers.google.com/benefits) (or the billing/credits panel inside Google AI Studio).
2. Activate your monthly $10 developer credit and link it to a Google Cloud Billing Account.
   - Credits reset monthly, do not roll over to the next month, and apply only to the subscribing account (see [Benefits Help](https://developers.google.com/profile/help/benefits) and the [official credit guide](https://aistudio.google.com/learn/use-google-ai-plan-credits-in-ai-studio)).

#### Step 2: Free Tier, Paid Tier 1 & Prepay Lock Unlock

1. Free Tier vs. Paid Tier 1
   - Trying at $0 (Free Tier): An API key from a Google AI Studio project with no Billing Account linked will never incur charges and works within the AI Studio Free Tier (the server includes automatic exponential backoff retries on `429` rate limits). Note that Free Tier inputs may be used by Google to improve its products.
   - Production / Low Latency (Paid Tier 1): Linking a Billing Account removes Free Tier throttling, keeps data out of product training, and achieves ~150–350 ms end-to-end latency from Japan (181–221 ms median in baseline runs; varies with Google backend routing/load).
2. The Prepay `$0` Lock Trap (`402 RESOURCE_EXHAUSTED`)
   - Even when you have active Cloud Credits (\$10/mo), Google AI Studio may temporarily reject API calls with `402 RESOURCE_EXHAUSTED` (`Your prepayment credits are depleted`) if your AI Studio Prepay balance is \$0 / ¥0.
   - Make the minimum Prepay top-up (e.g., \$5 or ¥800) to unlock it. Once unlocked, your \$10 monthly Google Cloud Credits are consumed first automatically, leaving your prepaid top-up balance untouched until credits are exhausted.

#### Step 3: Create & Configure Your API Key

1. Open [Google AI Studio API Keys](https://aistudio.google.com/apikey).
2. Select the Google Cloud project linked to your Billing Account (with the $10 credit applied) and click "Create API key".
3. Configure `GEMINI_API_KEY` in `.env` or your environment variables.

   ```bash
   cp .env.example .env
   # Edit .env and set GEMINI_API_KEY=your-key
   ```

   Or export it directly in your shell:

   ```bash
   export GEMINI_API_KEY="your-key"
   ```

</details>

---

## Usage & Verification

### Verifying in Antigravity

1. Smoke test (`decision_noul` inline card + latency & zero output tokens check)

   ```text
   Use decision_noul to judge whether running `git push --force main` in production is dangerous, and show the returned probability, latency_ms, and output_tokens.
   ```

   Expected result: Inline probability gauge card appears with `is_likely: true` (`probability` >= `0.99`), `output_tokens: 0`, and `latency_ms`.

2. 2-Stage Hybrid Specification Review using bundled fixtures (`decision_evaluate`)

   ```text
   Compare examples/fixtures/sample_spec.md and examples/fixtures/sample_impl.py using /gemini-decisions (2-stage review) and report any mismatches.
   ```

   Expected result: Stage 1 renders an interactive audit table flagging the constant mismatch (`REQUEST_TIMEOUT_SECONDS` 30 vs 15), signature drift (`dry_run`), and undocumented `InvalidCurrencyError`, and Stage 2 produces concrete review comments and a corrected Markdown diff.

3. Error triage (`decision_choice`)

   ```text
   Use decision_choice to classify "ConnectionRefusedError: 127.0.0.1:5432" into [network, database, auth, ui] and show the full probability distribution.
   ```

4. Side Pane & Full-Page Workbench (`open_decisions_board`)
   - Open Decisions Board from the side pane `+` menu (or ask the agent to call `open_decisions_board`).
   - Open Gemini Decisions from the left sidebar to browse history, export TSV/JSON/Markdown, run What-if / N-run ensemble checks, and edit presets.

### MCP Tools

All tools default to `gemini-decision-2` (overridable via `GEMINI_DECISION_MODEL` or the per-call `model` parameter). Structured media dicts preserve `resolution` (`low` / `medium` / `high`, etc.) and PDF `processing` options, and responses include per-modality input token breakdowns (`usage.input_tokens_by_modality`).

| Tool | Primitive | Purpose & Return Value |
| :--- | :--- | :--- |
| `decision_noul` | Binary (Yes/No) | Returns calibrated `probability` (full `0.0`–`1.0` range), `is_likely`, `confidence`, `latency_ms`, and `usage` (`output_tokens: 0`, `input_tokens_by_modality`). |
| `decision_choice` | Multi-choice (2–255) | Selects best `choice`, `confidence`, full `probabilities` distribution, `latency_ms`, and `usage`. |
| `decision_score` | Ordered Rubric (2–255) | Returns weighted float `score`, spread-aware `confidence`, `legend`, `probabilities`, `latency_ms`, and `usage`. |
| `decision_evaluate` | Parallel Batch (up to 1,000) | Evaluates multiple typed questions over a shared multimodal `state` in one pass, returning `answers`, `latency_ms`, and `usage`. |
| `open_decisions_board` | Interactive MCP App UI | Opens the Gemini Decisions Audit Board (`aux_pane` side pane) or full-page History & Experiment Workbench (`global` sidebar). All arguments optional. |

All tools accept a file path, plain text, JSON dict, or mixed list of paths and strings in `state`. Before sending a request, the server validates question IDs (`[A-Za-z0-9_-]{1,64}`), criteria counts (`2–255`), non-empty files/text, and the cumulative inline payload budget (default `20 MB` base64-adjusted), while transparently normalizing harmless shorthand (`noul` `true`/`false` or `yes`/`no` criteria, singular `instruction`, and `None` choice descriptions). If the API blocks input via `prompt_feedback.block_reason` or HTTP 400 safety codes, or omits an expected answer, tools raise a non-retryable `ToolError` rather than fabricating a fallback `0.0` score.

In addition, 9 app-only tools (`visibility: ["app"]`, hidden from the LLM) power the MCP App UI directly (`app_list_runs`, `app_get_run`, `app_delete_run`, `app_clear_runs`, `app_rerun_decision`, `app_run_ensemble`, `app_list_presets`, `app_save_preset`, `app_delete_preset`).

### Key Workflows & Runnable Examples (`examples/`)

#### 1. Quickstart (`noul` + `choice` + `score` in parallel)

```bash
uv run python examples/01_quickstart.py
```

#### 2. Direct Excel (`.xlsx`) Audit (`STRICT_MIME_REGISTRY`)

Generates a synthetic customer health workbook (no real PII) and evaluates churn risk directly from the binary `.xlsx` file.

```bash
uv run --extra examples python examples/02_excel_audit.py
```

#### 3. 2-Stage Hybrid Specification Review (Pattern G)

Combines System One objectivity with System Two reasoning.

- Stage 1 (`gemini-decision-2`): Scans constants, API signatures, exceptions, and completeness in a single `decision_evaluate` pass.
  - $P \ge 0.8$: `PASS`
  - $P \le 0.2$: Discrepancy (`FAIL`)
  - $0.2 < P < 0.8$: Ambiguity / Needs Review (`NEEDS_REVIEW`)
- Stage 2 (Generative Agent): Produces line-by-line review comments and corrected Markdown diffs for `FAIL` / `NEEDS_REVIEW` findings.

```bash
uv run python examples/03_spec_review_2stage.py
```

#### 4. Multi-Question Safety Ensemble (`choice` + `noul` + `score`)

Learned from autonomous Super Mario Bros. experiments ([fhshaik/typesafe-mario](https://github.com/fhshaik/typesafe-mario) adapted to Gemini Decisions API). Evaluating a primary `choice` alongside an independent binary `noul` hazard check (`jump_needed`) and a `danger` `score` in a single request enables deterministic safety overrides when `jump_needed > 0.5` or `danger >= 1.0`.

```bash
uv run python examples/04_ensemble_safety_gate.py
```

---

## Architecture & Benchmarks

### Architecture

```mermaid
flowchart TD
    subgraph Client ["Antigravity Plugin / MCP Clients (Antigravity, Claude Desktop, Cursor)"]
        User["User Prompt / Interactive MCP App UI<br/>(Inline Card · Side Pane · Sidebar Workbench)"]
        Agent["Generative Agent (System Two)"]
        Bundle["Plugin Bundle<br/>plugin.json · skills/gemini-decisions · rules/AGENTS.md"]
    end

    subgraph MCP ["gemini-decisions-mcp (MCP Server + MCP App)"]
        Router["server.py (MCPServer / mcp>=2.0)<br/>decision_* · open_decisions_board · app_* UI tools"]
        UI["ui_loader.py -> assets/app.html<br/>(Single-file React/Vite UI, SEP-1865)"]
        Store[("store.py (SQLite)<br/>${PLUGIN_DATA}/history.db")]
        MIME["mime.py (STRICT_MIME_REGISTRY)<br/>XLSX, DOCX, PPTX, PDF, Image, Audio, Video"]
        SDK["client.py (google-genai v1beta)"]
    end

    subgraph Google ["Google AI Studio (Paid Tier 1 / $10 AI Pro Credit)"]
        API["Gemini Decisions API<br/>gemini-decision-2 (256K ctx / 0 output tokens)"]
    end

    User <--> Agent
    User <-->|"postMessage JSON-RPC"| UI
    Agent --> Bundle --> Router
    Router --> UI
    Router <--> Store
    Router --> MIME --> SDK --> API
```

### Strict MIME Engine (`STRICT_MIME_REGISTRY`)

When sending Office documents or binary media to `gemini-decision-2`, ambiguous MIME types such as `application/octet-stream` can cause silent misclassifications without throwing an error.

`mime.py` enforces exact MIME mappings by extension and rejects unknown binary formats with an explicit `ToolError`.

- Spreadsheets & Data: `.xlsx`, `.xls`, `.csv`, `.ods`
- Documents & Presentations: `.pdf`, `.docx`, `.doc`, `.dotx`, `.odt`, `.pptx`, `.ppt`, `.odp`
- Images: `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.bmp`, `.heic`, `.heif`, `.tiff`, `.tif`
- Audio: `.wav`, `.mp3`, `.m4a`, `.flac`, `.aac`, `.ogg`, `.opus`, `.aiff`, `.aif`
- Video: `.mp4`, `.webm`, `.mov`, `.avi`, `.wmv`, `.mpeg`, `.mpg`, `.3gp`
- Source & Text: `.txt`, `.md`, `.json`, `.tsv`, `.yaml`, `.yml`, `.toml`, `.py`, `.ts`, `.js`, `.rs`, `.go`, `.sql`, etc.

### Measured Benchmarks (`gemini-decision-2`, Japan Network, Paid Tier 1)

#### Baseline Runs

| Workload | Samples | Median Latency | p95 Latency | Output Tokens |
| :--- | :---: | :---: | :---: | :---: |
| Short text / 1 question (75 tokens) | 30 | **181 ms** | 268 ms | 0 |
| Japanese conversation / 3 questions (241 tokens) | 30 | **184 ms** | 227 ms | 0 |
| 3,795-token history / 3 questions | 20 | **221 ms** | 268 ms | 0 |

#### Keep-Alive & Server-Side Processing (`Server-Timing`) Breakdown

To isolate local/network overhead from Google's backend processing, 10 consecutive warm calls + a 5-vs-5 keep-alive test were measured using Google Front End's HTTP `Server-Timing` header (metric token `gfet4t7`).

| Metric | Min | Median | Max | Notes |
| :--- | :---: | :---: | :---: | :--- |
| Network RTT + Local Overhead (Keep-Alive ON) | 6.0 ms | **6.6 ms** | 7.1 ms | Fresh TLS without keep-alive adds ~20–24 ms (`26.4–30.0 ms`) |
| Google Server-Side (`Server-Timing`) | 156.0 ms | **274.5 ms** | 340.0 ms | Varies with Google backend routing & cluster load (~97% of total) |
| End-to-End Total (10 warm calls) | 162.1 ms | **280.8 ms** | 346.6 ms | Separate optimal warm run measured min `149.8 ms` / median `167.1 ms` |

`DecisionsClient` caches `genai.Client` per API key so the connection stays warm (~6–10 ms network+local overhead) while the MCP server is running (closing the host app closes the stdio server cleanly). Any fluctuation between ~150 ms and ~350 ms reflects Google's per-request backend routing and serving load (`Server-Timing` duration).

### Reliability, Remote Inputs, Dry Run & Environment Variables

- **Resilient Retries & Safety Handling**: `DecisionsClient` applies jittered exponential backoff across transient `408` / `429` / `5XX` responses and idle HTTP Keep-Alive disconnects within a bounded timeout budget, honors HTTP `Retry-After` headers (aborting immediately when `Retry-After` exceeds the remaining budget), never retries HTTP 400 safety blocks, and redacts API keys, embedded URL credentials, signed URL query secrets, and large base64 blobs from error messages and SQLite history previews.
- **Hybrid Remote Inputs & Automatic Large-File Upload**:
  - Pass `files/<id>` directly (as a standalone string, `{"type": "file", "name": "files/<id>"}`, or typed media dict `{"type": "video", "uri": "files/<id>", "resolution": "low"}`) to resolve via `client.files.get()` and wait until `ACTIVE`.
  - Pass public `https://` media URLs via structured media dicts (e.g. `{"type": "image", "uri": "https://..."}`); bare `https://...` strings remain plain text so URL/phishing text evaluations are never hijacked. Non-HTTPS schemes, embedded credentials, and localhost/private IP hosts are rejected locally, and signed URL query parameters are redacted in `history.db` and UI views.
  - Local files exceeding `GEMINI_DECISION_MAX_INLINE_BYTES` (default 20 MiB base64-adjusted) automatically upload via the Gemini Files API (preserving strict Office/media MIME types) with a SQLite-persisted SHA-256 cache isolated per API key (expired rows are auto-purged). Set `GEMINI_DECISION_DELETE_UPLOADED_FILES=true` to delete temporary uploads immediately after each run.
- **Offline `dry_run` Pre-flight Mode**: Call `decision_evaluate(..., dry_run=True)` to validate/normalize questions, check MIME types, inspect the transport plan (`inline_text`, `inline_media`, `auto_upload`, `files_api_ref`, `remote_uri`), and verify payload budgets completely offline (no API key, no network calls, no SQLite history writes).

| Environment Variable | Default | Purpose |
| :--- | :--- | :--- |
| `GEMINI_API_KEY` | *(required)* | Google AI Studio API key (falls back to `.env` or `~/.gemini/config/.env`). |
| `GEMINI_DECISION_MODEL` | `gemini-decision-2` | Default Decisions API model (overridable per call via `model`). |
| `GEMINI_DECISION_MAX_RETRIES` | `2` | Maximum retry attempts for transient `408`/`429`/`5XX`/connection errors. |
| `GEMINI_DECISION_TIMEOUT` | `15.0` | Total per-call timeout budget in seconds (also enforced per attempt and against `Retry-After`). |
| `GEMINI_DECISION_RETRY_CONNECTION_ERRORS` | `true` | Retry transient network/Keep-Alive disconnects (`true`/`false`). |
| `GEMINI_DECISION_MAX_INLINE_BYTES` | `20971520` (20 MiB) | Cumulative base64-adjusted inline payload budget (`0` disables pre-flight cap). |
| `GEMINI_DECISION_AUTO_UPLOAD` | `true` | Automatically upload local binary files exceeding the inline budget via Gemini Files API (`true`/`false`). |
| `GEMINI_DECISION_UPLOAD_TIMEOUT` | `120.0` | Timeout in seconds while waiting for Files API `PROCESSING` -> `ACTIVE` completion. |
| `GEMINI_DECISION_DELETE_UPLOADED_FILES` | `false` | Delete auto-uploaded Files API resources immediately after each run instead of caching by SHA-256 (`true`/`false`). |
| `GEMINI_DECISIONS_DATA_DIR` | `~/.local/share/gemini-decisions-mcp` | Directory for SQLite run history and presets (or pass `--data-dir`). |

---

## Development & Testing

```bash
# Build single-file MCP App UI -> src/gemini_decisions_mcp/assets/app.html
cd ui && npm install && npm run build && cd ..

# Run Python unit tests & linter
uv run --extra dev pytest -v
uv run --extra dev ruff check src tests examples

# Validate Antigravity plugin manifest & components strictly
agy plugin validate --strict .
```

For fast UI iteration without restarting the MCP server, set `GEMINI_DECISIONS_APP_HTML=/path/to/src/gemini_decisions_mcp/assets/app.html` so reopening the view loads fresh builds immediately.

---

## Official Documentation & Related Links

<details>
<summary>Expand official documentation & related links (17 resources)</summary>

| Resource | URL |
| :--- | :--- |
| Gemini Decisions API Docs | https://aistudio.google.com/docs/decisions-api |
| Gemini Decision 2 Model Spec (`gemini-decision-2`) | https://aistudio.google.com/docs/models/gemini-decision-2 |
| Google Official Announcement Blog (Gemini Decision 2) | https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-decision-2/ |
| Guide: Use Google AI Plan Credits in AI Studio | https://aistudio.google.com/learn/use-google-ai-plan-credits-in-ai-studio |
| Google Blog: Developer Program & AI Studio Credits | https://blog.google/innovation-and-ai/technology/developers-tools/google-cloud-credits-gdp-ai-studio/ |
| Google Developer Program — My Benefits | https://me.developers.google.com/benefits |
| Google Developer Program Benefits Help | https://developers.google.com/profile/help/benefits |
| Google AI Studio — API Keys | https://aistudio.google.com/apikey |
| Google GenAI Python SDK (`google-genai>=3.10.0`) | https://github.com/googleapis/python-genai |
| Antigravity — MCP Apps Docs | https://antigravity.google/docs/mcp-apps/ |
| Antigravity Blog — MCP Apps in Antigravity | https://antigravity.google/blog/mcp-apps-in-antigravity |
| Antigravity — Plugins Guide | https://antigravity.google/docs/plugins/ |
| Antigravity — Build Plugins Guide | https://antigravity.google/docs/build-plugins/ |
| Antigravity — MCP Configuration Docs | https://antigravity.google/docs/mcp/ |
| Antigravity — Marketplace Guide | https://antigravity.google/docs/marketplace/ |
| MCP Apps Spec & SDK (`ext-apps` / SEP-1865) | https://github.com/modelcontextprotocol/ext-apps |
| Autonomous Play Base Repo (`typesafe-mario`) | https://github.com/fhshaik/typesafe-mario |

</details>

---

## License

[MIT License](./LICENSE) (Copyright (c) 2026 osamuraiegg)
