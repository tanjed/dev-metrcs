WITH
params AS (SELECT 15 AS win, UTC_TIMESTAMP(3) AS now_ts),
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
repo_alias AS (SELECT id, CONCAT('REPO_', LPAD(DENSE_RANK() OVER (ORDER BY id), 2, '0')) AS alias FROM (SELECT DISTINCT repo AS id FROM pr) r),
t AS (
  SELECT w.*,
    (w.state_category = 'DONE' AND w.closed_at >= p.now_ts - INTERVAL p.win DAY) AS done_in_win,
    EXISTS (SELECT 1 FROM work_item_pr l JOIN pr ON pr.pr_id = l.pr_id WHERE l.work_item_id = w.id AND pr.status = 'MERGED') AS has_merged_pr
  FROM work_item w CROSS JOIN params p
  WHERE w.assignee IS NOT NULL
)
SELECT pa.alias AS dev,
  SUM(t.done_in_win) AS tickets_done,
  SUM(t.done_in_win AND t.type = 'Bug') AS bugs_done,
  SUM(t.state_category = 'DOING') AS in_progress,
  SUM(t.state_category = 'TODO') AS not_started,
  COALESCE(SUM(CASE WHEN t.done_in_win THEN t.points END), 0) AS points_done,
  ROUND(AVG(CASE WHEN t.done_in_win AND t.activated_at IS NOT NULL AND t.closed_at >= t.activated_at
                 THEN TIMESTAMPDIFF(MINUTE, t.activated_at, t.closed_at) / 1440 END), 1) AS avg_cycle_days,
  SUM(t.done_in_win AND NOT t.has_merged_pr) AS done_without_merged_pr,
  SUM(t.state_category <> 'DONE' AND t.has_merged_pr) AS open_with_merged_pr
FROM t JOIN people pa ON pa.name = t.assignee
GROUP BY pa.alias
HAVING SUM(t.done_in_win) + SUM(t.state_category <> 'DONE') > 0
ORDER BY pa.alias;
