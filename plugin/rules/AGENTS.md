# System One (Google Gemini Decisions API / gemini-decision-1) Decision Guidance

The `gemini-decisions` plugin provides a high-speed, calibrated System One decision engine via the `gemini-decisions_decisions` MCP server powered by Google's `gemini-decision-1` model (supporting up to 256K tokens, zero output tokens, full multimodal input including Excel `.xlsx`, Word `.docx`, PowerPoint `.pptx`, PDF, images, audio, and video, plus an interactive MCP App UI).

Whenever you need fast, calibrated, objective decisions rather than generative text output, utilize the `gemini-decisions` tools (`decision_noul` / `jev_noul`, `decision_choice` / `jev_choice`, `decision_score` / `jev_score`, `decision_evaluate` / `jev_evaluate`, and `open_decisions_board`):

1. **Risk Gating (Action Check)**: Before executing potentially destructive shell commands, heavy refactorings, or migrations, evaluate the risk using `decision_noul` or the `system-one-decision` skill.
2. **Task Triaging & Routing**: When faced with complex bug reports, logs, or ambiguous multi-step tasks, classify the issue domain or choose the strategy using `decision_choice`.
3. **Objective Quality Scoring**: When evaluating code quality, security impact, or plan feasibility, score it against an explicit rubric using `decision_score`.
4. **Specification & Document Review (2-Stage Hybrid Review)**: When asked to review external specifications or design documents against source code, execute a 2-stage review:
   - **Stage 1**: Run `decision_evaluate` across a comprehensive checklist (constants match, API coverage, state transitions, exception handling, boundary conditions) to objectively flag discrepancies. Optionally call `open_decisions_board` to let the user inspect and filter items in the side pane.
   - **Stage 2**: Formulate concrete, detailed review comments and generate corrected Markdown diffs for any identified discrepancies.
5. **Office & Tabular Data Audit**: When auditing spreadsheets (`.xlsx`) or data files, pass file paths directly to `decision_noul` or `decision_choice` (strict MIME typing is handled automatically).
6. **Specification & Implementation Auditing**: Systematically check requirements or evaluation sheets against source code to catch discrepancies (constant mismatches, missing transition conditions, state drift).
7. **Test Result Verification & Report Generation**: Evaluate test execution logs, topic outputs, or run evidence using `decision_noul` or `decision_score` to determine PASS / FAIL / Needs-Review (NT), compiling results into structured reports (TSV, JSON, Markdown).
8. **Refer to the `system-one-decision` skill** for detailed workflows, schemas, threshold guidelines, and MCP App board usage.
