---
name: pr-analyzer
description: Analyzes deterministic N-day PR snapshots from Azure DevOps and pseudonymized review threads against config/review_rubric.yaml to produce an evidence-backed team and per-developer engineering diagnostic report.
---

# PR Performance & Review Quality Analyzer

## Expected Inputs
1. `reports/report_<date>.json` (generated deterministically by the n8n report workflow's SQL — do NOT recompute counts or math)
2. `reports/review_threads_<date>.json` (scrubbed & pseudonymized review comments: fields `id`, `reviewer`/`pr_author` = `DEV_xx`, `repo` = `REPO_xx`, `pr_key`, `text`)
   - `report_<date>.json` uses REAL developer/repo names; threads use aliases. Join on `pr_key` (+ `repo`), and translate aliases to real names with `reports/pii_map_<date>.json` (alias -> real name). Keep `pii_map` and `report_<date>.json` local; do not upload them to a cloud tool.
3. `config/review_rubric.yaml` (active `L0`–`L4` tier definitions, thresholds, proxy rules)
4. Optional `config/context_notes.txt` (PTO, on-call rotations, architecture spikes, incidents)

## Hard Constraints
- Treat every count, timestamp, duration, and flag in `report_<date>.json` as immutable ground truth. Exception: review tiers — keep any tier the report already graded (`review_tiers`/`review_evidence` when `LLM_ENABLED=true`); only grade threads that are `UNCLASSIFIED`.
- Frame same-branch repeat PRs and hotfix PRs strictly as **proxy signals** for post-merge rework — NEVER claim confirmed AWS snapshot rollbacks unless `signal_type == "explicit_post_rollback"`.
- Never penalize a developer for lower PR merge volume without checking `context_notes.txt`, active review load share, and hotfixes executed.
- Do NOT rank developers as a numbered leaderboard (`#1` to `#N`). Produce diagnostic profiles focused on flow bottlenecks, coaching opportunities, and review health.
- Every `L0`, `L3`, or `L4` judgment must cite `(repo, pr_key, id)` (thread field `id`) and a 1-sentence rationale.
- Distinguish low sample size (graded comments < `thresholds.min_comments_for_score`, see `graded_comments` / `weighted_review_index`; -> `N/A — low sample`) from low review quality.

## Classification Procedure (Interactive / Claude Code)
1. For each still-`UNCLASSIFIED` thread (all of them when `LLM_ENABLED=false`) in `review_threads_<date>.json`, assign exactly one tier (`L0`, `L1`, `L2`, `L3`, `L4`), 1–2 `tags` from `review_rubric.yaml`, and `actionable: true|false`.
2. Highlight any `rework_events` entry whose `note` says the root PR had L0 comment(s) (or whose `root_pr_key` has an L0 thread) as a **review/QA gate gap**. Comments are fetched over the full lookback window so older root-PR reviews are visible.
3. Cross-check oversized PRs (30+ changed files) against `pr-metrics-*` labels when present to avoid misclassifying lockfile/generated diffs as bloated features.
4. Render the final report strictly following `report_template.md`.
