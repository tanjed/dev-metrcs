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
,
cm AS (
  SELECT CONCAT(pc.thread_id, '-', pc.comment_id) AS id, pc.pr_id AS pull_request_id, pc.created_at AS created_date,
         pc.author AS reviewer,
         LEFT(TRIM(REGEXP_REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(
           pc.body,
           '(?s)```.*?```', '[CODE_BLOCK]'),
           'https?://\\S+', '[URL]'),
           '[\\w.+-]+@[\\w-]+\\.[\\w.-]+', '[EMAIL]'),
           '\\b(?:[0-9]{1,3}\\.){3}[0-9]{1,3}\\b', '[IP]'),
           '@[\\w.-]+', '[MENTION]'),
           '\\s+', ' ')), p.max_chars) AS text
  FROM pr_comment pc
  JOIN pr ON pr.pr_id = pc.pr_id, params p
  WHERE pc.created_at >= p.now_ts - INTERVAL p.lookback DAY AND TRIM(COALESCE(pc.body,'')) <> ''
    AND LOWER(COALESCE(pc.author,'')) <> LOWER(COALESCE(pr.author,''))
    AND (pc.created_at >= p.now_ts - INTERVAL p.win DAY OR EXISTS (  -- older comments only for PRs that are the root of in-window rework
          SELECT 1 FROM pr p2 WHERE p2.repo = pr.repo AND p2.source_branch = pr.source_branch AND p2.target_branch = pr.target_branch
            AND p2.pr_id <> pr.pr_id AND p2.status = 'MERGED' AND p2.merged_at >= p.now_ts - INTERVAL p.win DAY AND p2.created_at > pr.merged_at
            AND NOT REGEXP_LIKE(COALESCE(pr.source_branch,''), '^(main|master|develop|dev|staging|qa|uat)$|^(release|epic)/', 'i')))
    AND NOT REGEXP_LIKE(COALESCE(pc.author,''),
        '(bot|pipeline|azure-pipelines|dependabot|renovate|microsoft\\.visualstudio|project collection build service)', 'i')
)
SELECT pr.pr_id AS pr_key, ra.alias AS repo, pa.alias AS pr_author,
       pr.files_changed AS pr_size_files, pr.status AS pr_status,
       MAX(cm.created_date >= p.now_ts - INTERVAL p.win DAY) AS has_in_window_comment,
       JSON_ARRAYAGG(JSON_OBJECT('id', cm.id, 'reviewer', rv.alias, 'text', cm.text,
                                 'in_window', cm.created_date >= p.now_ts - INTERVAL p.win DAY)) AS comments
FROM cm
JOIN pr ON pr.pr_id = cm.pull_request_id
JOIN repo_alias ra ON ra.id = pr.repo
LEFT JOIN people pa ON pa.name = pr.author
JOIN people rv ON rv.name = cm.reviewer, params p
GROUP BY pr.pr_id, ra.alias, pa.alias, pr.files_changed, pr.status
ORDER BY pr.pr_id;
