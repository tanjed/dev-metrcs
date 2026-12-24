#!/usr/bin/env bash
# Creates (or resets) the read-only MySQL user Grafana uses. Run it once the stack is up and azure-sync has started, and again
# after an update that adds tables, or if GRAFANA_DB_PASSWORD changes.
# Anyone who can edit a Grafana panel can read what this user can read, so it gets the dashboard tables only:
# not `person` (e-mail addresses) and not the webhook and job bookkeeping.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
password="$(grep '^GRAFANA_DB_PASSWORD=' .env | cut -d= -f2- | tr -d "'\"")"
{
  echo "CREATE USER IF NOT EXISTS 'grafana_ro'@'%' IDENTIFIED BY '$password';"
  echo "ALTER USER 'grafana_ro'@'%' IDENTIFIED BY '$password';"
  echo "REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'grafana_ro'@'%';"
  for table in pr pr_comment pr_label work_item work_item_pr pr_ready review_request review_job review_finding comment_grade; do
    echo "GRANT SELECT ON \`${MYSQL_DATABASE:-lake}\`.\`$table\` TO 'grafana_ro'@'%';"
  done
} | docker compose exec -T mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" 2>/dev/null'
echo "grafana_ro ready (SELECT on the dashboard tables only)"
