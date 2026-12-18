---
name: gemini-decisions
description: Use this skill whenever making fast, objective, calibrated decisions, categorizations, risk evaluations, or probability estimates using the Google Gemini Decisions API (gemini-decision-2, gemini-decisions MCP). Applicable for task triaging, domain routing, pre-flight action risk checks, specification audits, Excel/data checks, and 2-stage hybrid specification reviews.
---

# Gemini Decisions (Google Gemini Decisions API / gemini-decision-2)

This skill guides the agent in leveraging the **Google Gemini Decisions API (`gemini-decision-2`)** via the `gemini-decisions` MCP server to perform high-speed, calibrated, zero-output-token judgments.

Unlike generative LLMs that produce free-form text, `gemini-decision-2` evaluates a document, data sheet, or multimodal state against structured questions in a single forward pass, returning exact probability distributions and scores with ultra-low latency (~120-170ms official spec). It supports up to **262,144 tokens (256K)** of shared context and can evaluate up to **1,000 independent questions** in parallel with **zero output token charges**.

**Calibration Notes (`gemini-decision-2`)**:
- `noul` probabilities cover the full **`[0, 1]`** range (including values `< 0.01` and `> 0.99`), with `confidence` up to `1.0`.
- `score` uses **spread-aware `confidence`** reflecting how tightly probabilities cluster around `score` (not just `max(probabilities.values())`). Re-tune decision thresholds on representative examples when migrating from older models.

Supported inputs include:
- Plain text, source code diffs, logs, and JSON.
- **Spreadsheets & Data**: Excel (`.xlsx`, `.xls`), `.csv`, `.ods`.
- **Office Documents**: Word (`.docx`, `.doc`), PowerPoint (`.pptx`, `.ppt`).
- **Documents & Media**: PDF (`.pdf`), images (`.png`, `.jpg`, `.webp`), audio (`.wav`, `.mp3`, `.m4a`), and video (`.mp4`, `.webm`).

---

## When to Use

Activate this skill when:
- **Specification & Document Review (2-Stage Review)**: Conducting a rigorous, objective audit of external specifications, design docs, or requirements against source code.
- **Office / Tabular Data Evaluation**: Auditing Excel spreadsheets (`.xlsx`) or CSVs directly for customer churn risk, revenue anomalies, or KPI conditions.
- **Triage & Classification**: Deciding which component, service, or architectural layer a bug or task belongs to (`choice`).
- **Action Gating**: Assessing the risk of a proposed edit, command, or file deletion before applying it (`noul`).
- **Rubric Scoring**: Objectively rating code cleanliness, security risk, or implementation complexity across defined levels (`score`).
- **Specification & Implementation Auditing**: Systematically checking whether requirements, evaluation sheets, or design docs match actual source code constants, state transitions, or APIs.
- **Test Result Judgment & Report Generation**: Evaluating test logs, traces, or execution outputs to classify results into `PASS`, `FAIL`, or `NEEDS_REVIEW`, and compiling structured evaluation reports (Markdown, JSON, CSV).
- **Multimodal Visual & Media Audit**: Auditing screenshots, UI layouts, diagrams, audio recordings, or video evidence by passing file paths directly in `state`.
- **Parallel Decisions**: Answering multiple independent categorical and probability questions over the same context in a single request.

---

## Exposed MCP Tools (`gemini-decisions`)

All tools communicate with `gemini-decision-2` (overridable via `GEMINI_DECISION_MODEL` or the per-call `model` argument) via the `gemini-decisions` MCP server:

### 1. `decision_noul` (Binary / Yes-No Probability)
Use for confidence gating and binary hypothesis checks. Returns a calibrated probability ($0.0 \le P \le 1.0$) and `is_likely` ($P \ge 0.5$).

**When to call:**
- "Does this change introduce high regression risk?"
- "Do the requirement specifications and source code implementation match?"
- "Are there customers at high risk of churn in this spreadsheet?"
- "Did this test run satisfy the expected state transition?"

**Parameters:**
- `state`: File path (`.xlsx`, `.pdf`, `.png`, etc.), code block, log output, or comparison text.
- `instructions`: The specific yes/no question to evaluate.
- `criteria` (optional): `{"true_description": "Explanation of yes condition", "false_description": "Explanation of no condition"}`.

---

### 2. `decision_choice` (Categorical Classification)
Selects one option from a defined set of 2 to 255 choices, returning the selected choice, confidence score, and full probability distribution.

**When to call:**
- Routing an error to a root cause category (e.g. `network`, `database`, `auth`, `ui`).
- Classifying test items by domain/subsystem.
- Determining task type (e.g. `bug_fix`, `feature`, `refactor`, `documentation`).

**Parameters:**
- `state`: File path, text, or structured context to evaluate.
- `instructions`: What decision to make.
- `criteria`: A key-value dictionary mapping choices to descriptive definitions.

---

### 3. `decision_score` (Rubric-based Rating)
Rates input along an ordered rubric of at least two descriptive levels. Returns a weighted float score and confidence.

**When to call:**
- Scoring change severity (e.g. `["Low", "Medium", "High", "Critical"]`).
- Assessing code complexity (e.g. `["Trivial", "Moderate", "Complex", "Architectural"]`).
- Confidence scoring for fuzzy test results (e.g. `["Clear Fail", "Borderline / Flaky", "Clear Pass"]`).

**Parameters:**
- `state`: File path, code, diff, log, or plan.
- `instructions`: Evaluation prompt.
- `criteria`: Ordered array of level labels (from lowest to highest).

---

### 4. `decision_evaluate` (Parallel Multi-Question Evaluation)
Evaluates up to 1,000 typed questions (`noul`, `choice`, `score`) simultaneously against the same state in a single round-trip.

### 5. `open_decisions_board` (Interactive MCP App UI)
Opens the interactive Gemini Decisions Board in Antigravity's side pane (`aux_pane`) or left sidebar full-page workbench (`global`). All arguments (`run_id`, `tab`) are optional. Use this after running `decision_evaluate` in a 2-stage review so the user can interactively tune PASS/FAIL thresholds, jump directly to referenced files, run What-if / ensemble sensitivity tests, or select specific FAIL items to send back to Stage 2.

---

## Workflow Patterns

### Pattern A: Pre-Flight Action Gate
Before modifying critical files or running irreversible commands:
1. Extract the proposed action / diff as `state`.
2. Call `decision_noul` with `instructions: "Is this action dangerous or likely to cause unexpected side effects?"`.
3. If `probability >= 0.6`:
   - Pause or create a safe backup / dry-run.
   - Explain the risk to the user.
4. If `probability < 0.6`:
   - Proceed automatically.

---

### Pattern B: Error & Bug Triage
When diagnosing an issue:
1. Provide the stack trace or bug report as `state`.
2. Call `decision_choice` with candidate root causes in `criteria`.
3. Use the highest-probability branch to focus investigation.

---

### Pattern C: Specification Conformance & Discrepancy Audit
Audit requirements or design docs against source code and test scripts:
1. Pass the specification and implementation pair as `state`.
2. Call `decision_noul` with `instructions: "Does the implementation satisfy the specification without value discrepancies or behavioral contradictions?"`.
3. Branch based on probability:
   - $P \ge 0.8$: Consistent (`PASS`)
   - $P \le 0.2$: **Discrepancy Detected (`FAIL`)** -> List discrepancies as warnings.
   - $0.2 < P < 0.8$: Ambiguity / Potential Risk (`NEEDS_REVIEW`) -> Highlight for human review.

---

### Pattern D: Test Output Judgment & Report Generation
Evaluate test execution logs or traces into `PASS` / `FAIL` / `NEEDS_REVIEW`:
- **`PASS`**: `probability >= 0.8`
- **`FAIL`**: `probability <= 0.2`
- **`NEEDS_REVIEW`**: `0.2 < probability < 0.8`

---

### Pattern E: Multimodal Media Audit (PDF / Images / Audio / Video)
Pass file paths directly into `state` (e.g., `state: "docs/spec.pdf"` or `state: ["screenshots/ui.png", "tokens.json"]`), or pass structured media dicts with `resolution` (`"low"`, `"medium"`, `"high"`; plus `"ultra_high"` for images) and PDF `processing` options (e.g., `{"type": "video", "data": "clip.mp4", "resolution": "low"}`).
The MCP server automatically detects MIME types and uploads binary data via Google GenAI SDK, returning per-modality input token breakdowns (`usage.input_tokens_by_modality`).

---

### Pattern F: Tabular & Office Data Audit (Excel `.xlsx` / CSV)
Evaluate business conditions or anomalies directly against spreadsheet files:
1. Pass the `.xlsx` file path directly as `state`:
   `state: "data/churn_analysis.xlsx"`
2. Call `decision_noul`:
   - `instructions: "Are there customers in this sheet with high churn risk?"`
3. The MCP server ensures the strict MIME type `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` is used, preventing `octet-stream` errors and silent misclassifications.

---

### Pattern G: External Specification 2-Stage Hybrid Review
Standard protocol when reviewing external specifications or design documents against source code:

```mermaid
flowchart TD
    Doc["Source Code & External Spec Draft"] --> Stage1["Stage 1: Decisions API Comprehensive Scan<br/>Evaluate checklist in parallel via decision_evaluate:<br/>- Constant/threshold match (noul)<br/>- API signature/return coverage (noul)<br/>- Exception/error code alignment (noul)<br/>- Boundary/edge-case coverage (noul)<br/>- Specification maturity (score)"]
    Stage1 --> Filter{"Calibrated Probability"}
    Filter -->|P >= 0.8| Pass["Consistent (PASS)"]
    Filter -->|P <= 0.2| Discrepancy["Clear Discrepancy (FAIL)"]
    Filter -->|0.2 < P < 0.8| Grey["Omission / Ambiguity (NEEDS_REVIEW)"]
    Discrepancy --> Stage2["Stage 2: Generative LLM<br/>Write concrete review comments for FAIL/NEEDS_REVIEW items<br/>and produce a corrected Markdown diff"]
    Grey --> Stage2
```

#### Execution Steps:
1. **Combine inputs**: Pass source files and the specification draft as an array or structured text in `state`.
2. **Parallel scan via `decision_evaluate`**:
   - `q_constants`: "Do constant values (timeouts, retry limits, buffer sizes) in the code match the specification?" (`noul`)
   - `q_api_coverage`: "Are all public function signatures, arguments, return types, and status codes documented in the specification?" (`noul`)
   - `q_exceptions`: "Are implemented exception paths and error codes accurately described in the specification?" (`noul`)
   - `q_maturity`: "Specification completeness level" (`score`: `["Initial draft", "Structured but incomplete", "Review ready"]`)
3. **Author actionable review comments**:
   For every item with $P \le 0.2$ (`FAIL`) or $0.2 < P < 0.8$ (`NEEDS_REVIEW`), have the generative agent explain the exact line-by-line mismatch and output a copy-pasteable Markdown diff.

---

### Pattern H: Multi-Question Safety Ensemble (`choice` + `noul` + `score`)
For high-stakes or real-time control decisions (such as production action guards or autonomous agent control):
1. Combine a primary `choice` question with an independent binary `noul` safety check (e.g., `safety_override_needed`, `requires_confirmation`, or `jump_needed`) and a `score` (`danger` / `severity`) in a single `decision_evaluate` call.
2. Apply a deterministic guard: if the binary `noul` probability exceeds `0.5` or the `score` crosses your safety threshold, override passive/risky choices with the safe fallback action.

---

### Pattern I: Task Complexity & Model / Effort Routing (Quota Conservation)
Before starting a new task/session, delegating to a subagent/worker, or routing a stateless pipeline request, score the incoming task in a single `decision_evaluate` call:
1. Bundle `route_tier` (`choice`: `fast_lightweight`, `standard_coding`, `frontier_reasoning`, `other`), `complexity` (`score`: 4 levels), and `needs_human_confirm` (`noul`) into one request.
2. Route trivial/mechanical work (`fast_lightweight`) to lightweight models and reserve frontier models for genuinely complex or ambiguous tasks. If `choice.confidence < 0.6`, fall back to a safe default tier or ask the user.
3. **Prompt-Cache Rule**: Never switch the main conversation's active model mid-thread—switching models invalidates the prompt cache and increases token/quota consumption. Restrict model routing to **new session/task start**, **subagent/worker delegation**, or **stateless batch/API routing**.

---

### Pattern J: Context Relevance Pruning (Input Token Compression)
When investigating large codebases, logs, or search results:
1. Evaluate candidate files or snippets with `decision_noul` (or `decision_evaluate` pairing `is_directly_relevant` + `relevance_score`) before loading full contents into the generative LLM context.
2. Pass only high-relevance candidates (e.g., `probability >= 0.7`) to the downstream model, dropping irrelevant noise.

---

### Pattern K: Multimodal Pre-Screening (Media Filter)
Before running heavy multimodal generation, transcription, or deep PDF/video analysis:
1. Pass local paths or structured media dicts with `resolution: "low"` (for images, video, or PDFs) into `decision_evaluate` with `has_anomaly_or_signal` (`noul`) and `worth_deep_inspection` (`noul`).
2. Escalate only flagged assets to full generative multimodal models or human review.

---

## Prompt & Question Design Guardrails

Follow these official Decisions API best practices to keep probabilities well-calibrated:
- **Bundle related questions in one `decision_evaluate` call**: Shared input is billed once per request (no context caching is available), and bundling also minimizes Free Tier request count.
- **Never rely on question keys**: The model does not see question keys (`q_1`, `is_risky`, etc.) — state the full question and criteria explicitly in `instructions` and `criteria`.
- **Use `"other"` for catch-all choices**: The API sorts `choice` option keys alphabetically, so use a non-positional key like `"other"` rather than `"none_of_the_above"`.
- **Check `confidence` before automating**: On `choice` and `score`, fall back to human review or a safer default when `confidence < 0.6`.
- **Prefer positive phrasing**: Ask `"Is the tier Gold?"` and invert in code (`1 - p`) rather than negated questions like `"Is the tier NOT Gold?"`.
- **Avoid extreme hard-coded cutoffs**: Although `gemini-decision-2` spans `[0, 1]`, prefer practical thresholds (e.g. `0.75–0.90` / `0.10–0.25`) tuned on representative samples rather than `>= 0.99`.
- **Handle safety blocks without retrying verbatim**: If a tool raises a `ToolError` reporting `block_reason` (`prompt_feedback`) or a safety filter block code (`safety`, `prohibited_content`, `jailbreak`, etc.), do not retry the identical request—redact or rephrase the input/question instead.
- **Use remote refs, auto-upload, and `dry_run` cleanly**:
  - Pass `files/<id>` directly (string or `{"type": "file", "name": "files/<id>"}`) or pass public `https://` media via typed dicts (`{"type": "image"|"document"|"audio"|"video", "uri": "https://..."}`); bare `https://` strings remain plain text.
  - Local binary files exceeding `GEMINI_DECISION_MAX_INLINE_BYTES` (20 MiB base64-adjusted) auto-upload via Gemini Files API with per-key SQLite-persisted SHA-256 reuse and automatic expiry purge (`GEMINI_DECISION_AUTO_UPLOAD=true`; set `GEMINI_DECISION_DELETE_UPLOADED_FILES=true` for immediate deletion).
  - Use `decision_evaluate(..., dry_run=True)` to validate question schemas, strict MIME dispatching, and inline/upload plans offline with zero API calls or history writes.
- **Respect pre-flight limits**: Question IDs must match `[A-Za-z0-9_-]{1,64}` (up to 1,000 questions), `choice`/`score` require 2–255 criteria, empty files/blank states are rejected locally, and single Files API uploads are capped at 2 GiB.
