# n8n PR report

Design: `docs/superpowers/specs/2026-12-22-n8n-pr-report-design.md`. Plan: `docs/superpowers/plans/2026-12-22-n8n-pr-report.md`.

- UI: http://127.0.0.1:5678 (owner login in `.env`: `N8N_OWNER_EMAIL` / `N8N_OWNER_PASSWORD`).
- `n8n/sql/` SQL pasted into MySQL nodes · `n8n/code/` Code-node bodies (tested: `node --test n8n/code/`) · `n8n/prompts/` LLM prompt · `n8n/workflows/` exported workflows · `n8n/fixtures/` sample data.
- Fixtures: `n8n/sql.sh < n8n/fixtures/seed.sql` / `clean.sql` (ids prefixed `fx-`).
- Export workflows to git: `docker compose exec n8n n8n export:workflow --all --separate --output=/tmp/wf && docker compose cp n8n:/tmp/wf/. n8n/workflows/`
- Import: `docker compose cp n8n/workflows n8n:/tmp/wf && docker compose exec n8n n8n import:workflow --separate --input=/tmp/wf`

## Setup (once)
1. `docker compose up -d` then `n8n/sql.sh < n8n/sql/state_init.sql` (creates `n8n_report_state`).
2. Open n8n, create the owner (or use `N8N_OWNER_*` from `.env`), then import: `docker compose cp n8n/workflows n8n:/tmp/wf && docker compose exec n8n n8n import:workflow --separate --input=/tmp/wf`.
3. Credentials (Credentials page; the imported workflow references these names): **DevLake MySQL** (host `mysql`, db `lake`, user/password from `.env`), **Anthropic account** (API key), **Groq account** (API key), **OpenAI-compatible account** (URL of Ollama/LM Studio, e.g. `http://host.docker.internal:11434/v1`). Re-select them in the nodes if n8n shows a credential warning.
4. Open workflow **PR Review Report** -> node **Config** and set `LLM_PROVIDER` (`anthropic` | `groq` | `openai_compat`), the model names, `BLUEPRINT_ID` (DevLake blueprint), `GRAFANA_URL`.
5. Set `TEAMS_WEBHOOK_URL` (real channel) and optionally `TEAMS_TEST_WEBHOOK_URL` (test channel, used for dry runs) in `.env` (single-quote values) and `docker compose up -d n8n`. Set the error workflow if shown missing: Settings -> Error workflow = *PR Report: error alert*.
6. Toggle the workflow **Active** (needed for the webhook and the daily trigger).

## Running it
- **Manual (editor "Execute workflow")** = safe test: dry run, ignores the 15-day gate, skips the DevLake sync. With no `TEAMS_TEST_WEBHOOK_URL` nothing is posted; open the `Cards` node output to see the cards.
- **Webhook / schedule** = live. `POST /webhook/pr-report` with `?dry_run=1`, `?force=1`, `?skip_sync=1` to override.
- Try it without a PAT: load fixtures (`n8n/sql.sh < n8n/fixtures/seed.sql`), run manually, clean up with `clean.sql` and `delete from n8n_report_state`.

## What lives where
`Config` node = all knobs. SQL = every number (`n8n/sql/*.sql` are the sources pasted into the MySQL nodes; edit both). LLM prompts = `n8n/prompts/*.md` + `skills/pr-analyzer/SKILL.md` + `report_template.md` + `config/review_rubric.yaml`, all loaded by one file-read node from `/data/ai/**` (mounted read-only; edits apply on the next run, no re-import). Code nodes = `n8n/code/*.js` (tested: `node --test n8n/code/`; paste changes into the node).

## Security notes
- n8n listens on 127.0.0.1 only. `POST /webhook/pr-report` has no auth: anyone with access to the host can trigger a run (and LLM spend) — keep the host private.
- `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` lets workflow nodes read container env (needed for the Teams URLs); it also exposes `N8N_ENCRYPTION_KEY` to anyone who can edit workflows. Only trusted people should have editor access.
- The error-alert workflow posts to the real `TEAMS_WEBHOOK_URL`, also for failed dry runs.
