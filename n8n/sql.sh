#!/usr/bin/env bash
# Run SQL against the report MySQL: n8n/sql.sh < file.sql   (or: n8n/sql.sh -e 'select 1')
cd "$(dirname "$0")/.." && docker compose exec -T mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" lake "$@" 2>&1 | grep -v "Using a password"' -- "$@"
