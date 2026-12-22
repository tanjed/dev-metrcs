DELETE FROM pull_request_labels WHERE pull_request_id LIKE 'fx-%';
DELETE FROM project_pr_metrics WHERE id LIKE 'fx-%';
DELETE FROM pull_request_comments WHERE id LIKE 'fx-%';
DELETE FROM pull_requests WHERE id LIKE 'fx-%';
DELETE FROM repos WHERE id LIKE 'fx-%';
DELETE FROM accounts WHERE id LIKE 'fx-%';
