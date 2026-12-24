# Engineering effort platform (Azure DevOps + Teams + Grafana)

Syncs pull requests, reviews and tickets from Azure DevOps, shows them on a Grafana dashboard, and posts a daily Teams message listing pull requests without a ticket and tickets without points or a due date. Instant PR alerts, an AI reviewer and a per-developer effort view are planned: see `docs/superpowers/specs/2026-12-24-effort-platform-step1-daily-check-design.md`.

```
Azure DevOps ──(PAT, read only)──► azure-sync ──► MySQL ◄── Grafana (dashboard, read only)
                                   (sync/)
                                      └── 8 AM check ──► Teams
```

| Part | Where | What it does |
|---|---|---|
| `azure-sync` | `sync/` | Python service (FastAPI). Every day at `CHECK_TIME` it pulls PRs, review comments, votes and tickets into MySQL, then posts the ticket check to Teams. |
| MySQL | compose `mysql` | Tables `pr`, `pr_comment`, `pr_label`, `work_item`, `work_item_pr`, `job_run`. |
| Grafana | `grafana/` | Dashboard "PR review report" (opened/merged PRs, time to first review, tickets per developer, open PRs, tickets in progress, rework signals: repeat PRs on the same branch, hotfix PRs and rollback-labelled PRs, with links to Azure DevOps). Provisioned from files; reads MySQL with a read-only user. |
| `n8n/` | `n8n/` | No longer run. Kept for the review grading prompt, which will be reused. |
| Rubric and skill | `config/review_rubric.yaml`, `skills/pr-analyzer/` | What "good review" means; used for interactive deep dives and, later, AI grading of review comments. |
| Wake-up cron | `cron/` | For a VM that sleeps when idle (InstaBox): wakes it and starts the daily check. |
| Optional | `azure-pipelines/` | PR-Metrics task that stamps size labels on PRs; azure-sync stores them in `pr_label`. |

> **Rollbacks:** production rollbacks often happen outside Git (for example AWS snapshots), so the dashboard uses **same-branch repeat PRs**, **hotfix PRs** and optional `rollback` PR labels as proxy signals.

## Run locally (macOS)

```bash
cp .env.example .env && chmod 600 .env   # fill the REPLACE_ values; use the macOS block for COMPOSE_FILE / DATA_DIR
mkdir -p data && docker compose up -d --build
scripts/grafana_db_user.sh                # once: read-only MySQL user for Grafana
```
- **Dashboard:** http://127.0.0.1:3002, login `admin` with `GRAFANA_ADMIN_PASSWORD` from `.env`. It shows real names. Use the time picker at the top right; data fills after the first sync.
- On a VM, reach it over an SSH tunnel (`ssh -L 3002:127.0.0.1:3002 ...`).

## Daily ticket check

At `CHECK_TIME` (default 08:00, `CHECK_TZ` default Asia/Dhaka) the service syncs, which also refreshes the dashboard, and posts to `TEAMS_CHECK_WEBHOOK_URL`:

- open and draft PRs without a ticket;
- tickets without points or a due date, if they are in progress or linked to an open PR;
- tickets it could not read (deleted, or not visible to the PAT).

PRs open longer than `CHECK_MAX_AGE_DAYS` (default 45), and in-progress tickets unchanged for that long, are counted, not listed. If the sync or the post fails, it retries every 30 minutes and sends at most one failure notice per day. If a whole repository or project stays unreadable, the third try posts the list anyway and names what is missing. If the service starts after `CHECK_TIME` and today's message has not been posted, it posts right away.

```bash
# See today's message without posting it (add ?dry_run=1), or run the check now (without it)
docker compose exec azure-sync python -c 'import httpx; print(httpx.post("http://127.0.0.1:8099/check?dry_run=1", timeout=1500).text)'
# Only sync
docker compose exec azure-sync python -c 'import httpx; print(httpx.post("http://127.0.0.1:8099/sync", timeout=1500).text)'
```

Points come from Story Points, Effort or Size, whichever the ticket has. If your team keeps due dates in another field, set `DUE_DATE_FIELD` to its reference name.

**Tests:** `cd sync && uv run pytest`. Against the real MySQL (uses test ids only and cleans up): `docker compose run --rm --no-deps -v "$PWD/sync/scripts:/app/scripts:ro" azure-sync python scripts/integration.py`.

**Upgrading from the n8n version:** `docker compose up -d --build --remove-orphans` stops the n8n container. Its data stays on disk in `DATA_DIR/n8n-data`; delete it yourself once you are sure you don't need it.

## Run on a Linux VM (InstaBox)

```bash
sudo bash scripts/setup_instabox.sh      # copies the bundle to /data/pr-report and prints the next steps
```
Then follow the printed steps and `cron/cron-job-org-setup.md` (or `cron/cloudflare-worker.js`) to wake the VM daily. The check runs once per day, so extra calls are harmless.

> Do not ping the VM every 30 minutes: InstaBox Free caps continuous runtime and adds cooldown lockouts (`409 machine_cooldown`). Let idle auto-pause sleep it between daily runs.

## Microsoft Teams webhook

Create a Workflows webhook in Teams ("Post to a channel when a webhook request is received") and put its URL in `TEAMS_CHECK_WEBHOOK_URL`, in single quotes because it contains `&`. Do a dry run first (see above), then try a test channel. To apply the change, run `docker compose up -d azure-sync`.

## Troubleshooting

- **Sync errors:** run the sync command above; it prints counts and any errors. A bad PAT or organization gives a clear message.
- **Pick-up time missing for a PR:** nobody has commented or voted on it yet.
- **Teams stopped posting silently:** check the Microsoft account that created the Workflows flow is still active and in the channel.
- **Disk filling on a small VM:** `df -h /data`, then `docker system prune -f`.
