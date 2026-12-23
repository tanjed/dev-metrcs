WITH
params AS (SELECT 15 AS win, 45 AS lookback, 30 AS oversized_files, 4 AS stale_bd, 30 AS max_gap, UTC_TIMESTAMP(3) AS now_ts),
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
nums AS (SELECT 1 AS k UNION SELECT 2 UNION SELECT 3 UNION SELECT 4 UNION SELECT 5 UNION SELECT 6),
prs0 AS (
  SELECT pr.pr_id AS id, pr.repo AS repo_id, pr.pr_id AS pr_key, pr.author,
         COALESCE(pr.source_branch,'') AS head, COALESCE(pr.target_branch,'') AS base,
         pr.status, COALESCE(pr.title,'') AS title, pr.is_draft,
         pr.created_at AS created_date, pr.merged_at AS merged_date, pr.closed_at AS closed_date,
         pr.first_review_at, pr.files_changed AS files
  FROM pr CROSS JOIN params p
  WHERE pr.created_at >= p.now_ts - INTERVAL p.lookback DAY
     OR pr.merged_at >= p.now_ts - INTERVAL p.lookback DAY  -- open PRs older than the lookback are ignored on purpose (years-old stale PRs would swamp the report)
     OR pr.closed_at >= p.now_ts - INTERVAL p.lookback DAY
),
prs AS (
  SELECT x.*,
    REGEXP_LIKE(x.head, '^(main|master|develop|dev|staging|qa|uat)$|^(release|epic)/', 'i') AS ignored,
    (REGEXP_LIKE(x.head, '^(hotfix/|fix/prod-|emergency/|rollback/)', 'i')
      OR REGEXP_LIKE(x.title, '\\b(hotfix|prod[-_\\s]?fix|emergency[-_\\s]?fix|rollback[-_\\s]?fix|urgent[-_\\s]?fix)\\b', 'i')) AS is_hotfix,
    EXISTS (SELECT 1 FROM pr_label l WHERE l.pr_id = x.id
            AND LOWER(l.label) IN ('post-rollback','rollback','aws-rollback')) AS explicit_rb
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

SELECT 'oversized' AS flag, m.pr_key, pa.alias AS author, CONCAT(m.files, ' files changed') AS detail
FROM merged_win m JOIN people pa ON pa.name = m.author, params p
WHERE m.files >= p.oversized_files AND NOT (m.prior_cnt > 0)
UNION ALL
SELECT 'stale', l.pr_key, pa.alias,
  CONCAT('Open ', (DATEDIFF(p.now_ts, l.created_date) DIV 7) * 5 +
   (SELECT COUNT(*) FROM nums n WHERE n.k <= DATEDIFF(p.now_ts, l.created_date) MOD 7
      AND (WEEKDAY(l.created_date) + n.k) MOD 7 < 5), ' business days')
FROM linked l JOIN people pa ON pa.name = l.author, params p
WHERE l.status = 'OPEN' AND l.is_draft = 0
  AND (DATEDIFF(p.now_ts, l.created_date) DIV 7) * 5 +
   (SELECT COUNT(*) FROM nums n WHERE n.k <= DATEDIFF(p.now_ts, l.created_date) MOD 7
      AND (WEEKDAY(l.created_date) + n.k) MOD 7 < 5) >= p.stale_bd;
