-- Removes only fixture rows (ids >= 9,000,000), so it is safe on a database that also holds real synced data.
DELETE FROM work_item_pr WHERE work_item_id BETWEEN 9000000 AND 9000999;
DELETE FROM work_item WHERE id BETWEEN 9000000 AND 9000999 AND project = 'fx';
DELETE FROM pr_label WHERE pr_id BETWEEN 9000000 AND 9000999;
DELETE FROM pr_comment WHERE pr_id BETWEEN 9000000 AND 9000999;
DELETE FROM pr WHERE pr_id BETWEEN 9000000 AND 9000999 AND project = 'fx';
