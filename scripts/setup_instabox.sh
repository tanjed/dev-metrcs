#!/usr/bin/env bash
set -euo pipefail

# One-time setup script for running Apache DevLake + 15-day PR Reporter on InstaBox VM.
# Run as root (default on InstaBox) or a user with docker privileges.

BASE="${BASE_DIR:-/data/devlake}"
SCRIPT_SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

echo "==> Preparing persistent directories under $BASE"
mkdir -p "$BASE"/{mysql,grafana,n8n-data,logs,state,reports,scripts,config,docker,sql,cron,azure-pipelines,skills,tests}

# Ensure Grafana container user (UID 472) can write to mounted volume
if [[ "$(id -u)" -eq 0 ]]; then
  chown -R 472:472 "$BASE/grafana" || true
  chown -R 1000:1000 "$BASE/n8n-data" || true  # n8n runs as uid 1000
fi

echo "==> Copying bundle files into $BASE (preserving existing .env / pipeline.env)"
if [[ "$SCRIPT_SRC" != "$BASE" ]]; then
  cp -rn "$SCRIPT_SRC/config/"* "$BASE/config/" || true
  cp -r "$SCRIPT_SRC/scripts/"* "$BASE/scripts/"
  cp -r "$SCRIPT_SRC/docker/"* "$BASE/docker/"
  cp -r "$SCRIPT_SRC/sql/"* "$BASE/sql/"
  cp -r "$SCRIPT_SRC/skills/"* "$BASE/skills/"
  cp -r "$SCRIPT_SRC/tests/"* "$BASE/tests/"
  mkdir -p "$BASE/n8n"
  cp -r "$SCRIPT_SRC/n8n/." "$BASE/n8n/"
  cp -r "$SCRIPT_SRC/cron/"* "$BASE/cron/" || true
  cp -r "$SCRIPT_SRC/azure-pipelines/"* "$BASE/azure-pipelines/" || true
  cp -n "$SCRIPT_SRC/.env.example" "$BASE/.env.example" || true
  cp -n "$SCRIPT_SRC/docker-compose.yml" "$BASE/docker-compose.yml" || true
  cp -n "$SCRIPT_SRC/AGENT.md" "$BASE/AGENT.md" || true
  cp -n "$SCRIPT_SRC/README.md" "$BASE/README.md" || true
fi

if [[ ! -f "$BASE/config/pipeline.env" ]]; then
  cp "$BASE/config/pipeline.env.example" "$BASE/config/pipeline.env"
  echo "  Created $BASE/config/pipeline.env (edit it with your DB, Teams, and LLM values!)"
fi
chmod 600 "$BASE/config/pipeline.env" || true
chmod +x "$BASE/scripts/"*.sh

echo "==> Checking Docker & Compose"
docker --version
docker compose version
df -h / "$BASE"

echo "==> Creating Python virtual environment on persistent disk ($BASE/venv)"
if ! python3 -m venv --help >/dev/null 2>&1; then
  echo "ERROR: python3-venv missing. Install with: apt-get update && apt-get install -y python3-venv"
  exit 1
fi
if [[ ! -d "$BASE/venv" ]]; then
  python3 -m venv "$BASE/venv"
fi
"$BASE/venv/bin/pip" install --upgrade pip >/dev/null
"$BASE/venv/bin/pip" install pymysql requests pyyaml

echo "==> n8n state table (run after the stack is up): docker compose exec -T mysql mysql ... < n8n/sql/state_init.sql  (see n8n/README.md)"
echo "==> Checking official DevLake compose file"
if [[ ! -f "$BASE/docker-compose.yml" ]]; then
  echo ""
  echo "NEXT MANUAL STEP (required once):"
  echo "  1. Copy docker-compose.yml from the repo into $BASE/"
  echo "  2. cp $BASE/.env.example $BASE/.env and fill in the REPLACE_ values"
  echo "     (Generate ENCRYPTION_SECRET once and back it up!)"
  echo "  3. Add to $BASE/.env: COMPOSE_FILE=docker-compose.yml:docker/docker-compose.linux.yml"
  echo "  4. Verify bindings BEFORE starting:"
  echo "       cd $BASE && docker compose config | grep -A4 -E 'ports:|volumes:'"
  echo "  5. Start stack: cd $BASE && docker compose up -d"
fi

echo "==> Running offline unit tests (no DB or API keys required)"
"$BASE/venv/bin/python" "$BASE/tests/test_report_offline.py"

echo ""
echo "Setup complete! See README.md for Azure DevOps PAT, DORA toggle, Teams Workflows, and cron setup."
