# Engineering effort platform (Azure DevOps + Teams + Grafana)

Shows the effort behind each developer's work, and keeps reviews and tickets moving: a daily ticket check, review requests to the freest people, ticket comments in Teams, an AI reviewer, and Grafana dashboards.

```
                 webhooks ──► hooks ──┐
Azure DevOps ──(read-only PAT)──► azure-sync ──► MySQL ◄── Grafana
      ▲                               │            ▲
      └── AI findings (write PAT) ────┤            └── ai-worker ──► Anthropic, else Gemini
                                      └──► Teams
```

| Part | Where | What it does |
|---|---|---|
| `azure-sync` | `sync/` | Python service. Daily sync and ticket check, review requests, ticket comments, posting of AI findings. |
| `hooks` (optional) | `sync/app/hooks.py` | Receives Azure webhooks. Stores only which PR or ticket changed; has no Azure token. |
| `ai-worker` (optional) | `sync/app/ai_worker.py` | Reviews each PR once with Pydantic AI and grades human review comments. Cannot write to Azure. |
| MySQL | `sync/app/schema.sql` | All data. |
| Grafana | `grafana/` | "Developer effort" and "PR review report". Reads the dashboard tables only. |
| Criteria | `skills/pr-reviewer/SKILL.md`, `config/` | What the AI reviewer looks for; what makes a good review comment. |
| Wake-up cron | `cron/` | For a VM that sleeps when idle: cron-job.org opens a public URL, which wakes it |
| Optional | `azure-pipelines/`, `skills/pr-analyzer/` | PR size labels; interactive deep dives. |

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

## Review requests

Set `TEAMS_PR_WEBHOOK_URL`. When a PR is opened as ready, or a draft becomes ready, one message asks `REVIEWERS_PER_PR` people for a review and mentions them.

- **Who is asked:** people active in that repository in the last 45 days (everyone, if fewer than two), never the author, bots or `REVIEWERS_AWAY`.
- **Freest first:** no ticket in progress, then fewest points, then fewest tickets, then asked longest ago. A ticket without points counts as an average one. Tickets unchanged for 45 days don't count.
- The first start runs a sync and marks the PRs that are already open as old news, so nobody is flooded. The same happens for a repository that is added later.
- "Active" means opened a PR or wrote a comment; people who only approve are not found.
- If the service stops, or Teams answers too late, at the very moment a message is sent, that message can arrive twice.

## Ticket comments

Set `TEAMS_COMMENT_WEBHOOK_URL` and, if you want fewer messages, the `COMMENT_*` filters. Comments that could not be sent are looked for again for 7 days. Without webhooks, only the types in `TICKET_TYPES` are covered.

## Azure webhooks

Without webhooks, both messages above still arrive, but only after the next sync. For instant messages you need a host that is always on, an HTTPS address, and project administrator rights in Azure DevOps.

1. In `.env`, set `HOOK_SECRET` and add `hooks` to `COMPOSE_PROFILES`, then run `docker compose up -d`.
2. Point your HTTPS proxy or tunnel at port 8098. Expose no other port: `azure-sync` has no login.
3. In Azure DevOps, open Project settings > Service hooks and create three **Web Hooks** subscriptions: *Pull request created*, *Pull request updated*, *Work item commented on*. Use the URL `https://<your address>/hooks/azure`, any user name, and the secret as the password. Keep "Resource details to send" on *All*.

Azure's documentation does not say whether publishing a draft sends *Pull request updated*. If it does not, that PR is announced after the next sync; check this once with a test PR.

## AI reviewer

> This sends the code of every reviewed PR to Anthropic, or to Google Gemini when Anthropic has no key, is at a limit or is down. On Gemini's free plan Google may use the code to improve its products, and people may read it. Get your company's approval first. The default model, Claude Opus 5.6, needs 30-day data retention on the Anthropic side.

1. Put the team's criteria in `skills/pr-reviewer/SKILL.md` (it starts with a general list).
2. Set `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` or both, `AI_REVIEW=1`, add `ai` to `COMPOSE_PROFILES`, and run `docker compose up -d --build`. Findings appear in Grafana under "AI review findings".
3. When you trust them, set `AI_REVIEW_POST=1` and `AZURE_DEVOPS_WRITE_PAT` (Code: Read & Write, best from a service account). Findings then go onto the PR's lines.

Each PR is reviewed once; PRs that were already announced before you turned this on, and PRs from forks, are not reviewed. If no AI is available, reviews wait. Leave `GEMINI_API_KEY` empty if code must go to Anthropic only. `AI_REVIEW_MAX_PER_DAY` and `AI_REVIEW_MAX_TOKENS` limit the cost. If a Claude model declines a request, Anthropic answers with another Claude model (server-side fallback). AI comments never count as somebody's review.

## Effort dashboard

"Developer effort" shows, per person and in name order, the points of finished tickets and, separately, the review effort. Set `AI_GRADING=1` (with the `ai` profile and the same keys) to have review comments graded daily with `config/review_rubric.yaml`; known names, links and marked code (in backticks or indented) are replaced by placeholders before anything is sent. Code or names written as ordinary text can still go through, so get approval for this too. Points must be filled in on the tickets for this dashboard to mean anything.

After an update that adds tables, run `scripts/grafana_db_user.sh` again.

## Tests

```bash
cd sync && uv run --all-groups pytest
# From the repository root, against the real MySQL (test ids only, cleaned up or rolled back)
docker compose run --rm --no-deps -v "$PWD/sync/scripts:/app/scripts:ro" azure-sync python scripts/integration.py
docker compose run --rm --no-deps -v "$PWD/sync/scripts:/app/scripts:ro" -v "$PWD/grafana/dashboards:/dashboards:ro" azure-sync python scripts/check_dashboards.py
```

**Upgrading from the n8n version:** `docker compose up -d --build --remove-orphans` removes the old n8n container. Its data stays in `DATA_DIR/n8n-data`; delete it yourself once you are sure you don't need it.

## Run on a Linux VM (InstaBox)

```bash
sudo bash scripts/setup_instabox.sh      # copies the bundle to /data/pr-report and prints the next steps
```
Then follow the printed steps and `cron/cron-job-org-setup.md` to wake the VM daily. The check runs once per day, so extra calls are harmless.

> Do not ping the VM every 30 minutes: InstaBox Free caps continuous runtime and adds cooldown lockouts (`409 machine_cooldown`). Let idle auto-pause sleep it between daily runs.

## Microsoft Teams webhook

Create one Workflows webhook per channel in Teams ("Post to a channel when a webhook request is received") and put its URL in `TEAMS_CHECK_WEBHOOK_URL`, `TEAMS_PR_WEBHOOK_URL` or `TEAMS_COMMENT_WEBHOOK_URL`, in single quotes because it contains `&`. Do a dry run first (see above), then try a test channel. To apply the change, run `docker compose up -d azure-sync`.

## Troubleshooting

- **Sync errors:** run the sync command above; it prints counts and any errors. A bad PAT or organization gives a clear message.
- **Pick-up time missing for a PR:** nobody has commented or voted on it yet.
- **A PR or comment was not announced:** look at `SELECT * FROM hook_event ORDER BY received_at DESC LIMIT 20` in MySQL; `note` says why. No row means Azure did not send it: see the history of the service hook.
- **An AI review says FAILED:** the reason is in Grafana under "AI note". To try again, run in MySQL: `UPDATE review_job SET state='NEW', attempts=0, started_at=NULL WHERE pr_id=<PR number>`.
- **Teams stopped posting silently:** check the Microsoft account that created the Workflows flow is still active and in the channel.
- **Disk filling on a small VM:** `df -h /data`, then `docker system prune -f`.
