WITH
params AS (SELECT 15 AS win, 45 AS lookback, 1000 AS oversized, 4 AS stale_bd, 30 AS max_gap, UTC_TIMESTAMP(3) AS now_ts),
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
repo_alias AS (SELECT id, CONCAT('REPO_', LPAD(DENSE_RANK() OVER (ORDER BY id), 2, '0')) AS alias FROM (SELECT DISTINCT base_repo_id AS id FROM pull_requests) r),
nums AS (SELECT 1 AS k UNION SELECT 2 UNION SELECT 3 UNION SELECT 4 UNION SELECT 5 UNION SELECT 6),
prs0 AS (
  SELECT pr.id, pr.base_repo_id AS repo_id, pr.pull_request_key AS pr_key,
         COALESCE(NULLIF(pr.author_name,''), pr.author_id) AS author,
         COALESCE(REGEXP_REPLACE(pr.head_ref,'^refs/heads/',''),'') AS head,
         COALESCE(REGEXP_REPLACE(pr.base_ref,'^refs/heads/',''),'') AS base,
         UPPER(pr.status) AS status, COALESCE(pr.title,'') AS title, COALESCE(pr.is_draft,0) AS is_draft,
         pr.created_date, pr.merged_date, pr.closed_date,
         COALESCE(NULLIF(COALESCE(pr.additions,0) + COALESCE(pr.deletions,0), 0), cs.loc, 0) AS loc
  FROM pull_requests pr CROSS JOIN params p
  LEFT JOIN (SELECT prc.pull_request_id, SUM(COALESCE(c.additions,0) + COALESCE(c.deletions,0)) AS loc
             FROM pull_request_commits prc JOIN commits c ON c.sha = prc.commit_sha GROUP BY prc.pull_request_id) cs ON cs.pull_request_id = pr.id
  WHERE pr.created_date >= p.now_ts - INTERVAL p.lookback DAY
     OR pr.status = 'OPEN' OR pr.merged_date >= p.now_ts - INTERVAL p.lookback DAY
     OR pr.closed_date >= p.now_ts - INTERVAL p.lookback DAY
),
prs AS (
  SELECT x.*,
    REGEXP_LIKE(x.head, '^(main|master|develop|dev|staging|qa|uat)$|^(release|epic)/', 'i') AS ignored,
    (REGEXP_LIKE(x.head, '^(hotfix/|fix/prod-|emergency/|rollback/)', 'i')
      OR REGEXP_LIKE(x.title, '\\b(hotfix|prod[-_\\s]?fix|emergency[-_\\s]?fix|rollback[-_\\s]?fix|urgent[-_\\s]?fix)\\b', 'i')) AS is_hotfix,
    EXISTS (SELECT 1 FROM pull_request_labels l WHERE l.pull_request_id = x.id
            AND LOWER(l.label_name) IN ('post-rollback','rollback','aws-rollback')) AS explicit_rb
  FROM prs0 x
  WHERE x.author IS NOT NULL
    AND NOT REGEXP_LIKE(x.author, '(bot|pipeline|azure-pipelines|dependabot|renovate|microsoft\\.visualstudio|project collection build service)', 'i')
),
prior AS (
  SELECT c.id AS pr_id, p.id AS prior_id, p.author AS root_author, p.pr_key AS prior_key, p.merged_date AS prior_merged,
         ROW_NUMBER() OVER (PARTITION BY c.id ORDER BY p.merged_date ASC) AS rn_first,
         ROW_NUMBER() OVER (PARTITION BY c.id ORDER BY p.merged_date DESC) AS rn_last,
         COUNT(*) OVER (PARTITION BY c.id) AS prior_cnt
  FROM prs c
  JOIN prs p ON p.repo_id = c.repo_id AND p.head = c.head AND p.base = c.base
            AND p.status = 'MERGED' AND p.id <> c.id AND p.merged_date < c.created_date
            AND TIMESTAMPDIFF(SECOND, p.merged_date, c.created_date) / 86400 <= (SELECT max_gap FROM params)
  WHERE c.head <> '' AND NOT c.ignored AND NOT p.ignored
),
linked AS (
  SELECT m.*, COALESCE(f.prior_cnt,0) AS prior_cnt, f.prior_id AS root_id, f.prior_key AS root_pr_key, f.root_author,
         ROUND(TIMESTAMPDIFF(SECOND, l.prior_merged, m.created_date) / 86400, 1) AS gap_days
  FROM prs m
  LEFT JOIN prior f ON f.pr_id = m.id AND f.rn_first = 1
  LEFT JOIN prior l ON l.pr_id = m.id AND l.rn_last = 1
),
merged_win AS (
  SELECT l.* FROM linked l, params p
  WHERE l.status = 'MERGED' AND l.merged_date >= p.now_ts - INTERVAL p.win DAY
)

SELECT ra2.alias AS repo,
  m.pr_key, pa.alias AS author,
  CASE WHEN m.explicit_rb THEN 'explicit_post_rollback'
       WHEN m.prior_cnt > 0 AND m.is_hotfix THEN 'same_branch+hotfix'
       WHEN m.prior_cnt > 0 THEN 'same_branch_repeat' ELSE 'unlinked_hotfix' END AS signal_type,
  m.head AS branch, m.root_pr_key, ra.alias AS root_author,
  CASE WHEN m.prior_cnt > 0 THEN m.prior_cnt END AS rework_cycle_seq, m.gap_days AS days_since_prev_merge
FROM merged_win m
JOIN people pa ON pa.name = m.author
JOIN repo_alias ra2 ON ra2.id = m.repo_id
LEFT JOIN people ra ON ra.name = m.root_author
WHERE m.prior_cnt > 0 OR m.is_hotfix OR m.explicit_rb
ORDER BY m.merged_date;
