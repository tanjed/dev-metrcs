# n8n PR Review Report — Design

> **Superseded 2026-12-23:** DevLake was removed. Data now comes from the `azure-sync` service (see `2026-12-23-direct-azure-sync-design.md`). Kept as design history.

Date: 2026-12-22. Status: draft for approval.

## Intent and why
Replace the Python + shell reporting pipeline (`scripts/report_and_post.py`, `run_daily.sh`, `cron/`) with **n8n workflows**, so the user maintains **no application code**: only workflow JSON, SQL inside MySQL nodes, and prompts (`skills/pr-analyzer/SKILL.md`, `config/review_rubric.yaml`). Every 15 days the pipeline syncs DevLake, measures PR flow, has an LLM judge **review effectiveness** on each PR's comments, and posts a report to Microsoft Teams (other channels later).

## Goals
- No Python/shell application code to maintain. Deletes: `report_and_post.py`, `run_daily.sh`, `check_schema.py`, `tests/`, venv, `cron/cloudflare-worker.js`. Allowed (user decision): at most ~3 short JavaScript Code nodes (~60 lines total) for glue only: per-developer grade totals/weighted index/low-sample check, gate-gap join, card chunking (<=27 KB) + alias un-masking. Everything else is built-in nodes, expressions, SQL, prompts.
- Deterministic numbers come from SQL only. The LLM never counts or does date math.
- LLM judges per-PR review threads following `SKILL.md` + rubric; output is **schema-validated structured JSON**.
- Switch LLM between **Groq** and **Claude (Anthropic)** by changing one setting.
- Runs on macOS (dev) and Linux (InstaBox) from the same repo; one more compose service.
- Skill/rubric edits change behavior with no redeploy of code.

## Non-goals
- Not rebuilding DevLake collection/Grafana dashboards (unchanged).
- Not a leaderboard / ranking of developers (kept from SKILL).
- No Python analyzer service (explicitly rejected: user does not want to maintain code).
- No automated test suite for the logic (accepted loss; verification is running on real data and reading output).

## Anti-goals
- Real developer names, emails, code, or URLs reaching a cloud LLM.
- LLM-generated metrics presented as fact.
- Double-posting the same report to Teams on retry.

## Constraints
- DevLake data in MySQL 8 (`lake` db), reachable from n8n container at `mysql:3306`.
- Teams delivery via Workflows webhook URL (HTTP Request node); URL contains `&`, stored as n8n credential/variable, never in git.
- No PAT yet: DevLake sync cannot be tested; the rest must be testable with existing/sample DB data.
- Production is mostly on the InstaBox VM, which idles/pauses, so n8n's Schedule Trigger alone is not enough. Decision: keep an external cron (cron-job.org) that wakes the VM via the InstaBox exec API running one line: `cd /data/devlake && docker compose up -d && curl -fsS -X POST http://127.0.0.1:5678/webhook/pr-report`. n8n stays bound to 127.0.0.1 (the curl runs on the VM). `cron/cron-job-org-setup.md` is kept and updated; the Cloudflare worker is dropped. On a Mac the Schedule Trigger alone is used.
- Volume (user estimate): ~10 PRs/day, i.e. ~150 PRs and their review threads per 15-day window. One LLM call per PR is fine; Groq free tier is workable with a Wait node between calls, Claude has no practical limit.
- Secrets (`N8N_ENCRYPTION_KEY`, LLM keys, Teams URL) live in `.env`/n8n credentials; `.env.example` documents them.

## Approaches considered
- **A. n8n + small Python analyzer container.** Least rewrite risk, tests keep working. Rejected: user does not want to maintain code.
- **B. All in n8n (chosen).** SQL for metrics, LLM for judgment, n8n for orchestration/posting. Trade-off: no unit tests, workflow JSON diffs are noisy, rework/hotfix SQL must be verified by eye.
- **C. Grafana alerting only.** Rejected: no 15-day schedule semantics, no LLM.
- Considered other free orchestrators (Activepieces, Node-RED, Windmill); n8n chosen for Teams/AI/Groq/Anthropic nodes. User wanted to explore n8n.

## Design
### Infra
- Add `n8n` service (image `n8nio/n8n`, pinned tag, arm64 ok) to `docker-compose.yml`; port `127.0.0.1:5678`; volume `${DEVLAKE_DATA_DIR}/n8n`; env `N8N_ENCRYPTION_KEY`, `GENERIC_TIMEZONE=Asia/Dhaka`, basic auth/owner account; joins the compose network so it reaches `mysql` and `devlake:8080`.
- Repo mounts `./skills` and `./config` read-only into n8n so prompts load from the files the user edits (Read Binary File / Execute-free file read node). Workflow JSON exported to `n8n/workflows/` in git.

### Workflows
1. **Orchestrator** (`pr-report`): Webhook Trigger (VM wake path) + Schedule Trigger (always-on/Mac) + manual -> gate: days since `lastReportDate` (workflow static data) >= 15, or manual run -> HTTP Request trigger DevLake blueprint -> poll pipeline status until `TASK_COMPLETED` (`TASK_PARTIAL` configurable) -> run Fetch -> Grade -> Report -> Post -> save `lastReportDate` only after Teams returns 200/202. Error workflow posts an alert card to Teams.
2. **Fetch** (sub-workflow): MySQL nodes run SQL producing (a) per-developer and team metrics (merged/open/stale/oversized/abandoned PRs, pickup P50, review load share, same-branch repeat, hotfix, rework signals with 45-day lookback), (b) review threads grouped per PR. Aliasing (`DEV_01`, `REPO_01`) via `DENSE_RANK()`, comment scrubbing (code blocks, URLs, emails, IPs) via `REGEXP_REPLACE`; alias->real map returned separately and held only in n8n memory for un-masking at post time.
3. **Grade** (sub-workflow, one PR per item): LLM chain with system prompt = `SKILL.md` + `review_rubric.yaml` (adapted to "inputs are in the message"), input = PR context + thread; Structured Output Parser enforces schema `{pr_key, comments:[{id, tier L0-L4, tags[], actionable, rationale}], gate_gap}`; auto-retry on invalid JSON. Provider chosen by a single `LLM_PROVIDER` value (`groq|anthropic`) routing to a Groq or Anthropic chat-model node (Model Selector node if the pinned n8n has it, else Switch + two chains). Batching + Wait node for Groq rate limits.
4. **Report** (sub-workflow): second LLM call with metrics (ground truth) + graded evidence, following `report_template.md`; structured output = executive summary, per-developer cards, flagged PR register, rework register, evidence log.
5. **Post**: build Adaptive Card(s) in n8n expressions, un-mask aliases, size-check (<= 27 KB per card, chunk if larger), POST to Teams webhook(s); leads channel gets everything, optional team channel gets totals only. Posted-card tracking in static data prevents duplicates on retry. Other channels = extra nodes later.

### Config (one place)
A single `Config` Set node: `REPORT_EVERY_N_DAYS`, `LLM_PROVIDER`, model names, thresholds mirrored from `review_rubric.yaml` where SQL needs them, `REPO_FILTER`, `ALLOW_PARTIAL_SYNC`.

### Pseudonymization limit
SQL aliases author/reviewer names and scrubs code/URLs/emails/IPs. Names written inside free text/@mentions are replaced with a short n8n expression using the PR's known participant names (the only non-SQL glue). Residual risk: unlisted names in free text.

## Left to the builder
Exact SQL, schema field details, card layout, n8n node versions, poll interval/timeouts, whether Model Selector exists in the pinned n8n, workflow import/export procedure, retiring/removing old scripts and updating README/AGENT.md/setup script, `.env.example` additions.

## Open items / my calls (not yet confirmed by user)
- Report step split (my call): every number, register row and card table is built from SQL output; the LLM writes only summary/coaching text keyed by alias. No LLM-made metrics.
- Testing (my call): Config has `DRY_RUN` (post to a test webhook or skip posting) and manual "run now" bypassing the gate. No `reports/*.json` files are written; n8n execution history is the record. The interactive Claude Code deep-dive in AGENT.md is retired; SKILL.md becomes the n8n prompt only.
- n8n community edition self-hosted, pinned version, localhost-only.
- Daily trigger + 15-day gate (rather than a 15-day interval) so it survives restarts and manual runs.
- SKILL.md gets a small rewrite for non-interactive use.
- Old Python/shell removed only after the n8n flow reproduces a comparable report.
