-- Reusable Apache DevLake (MySQL `lake`) SQL queries for custom Grafana panels.
-- Default window: last 15 days. Replace `INTERVAL 15 DAY` as needed.

-- 1. PR Counts by Author (Merged, Open, Abandoned)
SELECT
    COALESCE(NULLIF(pr.author_name, ''), pr.author_id) AS author,
    SUM(CASE WHEN pr.status = 'MERGED' AND pr.merged_date >= UTC_TIMESTAMP() - INTERVAL 15 DAY THEN 1 ELSE 0 END) AS merged_15d,
    SUM(CASE WHEN pr.status = 'OPEN' THEN 1 ELSE 0 END) AS currently_open,
    SUM(CASE WHEN pr.status = 'CLOSED' AND pr.closed_date >= UTC_TIMESTAMP() - INTERVAL 15 DAY THEN 1 ELSE 0 END) AS abandoned_15d
FROM pull_requests pr
GROUP BY author
ORDER BY merged_15d DESC, currently_open DESC;

-- 2. Oversized PRs (>= 1,000 raw lines added + deleted) merged in last 15 days
SELECT
    pr.base_repo_id,
    pr.pull_request_key,
    COALESCE(NULLIF(pr.author_name, ''), pr.author_id) AS author,
    pr.title,
    SUM(COALESCE(c.additions, 0)) AS additions,
    SUM(COALESCE(c.deletions, 0)) AS deletions,
    SUM(COALESCE(c.additions, 0) + COALESCE(c.deletions, 0)) AS total_raw_loc,
    pr.merged_date,
    pr.url
FROM pull_requests pr
JOIN pull_request_commits prc ON pr.id = prc.pull_request_id
JOIN commits c ON prc.commit_sha = c.sha
WHERE pr.status = 'MERGED'
  AND pr.merged_date >= UTC_TIMESTAMP() - INTERVAL 15 DAY
GROUP BY pr.id, pr.base_repo_id, pr.pull_request_key, author, pr.title, pr.merged_date, pr.url
HAVING total_raw_loc >= 1000
ORDER BY total_raw_loc DESC;

-- 3. Stale Active Open PRs (older than 5 calendar days; tweak for business days)
SELECT
    pr.base_repo_id,
    pr.pull_request_key,
    COALESCE(NULLIF(pr.author_name, ''), pr.author_id) AS author,
    pr.title,
    DATEDIFF(UTC_TIMESTAMP(), pr.created_date) AS age_days,
    pr.created_date,
    pr.url
FROM pull_requests pr
WHERE pr.status = 'OPEN'
  AND pr.created_date <= UTC_TIMESTAMP() - INTERVAL 5 DAY
ORDER BY age_days DESC;

-- 4. Post-Merge Rework Proxy: Same-Branch Repeat PRs (45-day lookback)
SELECT
    curr.base_repo_id,
    curr.head_ref,
    curr.base_ref,
    curr.pull_request_key AS repeat_pr,
    COALESCE(NULLIF(curr.author_name, ''), curr.author_id) AS repeat_author,
    prev.pull_request_key AS prior_pr,
    COALESCE(NULLIF(prev.author_name, ''), prev.author_id) AS root_author,
    DATEDIFF(curr.created_date, prev.merged_date) AS days_after_prev_merge,
    curr.merged_date
FROM pull_requests curr
JOIN pull_requests prev
  ON curr.base_repo_id = prev.base_repo_id
 AND curr.head_ref = prev.head_ref
 AND curr.base_ref = prev.base_ref
 AND prev.status = 'MERGED'
 AND prev.id <> curr.id
 AND prev.merged_date < curr.created_date
 AND prev.merged_date >= UTC_TIMESTAMP() - INTERVAL 45 DAY
WHERE curr.status = 'MERGED'
  AND curr.merged_date >= UTC_TIMESTAMP() - INTERVAL 15 DAY
  AND curr.head_ref NOT REGEXP '^(refs/heads/)?((main|master|develop|dev|staging|qa)$|release/|epic/)'
  AND DATEDIFF(curr.created_date, prev.merged_date) <= 30
ORDER BY curr.merged_date DESC;

-- 5. PR Pickup, Review & Cycle Times (requires DORA plugin enabled on DevLake Project)
SELECT
    COALESCE(NULLIF(pr.author_name, ''), pr.author_id) AS author,
    COUNT(*) AS merged_with_metrics,
    ROUND(AVG(ppm.pr_pickup_time) / 60, 1) AS avg_pickup_hrs,
    ROUND(AVG(ppm.pr_review_time) / 60, 1) AS avg_review_hrs,
    ROUND(AVG(ppm.pr_cycle_time) / 60, 1) AS avg_cycle_hrs
FROM pull_requests pr
JOIN project_pr_metrics ppm ON pr.id = ppm.id
WHERE pr.status = 'MERGED'
  AND pr.merged_date >= UTC_TIMESTAMP() - INTERVAL 15 DAY
GROUP BY author
ORDER BY avg_cycle_hrs DESC;

-- 6. Human PR Review Comment Volume (last 15 days; verify reviewer column with check_schema.py)
SELECT
    COALESCE(NULLIF(a.full_name, ''), NULLIF(a.user_name, ''), pc.account_id) AS reviewer,
    COUNT(DISTINCT pc.pull_request_id) AS prs_reviewed,
    COUNT(*) AS total_comments
FROM pull_request_comments pc
LEFT JOIN accounts a ON pc.account_id = a.id
WHERE pc.created_date >= UTC_TIMESTAMP() - INTERVAL 15 DAY
  AND pc.body IS NOT NULL
  AND TRIM(pc.body) <> ''
GROUP BY reviewer
ORDER BY total_comments DESC;
