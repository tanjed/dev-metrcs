# n8n PR Review Report Implementation Plan

> **Superseded 2026-12-23:** DevLake was removed. Data now comes from the `azure-sync` service (see `2026-12-23-direct-azure-sync-design.md`). Kept as design history.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the Python/shell report pipeline with n8n workflows that sync DevLake every 15 days, compute PR metrics in SQL, have an LLM (Groq or Claude, switchable) judge review quality per PR, and post cards to Teams.

**Architecture:** n8n (compose service) orchestrates. MySQL nodes compute all numbers and aliases; a Grade sub-workflow calls an LLM per PR with a schema-validated structured output; <=3 small JS Code nodes (kept as tested files under `n8n/code/`) do glue; HTTP Request nodes post to Teams. Workflow JSON and SQL live in git.

**Tech Stack:** n8n (pinned `n8nio/n8n`), MySQL 8 (DevLake `lake` db), Docker Compose, Node `--test` for the Code-node files, Groq + Anthropic chat-model nodes.

**Spec:** `docs/superpowers/specs/2026-12-22-n8n-pr-report-design.md`

## Global Constraints
- n8n bound to `127.0.0.1:5678` only; image tag pinned; data at `${DEVLAKE_DATA_DIR:-/data/devlake}/n8n`.
- Timezone `Asia/Dhaka`; report every `REPORT_EVERY_N_DAYS` = 15 days via daily trigger + gate; `state` kept in workflow static data and updated only after Teams returns HTTP 200/202.
- LLM never computes metrics. Tiers `L0`-`L4`; thresholds from `config/review_rubric.yaml` (oversized 1000 raw LOC, stale 4 business days, min 3 graded comments, detail cap 20).
- Pseudonymize in SQL (`DEV_nn`, `REPO_nn`) and scrub code blocks, URLs, emails, IPs before any LLM call; alias->real map never sent to an LLM.
- Teams cards <= 27 KB each; no duplicate posts on retry.
- Max ~3 Code nodes (~60 lines total); no Python/shell app code remains.
- `LLM_PROVIDER` in {`groq`,`anthropic`} is the only switch needed to change model vendor.
- Secrets (`N8N_ENCRYPTION_KEY`, LLM keys, Teams URLs) only in `.env`/n8n credentials; never committed.
- Must work on macOS (arm64) and Linux (InstaBox), same compose with the existing `docker/docker-compose.{mac,linux}.yml` overrides.

## Review Focus
- PR with zero human comments (or only bot/self comments): not sent to the LLM, no empty-card row.
- LLM returns invalid/partial JSON or skips comment ids: retried, then marked `UNCLASSIFIED`, run continues.
- Real names inside comment free text / `@mentions` reach the LLM: scrubbed before the call.
- Teams post fails on card k of n: retry posts only unposted cards; `lastReportDate` not advanced.
- Developer with < 3 graded comments: shown `N/A — low sample`, not a low score.
- DevLake pipeline ends `TASK_FAILED`/`TASK_PARTIAL`: alert card, no report, gate not advanced.
- Window with no merged PRs: short "no activity" report rather than an error.

## File Structure
- `docker-compose.yml`, `docker/docker-compose.{mac,linux}.yml`, `.env.example`: n8n service + env.
- `n8n/workflows/*.json`: exported workflows (`pr-report`, `fetch`, `grade`, `report`, `post`, `error-alert`).
- `n8n/sql/*.sql`: the SQL pasted into MySQL nodes (source of truth, tested against fixtures).
- `n8n/fixtures/seed.sql`, `n8n/fixtures/clean.sql`: sample PRs/comments (ids prefixed `fx-`).
- `n8n/code/{totals,gate_gap,cards}.js` + `n8n/code/*.test.js`: Code-node bodies, unit tested with `node --test`.
- `n8n/prompts/system.md`: n8n adaptation of `skills/pr-analyzer/SKILL.md` + schema notes.
- `n8n/README.md`: import/export, credentials, run/dry-run, cron setup.

---
### Task 1: n8n service
**Files:** Modify `docker-compose.yml`, `docker/docker-compose.mac.yml`, `docker/docker-compose.linux.yml`, `.env.example`, `.gitignore`.
**Interfaces:** Produces: n8n reachable at `http://127.0.0.1:5678`, network name `mysql`/`devlake` resolvable from it, env `N8N_ENCRYPTION_KEY`, `GENERIC_TIMEZONE`.
- [ ] Add `n8n` service (pinned tag, `restart: always`, `N8N_ENCRYPTION_KEY`, `GENERIC_TIMEZONE=Asia/Dhaka`, `N8N_SECURE_COOKIE=false` for localhost, `WEBHOOK_URL=http://127.0.0.1:5678/`); override files publish `127.0.0.1:5678:5678` and mount `${DEVLAKE_DATA_DIR:-/data/devlake}/n8n:/home/node/.n8n` (owner uid 1000).
- [ ] Add `N8N_ENCRYPTION_KEY=REPLACE_...` (+ generate hint) to `.env.example` and real value to `.env`.
- [ ] Verify: `docker compose up -d && curl -sf http://127.0.0.1:5678/healthz` returns `{"status":"ok"}`; `docker compose exec n8n wget -qO- mysql:3306 >/dev/null` reaches MySQL.
- [ ] Create owner account in UI; add MySQL credential (host `mysql`, db `lake`, user/password from `.env`) and check "Test" passes.
- [ ] Commit.

### Task 2: Fixture data + workflow scaffold
**Files:** Create `n8n/fixtures/seed.sql`, `n8n/fixtures/clean.sql`, `n8n/README.md`; modify `.gitignore`.
**Interfaces:** Produces: seeded `lake` rows (ids prefixed `fx-`): >=3 repos, 5 developers, ~12 PRs spanning merged/open/abandoned/draft, >=1 oversized, >=1 stale, a same-branch repeat pair + hotfix, ~25 review comments (incl. bot, self-comment, @mention of a real name, code block, URL, one PR with no comments).
- [ ] Write seed/clean SQL against the real DevLake columns (`DESCRIBE` `pull_requests`, `pull_request_comments`, `accounts`, `repos`, `pull_request_commits`, `commits`).
- [ ] Verify: run seed; `SELECT COUNT(*) FROM pull_requests WHERE id LIKE 'fx-%'` equals the seeded count; run clean; count is 0.
- [ ] README: documents `docker compose exec n8n n8n export:workflow --all --separate --output=/data/export` and import equivalent, mapped to `n8n/workflows/`.
- [ ] Commit.

### Task 3: Metrics SQL
**Files:** Create `n8n/sql/metrics.sql`. Reference `sql/devlake_queries.sql`, `scripts/report_and_post.py` (`fetch_devlake_data`, `analyze_snapshot`) for semantics.
**Interfaces:** Produces: one result set per developer alias `{dev, merged_feature_prs, open_active_prs, draft_prs, stale_open_prs, abandoned_prs, oversized_prs, same_branch_repeat_prs, hotfixes_executed, median_pickup_mins, reviews_given_prs, review_comments, review_load_share_pct}` plus rework rows `{repo, pr_key, signal_type, root_pr_key, gap_days, rework_cycle_seq}` and a flagged-PR list; parameters `:window_days` (15), `:lookback_days` (45); aliases from `DENSE_RANK()` ordered by real name.
- [ ] Write expected values for the fixture by hand in `n8n/sql/metrics.expected.md` (per developer and the rework/flagged rows).
- [ ] Implement `metrics.sql` (MySQL 8, UTC); fix the prefix-regex bug (anchor `($|/)`) and the 30-day same-branch gap.
- [ ] Verify: run against seeded DB via `docker compose exec -T mysql mysql ... < n8n/sql/metrics.sql`; output equals expected file. Compare totals with `venv/bin/python` old report run on the same fixture if still present (sanity only).
- [ ] Commit.

### Task 4: Review-thread SQL (+ alias map)
**Files:** Create `n8n/sql/threads.sql`, `n8n/sql/alias_map.sql`.
**Interfaces:** Produces: rows `{pr_key, repo (REPO_nn), pr_author (DEV_nn), pr_size, pr_status, comments: JSON array of {id, reviewer (DEV_nn), text(scrubbed), created}}` one row per PR with >=1 eligible human comment (bot regex from rubric, self-comments excluded, text truncated to 800 chars); window = lookback 45 days but flag `in_window`; `alias_map.sql` returns `{alias, real}` used only at post time.
- [ ] Verify on fixture: no row for the no-comment PR, bot, or self comments; code blocks -> `[CODE_BLOCK]`, URLs -> `[URL]`, emails -> `[EMAIL]`, IPs -> `[IP]`; alias numbering identical to `metrics.sql`.
- [ ] Commit.

### Task 5: Code-node files (tested)
**Files:** Create `n8n/code/totals.js`, `gate_gap.js`, `cards.js` and `*.test.js`.
**Interfaces:** Consumes: grade items `{pr_key, comments:[{id,tier,tags,actionable,rationale}]}`, metrics rows, thread rows. Produces:
- `totals(grades, comments, minGraded) -> {[dev]: {tiers:{L0..L4,UNCLASSIFIED}, graded, weighted_index|null, low_sample:boolean}}` (weights from rubric; `null` + `low_sample` when graded < minGraded).
- `gateGap(reworkRows, grades) -> [{pr_key, root_pr_key, note}]` (root PR has an L0 comment).
- `buildCards({metrics, totals, gateGaps, narrative, aliasMap, grafanaUrl, maxBytes=27000}) -> {leads:[card], team:card|null}`; un-masks aliases; chunks tables so each card JSON <= `maxBytes`; empty window -> single "no activity" card.
- [ ] Write failing `node --test` tests first: low-sample returns null index; missing comment ids counted `UNCLASSIFIED`; gate gap only when root has L0; 200-row fixture splits into cards each <= 27000 bytes; no alias string (`DEV_`) appears in output; empty input -> "no activity" card.
- [ ] Implement each file as a plain function exported for tests and pastable into a Code node (`module.exports` guarded so the n8n paste works).
- [ ] Verify: `node --test n8n/code/` passes. Commit.

### Task 6: Grade sub-workflow
**Files:** Create `n8n/prompts/system.md`, `n8n/workflows/grade.json`.
**Interfaces:** Consumes: `threads.sql` rows. Produces: per-PR item `{pr_key, comments:[{id, tier, tags[], actionable, rationale}], gate_gap}`; ungradeable/invalid PRs emit `tier: UNCLASSIFIED` for each id.
- [ ] `system.md`: adapt `skills/pr-analyzer/SKILL.md` + `config/review_rubric.yaml` tier definitions for non-interactive use ("inputs are in the message", no file reads, no ranking, cite `id` + rationale); n8n reads it from the mounted `./skills` / `./config`.
- [ ] Workflow: Loop Over Items (1 PR) -> Switch on `LLM_PROVIDER` (use Model Selector node if the pinned n8n has it) -> Basic LLM Chain with Groq or Anthropic chat model + Structured Output Parser (schema above) with auto-fix/retry (2 retries) -> Wait node (`groq` only, ~4 s) -> collect.
- [ ] Verify: manual run on fixture with `anthropic`, then `groq`; both return schema-valid items for every thread; PR without comments is absent; force invalid output (temporarily bad schema) -> items become `UNCLASSIFIED`, run completes.
- [ ] Export workflow JSON to `n8n/workflows/grade.json`. Commit.

### Task 7: Report (text only) sub-workflow
**Files:** Create `n8n/workflows/report.json`.
**Interfaces:** Consumes: `totals(...)`, metrics rows, gate gaps. Produces: `narrative` `{executive_summary, developers:{[alias]:{work_flow, review_quality, rework_context, focus_question}}, caveats[]}` via a second LLM chain (same provider switch) + Structured Output Parser; follows `skills/pr-analyzer/report_template.md`; no numbers invented (prompt states all figures are provided ground truth; aliases only).
- [ ] Verify on fixture: every alias in `developers` exists in metrics; no digits in narrative that are absent from the input (spot check); runs on both providers.
- [ ] Export, commit.

### Task 8: Post sub-workflow
**Files:** Create `n8n/workflows/post.json`.
**Interfaces:** Consumes: `buildCards` output, `DRY_RUN` flag, Teams credentials/URLs. Produces: `{posted:[tag], failed:[tag]}`.
- [ ] Nodes: Code (`cards.js`) -> Loop -> HTTP Request POST Teams Workflows webhook (`type:message` + adaptive card attachment) with continue-on-fail -> record posted tags in static data keyed by report date; skip tags already posted; Wait 1.5 s between posts. `DRY_RUN=true` posts to `TEAMS_TEST_WEBHOOK_URL` if set, else skips and returns cards.
- [ ] Verify with a local echo (e.g. `docker run` httpbin or a Webhook node as fake Teams): payload shape correct; kill the echo after card 1 -> rerun posts only the remaining cards.
- [ ] Export, commit.

### Task 9: Orchestrator + alerts
**Files:** Create `n8n/workflows/pr-report.json`, `n8n/workflows/error-alert.json`.
**Interfaces:** Consumes: sub-workflows above; Config Set node `{REPORT_EVERY_N_DAYS, LLM_PROVIDER, DRY_RUN, DEVLAKE_BLUEPRINT_ID, DEVLAKE_FULL_SYNC, ALLOW_PARTIAL_SYNC, REPO_FILTER, GRAFANA_URL, POLL_MAX_MINUTES}`.
- [ ] Triggers: Webhook `POST /webhook/pr-report` (VM wake path), Schedule daily 06:00, Manual. Gate: skip when `today - lastReportDate < N` unless `force` query param or manual.
- [ ] DevLake: HTTP POST `http://devlake:8080/blueprints/{id}/trigger` (`skipCollectors:false`, `fullSync`), poll `/pipelines/{id}` every 10 s until `TASK_COMPLETED` (accept `TASK_PARTIAL` only if allowed); failure/timeout -> error-alert workflow posting a Teams alert card. `sync_only` and `skip_sync` flags supported (skip_sync lets the fixture flow run without a PAT).
- [ ] After all cards posted with 200/202: set `lastReportDate` (static data).
- [ ] Verify (no PAT): run with `skip_sync=true` on fixtures end to end with `DRY_RUN=true`; then with an echo webhook; gate test: second run within 15 days is skipped, `force=1` runs. Pipeline-failure path tested by pointing blueprint id at a nonexistent id -> alert card, `lastReportDate` unchanged.
- [ ] Export, commit.

### Task 10: Cron, cleanup, docs
**Files:** Modify `cron/cron-job-org-setup.md`, `README.md`, `AGENT.md`, `scripts/setup_instabox.sh`, `.env.example`; delete `scripts/report_and_post.py`, `run_daily.sh`, `check_schema.py`, `tests/`, `cron/cloudflare-worker.js`, `cron/wrangler.toml`, `config/pipeline.env*`, `azure-pipelines/` only if unused; keep `scripts/record_aws_rollback.sh`.
- [ ] Cron doc: InstaBox exec command `cd /data/devlake && docker compose up -d && curl -fsS -X POST "http://127.0.0.1:5678/webhook/pr-report"`; wait for n8n health before curl.
- [ ] Do this task only after the user has seen one n8n report on real or fixture data and approved retiring the old pipeline.
- [ ] Rewrite README/AGENT.md around n8n; setup script copies `n8n/` and no longer creates a Python venv.
- [ ] Verify: fresh `docker compose up -d` + import workflows from `n8n/workflows` + fixture dry run reproduces the report. Commit.
