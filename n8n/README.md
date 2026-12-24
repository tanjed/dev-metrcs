> n8n is no longer run. These files are kept because the review grading prompt will be reused.

# n8n PR report

Design: `docs/superpowers/specs/2026-12-22-n8n-pr-report-design.md` (+ addendum `2026-12-23-direct-azure-sync-design.md`). Plan: `docs/superpowers/plans/2026-12-22-n8n-pr-report.md`.

- UI: http://127.0.0.1:5678 (owner login in `.env`: `N8N_OWNER_EMAIL` / `N8N_OWNER_PASSWORD`).
- `n8n/sql/` SQL pasted into MySQL nodes · `n8n/code/` Code-node bodies (tested: `node --test n8n/code/`) · `n8n/prompts/` LLM prompt · `n8n/workflows/` exported workflows · `n8n/fixtures/` sample data.
- Fixtures: `n8n/sql.sh < n8n/fixtures/seed.sql` / `clean.sql` (PR ids 9000101-9000112, work items 9000001-9000013, project `fx`; `clean.sql` only touches ids >= 9,000,000, so it is safe next to real data).
- Export workflows to git: `docker compose exec n8n n8n export:workflow --all --separate --output=/tmp/wf && docker compose cp n8n:/tmp/wf/. n8n/workflows/`
- Import: `docker compose cp n8n/workflows n8n:/tmp/wf && docker compose exec n8n n8n import:workflow --separate --input=/tmp/wf`

## Data source
`azure-sync` (`sync/`, Node + the official `azure-devops-node-api` SDK) pulls PRs, review comments, PR-linked work items and Azure Boards tickets from Azure DevOps into MySQL (own tables `pr`, `pr_comment`, `pr_label`, `work_item`, `work_item_pr` in the `lake` database; created on first run). The n8n workflow calls `POST http://azure-sync:8099/sync` at the start of every live run, so tickets and PRs are fresh when the report is built. Design: `docs/superpowers/specs/2026-12-23-direct-azure-sync-design.md`.
- PAT scopes: **Code (Read)** and **Work Items (Read)**. Set `AZURE_DEVOPS_ORG`, `AZURE_DEVOPS_PROJECTS` (comma list) and `AZURE_DEVOPS_PAT` in `.env` (`AZURE_DEVOPS_REPOS` optionally limits repos). Tickets are User Story, Bug, Task, Product Backlog Item and Issue (`TICKET_TYPES`; Epics, Features, Test Cases, Code Review Requests are ignored). Ticket state comes from Azure's own state categories (Proposed = not started, InProgress, Completed = done, Removed = skipped); `DONE_STATES` / `DOING_STATES` override that by name. PR size is **files changed** (Azure DevOps has no line counts); oversized = 30+ files (`oversized_files` in the SQL params).
- First real sync (no n8n needed): `docker compose up -d --build azure-sync && docker compose exec azure-sync node -e "fetch('http://localhost:8099/sync',{method:'POST'}).then(r=>r.text()).then(console.log)"` prints counts and any errors.
- Tests: `cd sync && npm test` (unit). Real-MySQL round trip: `docker compose run --rm --no-deps -v "$PWD/sync/scripts:/app/scripts:ro" azure-sync node scripts/integration.js`.

## Setup (once)
1. Fill `.env` (see `.env.example`), then `docker compose up -d --build` and `n8n/sql.sh < n8n/sql/state_init.sql` (creates `n8n_report_state`).
2. Open n8n, create the owner (or use `N8N_OWNER_*` from `.env`), then import: `docker compose cp n8n/workflows n8n:/tmp/wf && docker compose exec n8n n8n import:workflow --separate --input=/tmp/wf`.
3. Credentials (Credentials page; the imported workflow references these names): **MySQL** (host `mysql`, db `lake`, user/password from `.env`), **Anthropic account**, **Groq account**, **OpenAI-compatible account**. Keys live in `.env` (`ANTHROPIC_API_KEY`, `GROQ_API_KEY`, `LLM_API_KEY` + `LLM_BASE_URL`), not in n8n: create each credential, hover its API key field, choose *Expression*, and enter `{{ $env.ANTHROPIC_API_KEY || 'unused' }}` (same for `$env.GROQ_API_KEY`, `$env.LLM_API_KEY`; for the OpenAI-compatible URL field `$env.LLM_BASE_URL`). The `|| 'unused'` matters: n8n builds all three model nodes before picking one, so an empty key would fail the run even for the provider you did not select. Re-select the credentials in the nodes if n8n shows a credential warning.
4. Open workflow **PR Review Report** -> node **Config** and set `LLM_PROVIDER` (`anthropic` | `groq` | `openai_compat`) and the model names. `ALLOW_PARTIAL=true` lets a run continue when some PRs failed to sync (default: the run stops and the error alert fires).
5. Set `TEAMS_WEBHOOK_URL` (real channel) and optionally `TEAMS_TEST_WEBHOOK_URL` (test channel, used for dry runs) in `.env` (single-quote values) and `docker compose up -d n8n`. Set the error workflow if shown missing: Settings -> Error workflow = *PR Report: error alert*.
6. Toggle the workflow **Active** (needed for the webhook and the daily trigger).

## Running it
- **Manual (editor "Execute workflow")** = safe test: dry run, ignores the 15-day gate, skips the Azure sync (uses whatever is already in MySQL). With no `TEAMS_TEST_WEBHOOK_URL` nothing is posted; open the `Cards` node output to see the cards.
- **Webhook / schedule** = live. `POST /webhook/pr-report` with `?dry_run=1`, `?force=1`, `?skip_sync=1` to override.
- Try it without a PAT: load fixtures (`n8n/sql.sh < n8n/fixtures/seed.sql`), run manually, clean up with `clean.sql` and `delete from n8n_report_state`.
- Ticket throughput (done in the window, in progress / not started right now, average active-to-closed days, ticket/PR cross-checks) is its own table in the report. Tickets untouched for longer than the lookback (45 days) are not synced.

## What lives where
`Config` node = all knobs. SQL = every number (`n8n/sql/*.sql` are the sources pasted into the MySQL nodes; edit both). LLM prompts = `n8n/prompts/*.md` + `skills/pr-analyzer/SKILL.md` + `report_template.md` + `config/review_rubric.yaml`, all loaded by one file-read node from `/data/ai/**` (mounted read-only; edits apply on the next run, no re-import). Code nodes = `n8n/code/*.js` (tested: `node --test n8n/code/`; paste changes into the node).

## Security notes
- n8n listens on 127.0.0.1 only. `POST /webhook/pr-report` has no auth: anyone with access to the host can trigger a run (and LLM spend) — keep the host private.
- `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` lets workflow nodes read container env (needed for the Teams URLs); it also exposes `N8N_ENCRYPTION_KEY` to anyone who can edit workflows. Only trusted people should have editor access.
- The error-alert workflow posts to the real `TEAMS_WEBHOOK_URL`, also for failed dry runs.
