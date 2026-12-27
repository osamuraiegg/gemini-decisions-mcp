# Gemini Decisions (`gemini-decision-2`)

Use `gemini-decisions_decisions` MCP tools (`decision_noul`, `decision_choice`, `decision_score`, `decision_evaluate`, `open_decisions_board`) when fast, calibrated decisions beat generative prose:

- **Risk check / pass-fail / file audit**: `decision_noul` (destructive actions, logs, `.xlsx`/`.pdf`/images)
- **Triage & routing**: `decision_choice` (bug domains, strategy selection)
- **Quality / feasibility scoring**: `decision_score` (explicit rubric)
- **Spec / code review (2-stage)**: `decision_evaluate` checklist (+ optional `open_decisions_board`), then write concrete diffs for flagged items

Read the `gemini-decisions` skill for schemas, thresholds, and full workflows.
