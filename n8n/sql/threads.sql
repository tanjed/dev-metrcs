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
,
cm AS (
  SELECT pc.id, pc.pull_request_id, pc.created_date,
         COALESCE(NULLIF(a.full_name,''), NULLIF(a.user_name,''), pc.account_id) AS reviewer,
         LEFT(TRIM(REGEXP_REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(REGEXP_REPLACE(
           pc.body,
           '(?s)```.*?```', '[CODE_BLOCK]'),
           'https?://\\S+', '[URL]'),
           '[\\w.+-]+@[\\w-]+\\.[\\w.-]+', '[EMAIL]'),
           '\\b(?:[0-9]{1,3}\\.){3}[0-9]{1,3}\\b', '[IP]'),
           '@[\\w.-]+', '[MENTION]'),
           '\\s+', ' ')), p.max_chars) AS text
  FROM pull_request_comments pc
  JOIN pull_requests pr ON pr.id = pc.pull_request_id
  LEFT JOIN accounts a ON a.id = pc.account_id, params p
  WHERE pc.created_date >= p.now_ts - INTERVAL p.lookback DAY AND TRIM(COALESCE(pc.body,'')) <> ''
    AND COALESCE(pc.account_id,'') <> COALESCE(pr.author_id,'')
    AND LOWER(COALESCE(NULLIF(a.full_name,''), NULLIF(a.user_name,''), pc.account_id, '')) <> LOWER(COALESCE(pr.author_name,''))
    AND (pc.created_date >= p.now_ts - INTERVAL p.win DAY OR EXISTS (  -- older comments only for PRs that are the root of in-window rework
          SELECT 1 FROM pull_requests p2 WHERE p2.base_repo_id = pr.base_repo_id AND p2.head_ref = pr.head_ref AND p2.base_ref = pr.base_ref
            AND p2.id <> pr.id AND p2.status = 'MERGED' AND p2.merged_date >= p.now_ts - INTERVAL p.win DAY AND p2.created_date > pr.merged_date
            AND NOT REGEXP_LIKE(REGEXP_REPLACE(pr.head_ref,'^refs/heads/',''), '^(main|master|develop|dev|staging|qa|uat)$|^(release|epic)/', 'i')))
    AND NOT REGEXP_LIKE(COALESCE(NULLIF(a.full_name,''), NULLIF(a.user_name,''), pc.account_id),
        '(bot|pipeline|azure-pipelines|dependabot|renovate|microsoft\\.visualstudio|project collection build service)', 'i')
)
SELECT pr.pull_request_key AS pr_key, ra.alias AS repo, pa.alias AS pr_author,
       COALESCE(NULLIF(COALESCE(pr.additions,0) + COALESCE(pr.deletions,0), 0), cs.loc, 0) AS pr_size_loc, UPPER(pr.status) AS pr_status,
       MAX(cm.created_date >= p.now_ts - INTERVAL p.win DAY) AS has_in_window_comment,
       JSON_ARRAYAGG(JSON_OBJECT('id', cm.id, 'reviewer', rv.alias, 'text', cm.text,
                                 'in_window', cm.created_date >= p.now_ts - INTERVAL p.win DAY)) AS comments
FROM cm
JOIN pull_requests pr ON pr.id = cm.pull_request_id
LEFT JOIN (SELECT prc.pull_request_id, SUM(COALESCE(c.additions,0) + COALESCE(c.deletions,0)) AS loc FROM pull_request_commits prc JOIN commits c ON c.sha = prc.commit_sha GROUP BY prc.pull_request_id) cs ON cs.pull_request_id = pr.id
JOIN repo_alias ra ON ra.id = pr.base_repo_id
LEFT JOIN people pa ON pa.name = COALESCE(NULLIF(pr.author_name,''), pr.author_id)
JOIN people rv ON rv.name = cm.reviewer, params p
GROUP BY pr.id, pr.pull_request_key, ra.alias, pa.alias, pr.additions, pr.deletions, cs.loc, pr.status, pr.author_name, pr.author_id
ORDER BY pr.pull_request_key;
