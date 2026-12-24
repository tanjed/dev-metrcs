#!/usr/bin/env bash
set -euo pipefail

# One-time setup for the PR review report on a Linux VM (InstaBox). Run as root or a user with docker privileges.
# Copies this bundle to $BASE, creates the data folders, and prints the remaining manual steps.

BASE="${BASE_DIR:-/data/pr-report}"
SCRIPT_SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> Preparing persistent directories under $BASE"
mkdir -p "$BASE"/{mysql,logs,config,docker,skills,n8n,sync,grafana,scripts,cron,azure-pipelines}

if [[ "$SCRIPT_SRC" != "$BASE" ]]; then
  echo "==> Copying bundle files into $BASE (existing .env is never overwritten)"
  cp -r "$SCRIPT_SRC/config/." "$BASE/config/"
  cp -r "$SCRIPT_SRC/docker/." "$BASE/docker/"
  cp -r "$SCRIPT_SRC/skills/." "$BASE/skills/"
  cp -r "$SCRIPT_SRC/n8n/." "$BASE/n8n/"
  cp -r "$SCRIPT_SRC/grafana/." "$BASE/grafana/"
  cp "$SCRIPT_SRC/scripts/grafana_db_user.sh" "$BASE/scripts/" && chmod +x "$BASE/scripts/grafana_db_user.sh"
  cp -r "$SCRIPT_SRC/sync/." "$BASE/sync/" && rm -rf "$BASE/sync/.venv"  # azure-sync is built from this dir
  cp -r "$SCRIPT_SRC/cron/." "$BASE/cron/" || true
  cp -r "$SCRIPT_SRC/azure-pipelines/." "$BASE/azure-pipelines/" || true
  cp -n "$SCRIPT_SRC/.env.example" "$BASE/.env.example" || true
  cp "$SCRIPT_SRC/docker-compose.yml" "$BASE/docker-compose.yml"
  cp "$SCRIPT_SRC/README.md" "$SCRIPT_SRC/AGENT.md" "$BASE/" || true
fi

echo "==> Checking Docker & Compose"
docker --version
docker compose version
df -h / "$BASE"

cat <<MSG

NEXT STEPS (once):
  1. cp $BASE/.env.example $BASE/.env && chmod 600 $BASE/.env, then fill in the REPLACE_ values,
     and AZURE_DEVOPS_PAT. Leave TEAMS_CHECK_WEBHOOK_URL empty for now.
  2. Keep COMPOSE_FILE=docker-compose.yml:docker/docker-compose.linux.yml in .env.
  3. cd $BASE && docker compose config -q && docker compose up -d --build
  4. $BASE/scripts/grafana_db_user.sh   (read-only MySQL user for the Grafana dashboard)
  5. Do a dry run of the daily check (command in README.md) and compare a few rows with Azure DevOps.
  6. Set TEAMS_CHECK_WEBHOOK_URL in .env, then: docker compose up -d azure-sync
     (started after CHECK_TIME, it posts today's message right away)
  7. Set up the wake-up call (cron/cron-job-org-setup.md).
MSG
