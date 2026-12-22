WITH
params AS (SELECT 15 AS win, 45 AS lookback, 800 AS max_chars, UTC_TIMESTAMP(3) AS now_ts),
-- Shared alias CTE. MUST be identical (copy) in metrics_*.sql and threads.sql / alias_map.sql.
-- Real name -> stable alias DEV_nn (ordered by name). Bots excluded.
people AS (
  SELECT name, CONCAT('DEV_', LPAD(DENSE_RANK() OVER (ORDER BY name), 2, '0')) AS alias
  FROM (
    SELECT DISTINCT COALESCE(NULLIF(author_name,''), author_id) AS name FROM pull_requests
    UNION
    SELECT DISTINCT COALESCE(NULLIF(full_name,''), NULLIF(user_name,''), id) FROM accounts
  ) n
  WHERE name IS NOT NULL AND name <> ''
    AND NOT REGEXP_LIKE(name, '(bot|pipeline|azure-pipelines|dependabot|renovate|microsoft\\.visualstudio|project collection build service)', 'i')
),
repo_alias AS (SELECT id, CONCAT('REPO_', LPAD(DENSE_RANK() OVER (ORDER BY id), 2, '0')) AS alias FROM (SELECT DISTINCT base_repo_id AS id FROM pull_requests) r)

SELECT alias, name AS real_name, 'developer' AS kind FROM people
UNION ALL
SELECT ra.alias, COALESCE(MAX(r.name), ra.id), 'repo' FROM repo_alias ra LEFT JOIN repos r ON r.id = ra.id GROUP BY ra.alias, ra.id;
