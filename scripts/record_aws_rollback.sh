#!/usr/bin/env bash
set -euo pipefail

# Optional helper: call this from your AWS snapshot rollback script/runbook
# to record REAL rollback incidents inside Apache DevLake (unlocks real DORA
# Change Failure Rate & MTTR instead of relying solely on branch/hotfix proxies).
#
# DEVLAKE_WEBHOOK_URL = DevLake webhook base, e.g. http://127.0.0.1:8080/plugins/webhook/<connection_id>
# Usage:
#   ./record_aws_rollback.sh <incident_id> <title> [TRIGGERED|RESOLVED]
# Example:
#   ./record_aws_rollback.sh INC-2026-1222 "AWS snapshot rollback: orders-api" TRIGGERED
#   ./record_aws_rollback.sh INC-2026-1222 "AWS snapshot rollback: orders-api" RESOLVED

BASE="${BASE_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
if [[ -f "$BASE/config/pipeline.env" ]]; then
  set -a
  source "$BASE/config/pipeline.env"
  set +a
fi

WEBHOOK_URL="${DEVLAKE_WEBHOOK_URL:-}"
if [[ -z "$WEBHOOK_URL" ]]; then
  echo "ERROR: Set DEVLAKE_WEBHOOK_URL in $BASE/config/pipeline.env first."
  exit 1
fi

INCIDENT_ID="${1:?Missing incident_id}"
TITLE="${2:?Missing title}"
STATUS="${3:-TRIGGERED}"
NOW_ISO="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"

if [[ "$STATUS" == "RESOLVED" ]]; then
  # DevLake computes resolution date / lead time (MTTR) itself on close.
  echo "Closing incident $INCIDENT_ID in DevLake..."
  curl -sf --max-time 30 -X POST "${WEBHOOK_URL%/}/issue/${INCIDENT_ID}/close"
  echo ""; echo "Done."; exit 0
fi

PAYLOAD=$(INCIDENT_ID="$INCIDENT_ID" TITLE="$TITLE" NOW_ISO="$NOW_ISO" python3 - <<'PY'
import json, os
print(json.dumps({
    "issueKey": os.environ["INCIDENT_ID"],
    "title": os.environ["TITLE"],
    "description": "Recorded via record_aws_rollback.sh (AWS snapshot rollback).",
    "status": "TODO",
    "originalStatus": "TRIGGERED",
    "type": "INCIDENT",
    "createdDate": os.environ["NOW_ISO"],
}))
PY
)

echo "Sending incident event to DevLake webhook..."
curl -sf --max-time 30 -X POST "${WEBHOOK_URL%/}/issues" -H "Content-Type: application/json" -d "$PAYLOAD"
echo ""
echo "Done."
