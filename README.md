# PR Review Report (Azure DevOps + n8n + Teams)

A low-maintenance report on PR flow, review quality and ticket throughput. Every `N` days (default 15) it posts Adaptive Cards to a Microsoft Teams channel, with review comments graded by an LLM (Claude or Groq).

```
Azure DevOps ──(PAT)──► azure-sync ──► MySQL ◄── n8n ──► LLM (Claude / Groq) ──► Teams
                        (sync/)        (lake)  ▲  (workflow: SQL, grading, cards)
                                               └── Grafana (dashboard, read-only)
```

| Part | Where | What it does |
|---|---|---|
| `azure-sync` | `sync/` | Node service using the official `azure-devops-node-api` SDK. Pulls PRs, review comments, votes, PR-linked tickets and Azure Boards tickets into its own MySQL tables. |
| MySQL | compose `mysql` | Tables `pr`, `pr_comment`, `pr_label`, `work_item`, `work_item_pr`, `n8n_report_state`. |
| Grafana | `grafana/` | Dashboard "PR review report" (opened/merged PRs, time to first review, tickets per developer, open PRs, tickets in progress, rework signals: repeat PRs on the same branch, hotfix PRs and rollback-labelled PRs, with links to Azure DevOps). Provisioned from files; reads MySQL with a read-only user. |
| n8n | `n8n/` | The workflow (`n8n/workflows/`), metric SQL (`n8n/sql/`), prompts, Code nodes with tests. |
| Rubric and skill | `config/review_rubric.yaml`, `skills/pr-analyzer/` | What "good review" means; used by the LLM grader and for interactive deep dives. |
| Wake-up cron | `cron/` | For a VM that sleeps when idle (InstaBox): wakes it and calls the n8n webhook. |
| Optional | `azure-pipelines/` | PR-Metrics task that stamps size labels on PRs; azure-sync stores them in `pr_label`. |

> **Rollbacks:** production rollbacks often happen outside Git (for example AWS snapshots), so the report uses **same-branch repeat PRs**, **hotfix PRs** and optional `rollback` PR labels as proxy signals.

## Run locally (macOS)

```bash
cp .env.example .env && chmod 600 .env   # fill the REPLACE_ values; use the macOS block for COMPOSE_FILE / DATA_DIR
mkdir -p data && docker compose up -d --build
scripts/grafana_db_user.sh                # once: read-only MySQL user for Grafana
```
Then follow **`n8n/README.md`**: state table, workflow import, credentials, first sync, dry run.

- **n8n:** http://127.0.0.1:5678
- **Dashboard:** http://127.0.0.1:3002, login `admin` with `GRAFANA_ADMIN_PASSWORD` from `.env`. It shows real names (it is an internal view); only the Teams report and LLM input are pseudonymized. Use the time picker at the top right; data fills after the first sync.
- On a VM, reach both over an SSH tunnel (`ssh -L 3002:127.0.0.1:3002 -L 5678:127.0.0.1:5678 ...`).

## Run on a Linux VM (InstaBox)

```bash
sudo bash scripts/setup_instabox.sh      # copies the bundle to /data/pr-report and prints the next steps
```
Then follow the printed steps and `cron/cron-job-org-setup.md` (or `cron/cloudflare-worker.js`) to wake the VM daily. The workflow gates itself on `REPORT_EVERY_N_DAYS`, so extra calls are harmless.

> Do not ping the VM every 30 minutes: InstaBox Free caps continuous runtime and adds cooldown lockouts (`409 machine_cooldown`). Let idle auto-pause sleep it between daily runs.

## Microsoft Teams webhooks

Create two Workflows webhooks (Teams channel, "Post to a channel when a webhook request is received"): one for the real channel (`TEAMS_WEBHOOK_URL`) and one for a test channel (`TEAMS_TEST_WEBHOOK_URL`). Dry runs post only to the test channel. Single-quote the URLs in `.env` (they contain `&`).

## Troubleshooting

- **Sync errors:** run the first-sync command in `n8n/README.md`; it prints counts and any errors. A bad PAT or organization gives a clear message.
- **Pick-up time missing for a PR:** nobody has commented or voted on it yet.
- **Teams stopped posting silently:** check the Microsoft account that created the Workflows flow is still active and in the channel.
- **Disk filling on a small VM:** `df -h /data`, then `docker system prune -f`.
