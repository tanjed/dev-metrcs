# DevLake PR Inspector (Azure DevOps + InstaBox + Teams)

A low-maintenance, headless engineering PR & review-quality reporting stack built on **Apache DevLake**, hosted on an **InstaBox Linux VM** (Free plan compatible), waking **once daily** to sync Azure DevOps data and posting an organized **Adaptive Card v1.5** report to **Microsoft Teams** every `N` days (default: `15`).

> **Scope note on rollbacks:** Because production rollbacks in many teams occur via **AWS snapshots** outside Git history, direct Git rollback counts are intentionally out of scope. Instead, this kit tracks **same-branch repeat PRs** and **hotfix PRs** as *proxy signals* (plus optional explicit `post-rollback` PR labels and a DevLake Incoming Webhook script for real incident tracking).

---

## Package Contents

| Path | Purpose |
| :--- | :--- |
| `docker/docker-compose.linux.yml`, `docker/docker-compose.mac.yml` | Hardens DevLake (`127.0.0.1` bindings for MySQL & API, `/data/devlake` persistence, Basic Auth on Config UI) |
| `.env.example` | Complete DevLake `.env` template (`ENCRYPTION_SECRET`, `TZ`, Basic Auth, MySQL, `COMPOSE_FILE`) |
| `config/pipeline.env.example` | Runtime config (`REPORT_EVERY_N_DAYS`, DB, Teams webhooks, Groq/Ollama/OpenRouter) |
| `config/review_rubric.yaml` | Single source of truth: `L0`–`L4` tiers, LOC/stale thresholds, bot regex, branch/hotfix proxy rules |
| `config/repos.example.yaml` | Reference checklist of scoped Azure DevOps repos & optional `context_notes.txt` examples |
| `scripts/setup_instabox.sh` | One-time VM prep (`/data` folders, Grafana UID `472` ownership, Python venv, offline tests) |
| `scripts/run_daily.sh` | Daily blueprint sync + atomic `mkdir` lock + `N`-day gate + retry-safe Teams alert/post + log cap |
| `scripts/report_and_post.py` | Schema-adaptive SQL collector, proxy engine, PII/code scrubber, LLM grader, chunked Adaptive Cards, Markdown/JSON archiver |
| `scripts/check_schema.py` | Post-sync check verifying DevLake tables, columns, row counts, and DORA metrics |
| `scripts/record_aws_rollback.sh` | Optional helper to log real AWS snapshot rollbacks to DevLake's Incoming Webhook |
| `sql/devlake_queries.sql` | Copy-paste SQL queries for custom Grafana panels |
| `cron/cloudflare-worker.js` & `wrangler.toml` | Free Cloudflare Worker Cron Trigger to wake InstaBox daily |
| `cron/cron-job-org-setup.md` | Free zero-code `cron-job.org` setup alternative |
| `azure-pipelines/pr-metrics-snippet.yml` | Optional `microsoft/PR-Metrics` task snippet (excludes lock/generated files on future PRs) |
| `skills/pr-analyzer/` & `AGENT.md` | Portable agent + skill docs for interactive Claude Code / Antigravity / Duet deep dives |
| `tests/test_report_offline.py` | Offline unit test suite (runs without MySQL, Teams, or LLM keys) |

---

## Architecture Overview

1. **External Daily Trigger (`08:00 AM Asia/Dhaka` / `02:00 UTC`)** wakes your idle-paused InstaBox Free VM via `POST https://api.instabox.sh/v1/machines/<MACHINE_ID>/exec` running `scripts/run_daily.sh` with `nohup ... &` (avoids InstaBox's 600s foreground `exec` timeout).
2. **Apache DevLake** pulls Azure DevOps PRs, commits, line counts, comments, and CI/CD runs into MySQL (`lake`).
3. **`N`-day Gate** checks `/data/devlake/state/last_report_date.txt`. If fewer than `REPORT_EVERY_N_DAYS` have elapsed, the script exits cleanly and InstaBox auto-pauses after 30 minutes of idle time.
4. **Report + Teams Delivery (every `N` days)** runs `scripts/report_and_post.py`:
   - Computes exact metrics in Python/SQL (zero LLM math).
   - Evaluates the 45-day lookback for **same-branch repeat PRs** & **hotfix PRs**.
   - Masks names/repos (`DEV_01`, `REPO_01`) and scrubs code blocks, emails, and URLs before sending comments to **Groq (`qwen/qwen3.8-27b`)** (or local Ollama / OpenRouter / skipped).
   - Saves `report_<date>.json`, `report_<date>.md`, `review_threads_<date>.json`, and `cards_<date>.json` locally.
   - Posts **Adaptive Card v1.5** payloads (auto-chunked under **27 KB**) to Teams Workflows webhook(s).
5. **Retry Safety:** `last_report_date.txt` updates **only after** Teams returns HTTP `200`/`202`. If Day 15 fails, Day 16 automatically retries.

> **Do NOT ping InstaBox every 30 minutes.** On InstaBox Free, continuous runtime is capped (120–480 min) and triggers escalating cooldown lockouts (`409 machine_cooldown`, 5–135 min). Let idle auto-pause sleep the VM cleanly between daily runs.

---

## Run locally on macOS

```bash
cp .env.example .env && chmod 600 .env     # fill REPLACE_ values; use the macOS block for COMPOSE_FILE / DEVLAKE_DATA_DIR
mkdir -p data && docker compose up -d      # Config UI http://localhost:4000, Grafana http://localhost:3002
python3 -m venv venv && venv/bin/pip install pymysql requests pyyaml
cp config/pipeline.env.example config/pipeline.env && chmod 600 config/pipeline.env
bash scripts/run_daily.sh --dry-run        # needs a connected data source + blueprint (PAT) first
```
Paths default to the repo root; DB credentials come from `.env`. Quote URLs/keys in `pipeline.env` with single quotes.

## Step 1: Create & Prepare the InstaBox VM

On your laptop:

```bash
npx instabox@latest login
instabox create --name devlake-box
```

Copy this unzipped folder to `/data/devlake-src` (via `scp`/upload or cloning your private repo), SSH into the VM, and run the one-time setup script:

```bash
instabox ssh devlake-box
cd /data/devlake-src
chmod +x scripts/setup_instabox.sh
./scripts/setup_instabox.sh
```

What this checks/creates:
- Persistent folders under `/data/devlake/{mysql,grafana,logs,state,reports,scripts,config,...}`
- Grafana volume ownership (`472:472`)
- Isolated Python venv at `/data/devlake/venv` (`pymysql`, `requests`, `pyyaml`)
- Offline test verification (`tests/test_report_offline.py`)

---

## Step 2: Install & Harden Apache DevLake

1. `docker-compose.yml` ships in this repo (based on the Apache DevLake release); no separate download needed.
2. Create `/data/devlake/.env`:
   ```bash
   cd /data/devlake
   cp .env.example .env
   chmod 600 .env
   openssl rand -base64 2000 | tr -dc 'A-Z' | fold -w 128 | head -n 1
   ```
   Paste that 128-character key into `ENCRYPTION_SECRET` (back it up safely — losing it prevents decrypting stored PATs). Also set `DEVLAKE_ADMIN_PASS` and the MySQL passwords in `.env`.
3. Pick the override in `.env`: Linux `COMPOSE_FILE=docker-compose.yml:docker/docker-compose.linux.yml`; macOS `COMPOSE_FILE=docker-compose.yml:docker/docker-compose.mac.yml` plus `DEVLAKE_DATA_DIR=<repo path>`.
4. **Verify port & volume overrides BEFORE launching** (Compose v2.24.4+ required for `!override`):
   ```bash
   cd /data/devlake
   docker compose config | grep -A4 -E "ports:|volumes:"
   ```
   Confirm `3306` (MySQL), `8080` (DevLake API), `3002` (Grafana), and `4000` (Config UI) bind strictly to **`127.0.0.1`**, NOT `0.0.0.0` (DevLake's `8080` API has **no built-in auth**).
   *(If your Compose version errors on `!override`, remove `!override` and edit the `ports:` / `volumes:` sections directly in `docker-compose.yml`.)*
5. Start DevLake:
   ```bash
   docker compose up -d
   docker compose ps
   ```

---

## Step 3: Connect Azure DevOps & Enable DORA

Forward Config UI and Grafana privately from your laptop (zero public exposure):

```bash
instabox port-forward devlake-box 4000 3002
```

Open `http://localhost:4000` and log in with `DEVLAKE_ADMIN_USER` / `DEVLAKE_ADMIN_PASS`:

1. **Create Azure DevOps PAT (Read-Only):** In Azure DevOps, create a PAT with **Code (Read)** scope (plus Build Read if you want CI stats). **Critical:** set **Organization** to **"All accessible organizations"** as required by DevLake's Azure DevOps connector.
2. **Add Connection:** In DevLake Config UI -> **Connections -> Azure DevOps**, paste your PAT, click **Test Connection**, and **Save**.
3. **Scope Tightly (20 GiB Disk + Full Refresh):** Azure DevOps in DevLake currently runs **full refresh** (not incremental). Select **only your target repos** under **Data Scopes** and shorten **Sync Policy -> Data Time Range** to **2–3 months** (plenty for 15-day reports + 45-day rework lookback).
4. **Enable DORA Plugin on Your Project (Critical):** Even if you don't use DORA dashboards yet, enable DORA on the DevLake Project so `project_pr_metrics` populates pickup/review/cycle times instead of appearing as `0 h` (see DevLake Issue `#9225`).
5. **Note Your Blueprint ID:** Copy the numeric Blueprint ID from your Project's URL/Sync tab (`DEVLAKE_BLUEPRINT_ID`).
6. *(Optional)* Base any deployment/production regexes on the **pipeline definition name or job display name**, not `buildNumber`.
7. Trigger **Collect Data** once manually, then verify tables on the VM:
   ```bash
   /data/devlake/venv/bin/python /data/devlake/scripts/check_schema.py
   ```
8. *(Optional private Grafana link)* To share Grafana with managers without SSH, publish **only** port `3002` with a token gate:
   ```bash
   instabox port publish devlake-box 3002 --private
   ```
   Never publish `3306`, `8080`, or `4000` publicly.

---

## Step 4: Set Up Microsoft Teams Workflows Webhook

Legacy Office 365 connector webhooks were retired. Use **Teams Workflows**:

1. Open the **Workflows** app inside Microsoft Teams (or Power Automate).
2. Choose template **"Post to a channel when a webhook request is received"**.
3. Pick a **private leads/managers channel** for individual developer stats (optionally create a second webhook for a **shared team channel** using `TEAMS_TEAM_WEBHOOK_URL`, which strips individual review-tier breakdowns).
4. Copy the generated webhook URL(s). Note: Workflows run under the creator's Microsoft account — if that account is deactivated or removed from the channel, posting stops silently.

---

## Step 5: Configure `pipeline.env` & LLM Provider

Edit `/data/devlake/config/pipeline.env` (`chmod 600`):

- Match `MYSQL_USER`, `MYSQL_PASS`, `MYSQL_DB` to `/data/devlake/.env`.
- Set `DEVLAKE_BLUEPRINT_ID`, `REPORT_EVERY_N_DAYS` (e.g., `15`), `TEAMS_WEBHOOK_URL`, and optional `GRAFANA_URL`.
- Pick an LLM mode:
  - **Recommended headless free cloud — Groq (`qwen/qwen3.8-27b`):** Enable **Zero Data Retention (ZDR)** under Groq Console -> Data Controls. Keep `LLM_PSEUDONYMIZE=true`, `LLM_BATCH_SIZE=8`, `LLM_MIN_DELAY_SEC=7` (respects `8K TPM` ceiling). You can store the Groq key as an **InstaBox Org Secret** scoped strictly to `api.groq.com` if you prefer not keeping it on disk.
  - **100% local (Mac mini M4 16GB):** Point `LLM_BASE_URL=http://localhost:11434/v1` and `LLM_MODEL=qwen3.5:9b` (note: smaller 9B models may blur `L3` vs `L4` judgments).
  - **Interactive Claude Code / Antigravity:** Set `LLM_ENABLED=false`. The script still archives exact metrics + scrubbed `review_threads_<date>.json` for `skills/pr-analyzer/SKILL.md`.

Customize thresholds, bot regexes, hotfix patterns, ignored branches, and `L0`–`L4` review tier criteria anytime in `/data/devlake/config/review_rubric.yaml`.

---

## Step 6: Dry Run & First Live Test

```bash
# 1. Test report generation locally WITHOUT posting to Teams or updating state
/data/devlake/scripts/run_daily.sh --dry-run
cat /data/devlake/reports/report_$(TZ=Asia/Dhaka date +%Y-%m-%d).md

# 2. Verify Teams Adaptive Card rendering & write initial state/last_report_date.txt
/data/devlake/scripts/run_daily.sh --force
```

Check your Teams channel — you should see Card 1 (Developer Metrics Matrix, split automatically if large) and Card 2 (Flagged PRs & Proxy Details).

---

## Step 7: Turn On the External Daily Trigger

Pick **one**:

- **Option A (Zero-code): `cron-job.org`** — Follow `cron/cron-job-org-setup.md`.
- **Option B (Cloudflare Worker Cron Trigger, free tier):**
  ```bash
  cd cron
  npx wrangler secret put INSTABOX_API_KEY
  npx wrangler secret put INSTABOX_MACHINE_ID
  npx wrangler deploy
  ```
  Default schedule in `cron/wrangler.toml`: `0 2 * * *` (`08:00 AM Asia/Dhaka`).

---

## Optional Upgrades

1. **Cleaner net-LOC size flags going forward:** Add `azure-pipelines/pr-metrics-snippet.yml` to your repos (using free `microsoft/PR-Metrics` extension). `report_and_post.py` automatically surfaces `pr-metrics-*` labels from DevLake's `pull_request_labels` table when present.
2. **Real AWS snapshot rollback tracking:** Create an **Incoming Webhook** inside your DevLake Project, paste its URL into `DEVLAKE_WEBHOOK_URL`, and call `scripts/record_aws_rollback.sh INC-123 "orders-api snapshot rollback" TRIGGERED` (and `RESOLVED <minutes>` once recovered) from your rollback script/runbook. This populates real DORA Change Failure Rate & MTTR alongside the branch/hotfix proxies.
3. **Custom Grafana tables:** Copy queries straight from `sql/devlake_queries.sql` into new Grafana SQL panels.
4. **Shadow mode first:** For the first 2 cycles (30 days), spot-check 15–20 classified threads in `reports/report_<date>.md` against your own judgment and tighten tier wording in `config/review_rubric.yaml` before sharing in formal 1:1s.

---

## Troubleshooting

- **`409 machine_cooldown` when triggering InstaBox:** You hit Free plan's max-run limit (120–480 min continuous session) during interactive debugging. Check `instabox get devlake-box` for `cooldownUntil`, stop pinging, and wait for cooldown to clear.
- **`0 h` or `—` for Pick-up / Review times:** Run `scripts/check_schema.py` — verify the **DORA** plugin is enabled on your DevLake Project.
- **DevLake `TASK_PARTIAL` or slow sync:** Narrow **Data Scopes** to fewer repos or reduce **Time Range** in Sync Policy.
- **Teams webhook stopped posting silently:** Verify the Microsoft account that created the Workflows flow is still active and a member of the target channel.
- **Disk filling up on Free's 20 GiB `/data`:** Run `df -h /data`, shorten DevLake Sync Policy time range, or run `docker system prune -f`.
