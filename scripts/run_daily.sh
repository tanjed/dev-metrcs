#!/usr/bin/env bash
set -euo pipefail

# Daily DevLake sync + N-day Teams report gate (designed for InstaBox Free VM).
# Triggered externally once a day via cron-job.org or Cloudflare Worker Cron Trigger.
#
# Flags:
#   --force      Ignore N-day gate and run + post report today
#   --dry-run    Run report & generate Markdown/JSON/Cards locally without posting to Teams
#   --sync-only  Sync DevLake blueprint and exit without generating a report

# Default BASE = repo root (works on Linux + macOS); /data/devlake on InstaBox via BASE_DIR.
SCRIPT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE="${BASE_DIR:-$SCRIPT_ROOT}"
ENV_FILE="$BASE/config/pipeline.env"
[[ ! -f "$ENV_FILE" && -f "$BASE/scripts/pipeline.env" ]] && ENV_FILE="$BASE/scripts/pipeline.env"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "[FATAL] Missing $BASE/config/pipeline.env"
  exit 1
fi

set -a
source "$ENV_FILE"
set +a

# One source of truth for DB creds: repo .env (MYSQL_USER / MYSQL_PASSWORD).
if [[ -f "$BASE/.env" ]]; then
  for k in MYSQL_USER MYSQL_PASSWORD; do
    v=$(grep -E "^$k=" "$BASE/.env" | tail -n1 | cut -d= -f2- || true)
    [[ -n "$v" ]] && export "$k=$v"
  done
  export MYSQL_PASS="${MYSQL_PASSWORD:-${MYSQL_PASS:-}}"
fi

# Paths derive from BASE unless pipeline.env overrides them.
export STATE_DIR="${STATE_DIR:-$BASE/state}"
export LOGS_DIR="${LOGS_DIR:-$BASE/logs}"
export REPORTS_DIR="${REPORTS_DIR:-$BASE/reports}"
export RUBRIC_PATH="${RUBRIC_PATH:-$BASE/config/review_rubric.yaml}"
export CONTEXT_NOTES_FILE="${CONTEXT_NOTES_FILE:-$BASE/config/context_notes.txt}"
mkdir -p "$STATE_DIR" "$LOGS_DIR" "$REPORTS_DIR"

STATE_FILE="$STATE_DIR/last_report_date.txt"
LOCK_FILE="$STATE_DIR/run_daily.lock"
LOG_FILE="$LOGS_DIR/daily.log"

FORCE=0
DRY_RUN=0
SYNC_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=1 ;;
    --dry-run) DRY_RUN=1 ;;
    --sync-only) SYNC_ONLY=1 ;;
    *) echo "Unknown flag: $arg"; exit 2 ;;
  esac
done

# Prevent overlapping runs
# flock is absent on macOS, so use an atomic mkdir lock (portable).
LOCK_DIR="$STATE_DIR/run_daily.lock.d"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  OLD_PID=$(cat "$LOCK_DIR/pid" 2>/dev/null || true)
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    echo "[$(date -u '+%F %T UTC')] Another run is already in progress. Exiting."
    exit 0
  fi
  rm -rf "$LOCK_DIR"; mkdir "$LOCK_DIR"
fi
echo $$ > "$LOCK_DIR/pid"
trap 'rm -rf "$LOCK_DIR"' EXIT

# Simple log cap so InstaBox Free's 20 GiB disk never fills up
MAX_LOG_BYTES="${MAX_LOG_BYTES:-5242880}"
if [[ -f "$LOG_FILE" ]]; then
  LOG_SIZE=$(wc -c < "$LOG_FILE" | tr -d ' ')
  if (( LOG_SIZE > MAX_LOG_BYTES )); then
    # truncate in place: callers hold the file open with >>, mv would orphan their fd
    tail -n 2000 "$LOG_FILE" > "${LOG_FILE}.tmp" && cat "${LOG_FILE}.tmp" > "$LOG_FILE" && rm -f "${LOG_FILE}.tmp"
  fi
fi

notify_failure() {
  local msg="$1"
  if [[ -n "${TEAMS_WEBHOOK_URL:-}" && "$DRY_RUN" -eq 0 ]]; then
    local payload
    payload=$(MSG="$msg" python3 - <<'PY'
import json, os
card = {
    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
    "type": "AdaptiveCard",
    "version": "1.5",
    "body": [
        {"type": "TextBlock", "text": "DevLake PR Inspector Alert", "weight": "Bolder", "color": "Attention", "wrap": True},
        {"type": "TextBlock", "text": os.environ["MSG"], "wrap": True, "size": "Small"},
    ],
}
print(json.dumps({
    "type": "message",
    "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}],
}))
PY
)
    curl -sf -X POST "$TEAMS_WEBHOOK_URL" -H "Content-Type: application/json" -d "$payload" >/dev/null || true
  fi
}

echo "[$(date -u '+%F %T UTC')] Starting daily DevLake sync (force=$FORCE, dry_run=$DRY_RUN, sync_only=$SYNC_ONLY)..."

# Disk check & light image prune if /data exceeds threshold
DISK_PCT=$(df -P "$BASE" | awk 'NR==2 {gsub("%",""); print $5}')
if (( DISK_PCT >= ${DISK_WARN_PCT:-85} )); then
  echo "[WARN] Disk usage on $BASE is ${DISK_PCT}%. Running docker image prune -f..."
  docker image prune -f || true
fi

cd "$BASE"
if ! docker compose up -d; then
  notify_failure "docker compose up -d failed on $(hostname). Is Docker running?"
  echo "[ERROR] docker compose up failed"
  exit 1
fi

# Wait up to 90s for DevLake API readiness
READY=0
for _ in $(seq 1 18); do
  if curl -sf --max-time 5 "${DEVLAKE_API_URL%/}/ping" >/dev/null 2>&1; then
    READY=1
    break
  fi
  sleep 5
done
if (( READY == 0 )); then
  notify_failure "DevLake API (${DEVLAKE_API_URL}) did not respond to /ping within 90s."
  echo "[ERROR] DevLake /ping timed out."
  exit 1
fi

FULL_SYNC="${DEVLAKE_FULL_SYNC:-false}"
PIPELINE_JSON=$(curl -sf --max-time 30 -X POST "${DEVLAKE_API_URL%/}/blueprints/${DEVLAKE_BLUEPRINT_ID}/trigger" \
  -H "Content-Type: application/json" \
  -d "{\"skipCollectors\": false, \"fullSync\": ${FULL_SYNC}}") || PIPELINE_JSON=""
PIPELINE_ID=$(echo "$PIPELINE_JSON" | python3 -c "import sys, json; print(json.load(sys.stdin)['id'])" 2>/dev/null || true)
if [[ -z "$PIPELINE_ID" ]]; then
  notify_failure "Could not trigger DevLake blueprint #${DEVLAKE_BLUEPRINT_ID} (missing blueprint/connection/PAT, or already running)."
  echo "[ERROR] Blueprint trigger failed: ${PIPELINE_JSON:-no response}"
  exit 1
fi
echo "Triggered DevLake pipeline #$PIPELINE_ID"

POLL_ITERS=$(( ${DEVLAKE_POLL_MAX_MINUTES:-25} * 6 ))
STATUS=""
for _ in $(seq 1 "$POLL_ITERS"); do
  # tolerate a transient failure in one poll iteration
  STATUS=$(curl -sf --max-time 15 "${DEVLAKE_API_URL%/}/pipelines/${PIPELINE_ID}" | python3 -c "import sys, json; print(json.load(sys.stdin).get('status', ''))" 2>/dev/null || true)
  echo "  Pipeline #$PIPELINE_ID status: $STATUS"
  case "$STATUS" in
    TASK_COMPLETED) break ;;
    TASK_PARTIAL)
      if [[ "${ALLOW_PARTIAL_SYNC:-false}" == "true" ]]; then
        echo "[WARN] Allowing TASK_PARTIAL per ALLOW_PARTIAL_SYNC=true"
        break
      fi
      notify_failure "DevLake Blueprint #${DEVLAKE_BLUEPRINT_ID} pipeline #${PIPELINE_ID} ended with TASK_PARTIAL."
      exit 1
      ;;
    TASK_FAILED|TASK_CANCELLED)
      notify_failure "DevLake Blueprint #${DEVLAKE_BLUEPRINT_ID} pipeline #${PIPELINE_ID} ended with ${STATUS}."
      exit 1
      ;;
  esac
  sleep 10
done

if [[ "$STATUS" != "TASK_COMPLETED" && "$STATUS" != "TASK_PARTIAL" ]]; then
  notify_failure "Timed out waiting for DevLake pipeline #${PIPELINE_ID} (last status: ${STATUS})."
  echo "[ERROR] Timed out waiting for pipeline #$PIPELINE_ID"
  exit 1
fi

if (( SYNC_ONLY == 1 )); then
  echo "[$(date -u '+%F %T UTC')] Sync complete (--sync-only)."
  exit 0
fi

# N-day report gate (evaluated in configured timezone date)
TODAY=$(TZ="${TIMEZONE:-Asia/Dhaka}" date '+%Y-%m-%d')
N_DAYS="${REPORT_EVERY_N_DAYS:-15}"
DUE=0
if (( FORCE == 1 || DRY_RUN == 1 )) || [[ ! -f "$STATE_FILE" ]]; then
  DUE=1
else
  LAST_DATE=$(tr -d '[:space:]' < "$STATE_FILE")
  DIFF_DAYS=$(python3 -c "from datetime import date; print((date.fromisoformat('$TODAY') - date.fromisoformat('$LAST_DATE')).days)")
  echo "Days since last Teams post ($LAST_DATE -> $TODAY): $DIFF_DAYS / $N_DAYS"
  if (( DIFF_DAYS >= N_DAYS )); then
    DUE=1
  fi
fi

if (( DUE == 1 )); then
  REPORT_ARGS=()
  (( DRY_RUN == 1 )) && REPORT_ARGS+=(--dry-run)
  echo "Running report_and_post.py ${REPORT_ARGS[*]-}..."
  PY="$BASE/venv/bin/python"
  [[ -x "$PY" ]] || PY="$(command -v python3)"
  # ${arr[@]+...} guard: empty array + set -u errors on macOS bash 3.2
  if ! "$PY" "$BASE/scripts/report_and_post.py" ${REPORT_ARGS[@]+"${REPORT_ARGS[@]}"}; then
    notify_failure "DevLake sync succeeded (#${PIPELINE_ID}), but report_and_post.py failed. Will retry next run."
    exit 1
  fi
  if (( DRY_RUN == 0 )); then
    echo "$TODAY" > "$STATE_FILE"
    echo "Updated $STATE_FILE -> $TODAY"
  else
    echo "Dry run complete; did NOT update $STATE_FILE."
  fi
else
  echo "Report not due yet ($DIFF_DAYS < $N_DAYS). Daily sync complete."
fi
