#!/usr/bin/env bash
# Creates (or resets) the read-only MySQL user Grafana uses. Run once after the stack is up, and again if GRAFANA_DB_PASSWORD changes.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
docker compose exec -T mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" 2>/dev/null' <<SQL
CREATE USER IF NOT EXISTS 'grafana_ro'@'%' IDENTIFIED BY '$(grep '^GRAFANA_DB_PASSWORD=' .env | cut -d= -f2- | tr -d "'\"")';
ALTER USER 'grafana_ro'@'%' IDENTIFIED BY '$(grep '^GRAFANA_DB_PASSWORD=' .env | cut -d= -f2- | tr -d "'\"")';
GRANT SELECT ON \`${MYSQL_DATABASE:-lake}\`.* TO 'grafana_ro'@'%';
SQL
echo "grafana_ro ready (SELECT only)"
