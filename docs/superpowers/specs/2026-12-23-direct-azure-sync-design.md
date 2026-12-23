# Direct Azure DevOps sync + ticket throughput — design addendum

Date: 2026-12-23. Supersedes the DevLake-based data layer of `2026-12-22-n8n-pr-report-design.md`
(report, LLM grading, Teams posting, 15-day gate are unchanged).

## Why
DevLake's `azuredevops_go` plugin fails at `collectAccounts` (absolute-URL bug, reproduced on two
nightly builds) and has no PR review comments at all (no table, no subtask). The report needs comments,
so DevLake cannot be the source. Decision (user): fetch from Azure DevOps directly, own schema.

## Design
- **`sync/` service** (Node 22, official `azure-devops-node-api` SDK + `mysql2`), container `azure-sync`,
  internal HTTP: `POST /sync` (runs a full sync, returns a JSON summary), `GET /health`.
  n8n calls it with one HTTP Request node. No port is published to the host.
- **Own schema** in the existing `lake` MySQL database (no new database, so no extra grants; the service
  creates the tables on its first run): `pr`, `pr_comment`, `pr_label`, `work_item`, `work_item_pr`. Upserts keyed by Azure ids, so re-running is safe.
- **PR size = files changed** (Azure has no line counts). Oversized threshold becomes a file count.
- **First response time** = first non-system comment by someone other than the PR author (replaces DevLake's
  `project_pr_metrics.pr_pickup_time`).
- **Tickets** = Azure Boards work items (WIQL: changed in lookback OR not in a done state). State is classified
  TODO/DOING/DONE by configurable state-name lists. Per developer: done in window, in progress now,
  not started, average active->closed days, linked-PR counts. "Realtime" = fetched at report time (every run
  syncs first). A live on-demand view is a possible later addition.
- **DevLake/Grafana/config-ui** stay in compose behind the `devlake` profile (off by default, reversible).

## Rulings (my calls)
- Files-changed instead of LOC (user left it to me). Threshold default 30 files, in the SQL params.
- Sync is synchronous behind one HTTP call (simplest; n8n timeout 20 min).
- Config via env: `AZURE_DEVOPS_ORG`, `AZURE_DEVOPS_PROJECTS` (comma list), `AZURE_DEVOPS_PAT`, optional
  `AZURE_DEVOPS_REPOS` filter, `DONE_STATES`, `DOING_STATES`.
- PAT scopes: Code (Read), Work Items (Read).
- Own tables live in the existing `lake` database (not a new `pr_review` one): the app user cannot CREATE DATABASE and
  none of the table names collide with DevLake's.
- No commits table: rework detection only needs PR branch/merge data, and LOC is replaced by files changed.
- n8n credentials read keys from `.env` via `{{ $env.X || 'unused' }}`: the model selector builds every model node
  before choosing one, so an empty key on an unused provider would otherwise fail the run.
- Verified: unit tests (`sync`: 16, `n8n/code`: 12), real-MySQL integration round trip (idempotent, UTC), the 5 SQL
  queries on fixtures (same results as under the DevLake schema), and n8n runs on fixtures with a mock LLM
  (dry/live/dedupe/no-URL/LLM-down/empty). NOT verified: real Azure DevOps calls (needs the PAT), real LLM output.
