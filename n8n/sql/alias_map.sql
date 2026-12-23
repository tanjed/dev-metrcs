WITH
params AS (SELECT 15 AS win, 45 AS lookback, 800 AS max_chars, UTC_TIMESTAMP(3) AS now_ts),
-- Shared alias CTE. MUST be identical (copy) in metrics_*.sql and threads.sql / alias_map.sql.
-- Real name -> stable alias DEV_nn (ordered by name). Bots excluded.
people AS (
  SELECT name, CONCAT('DEV_', LPAD(DENSE_RANK() OVER (ORDER BY name), 2, '0')) AS alias
  FROM (
    SELECT DISTINCT author AS name FROM pr
    UNION
    SELECT DISTINCT author FROM pr_comment
    UNION
    SELECT DISTINCT assignee FROM work_item
  ) n
  WHERE name IS NOT NULL AND name <> ''
    AND NOT REGEXP_LIKE(name, '(bot|pipeline|azure-pipelines|dependabot|renovate|microsoft\\.visualstudio|project collection build service)', 'i')
),
repo_alias AS (SELECT id, CONCAT('REPO_', LPAD(DENSE_RANK() OVER (ORDER BY id), 2, '0')) AS alias FROM (SELECT DISTINCT repo AS id FROM pr) r)

SELECT alias, name AS real_name, 'developer' AS kind FROM people
UNION ALL
SELECT alias, id, 'repo' FROM repo_alias;
