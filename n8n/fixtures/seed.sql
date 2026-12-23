-- Fixture data for the n8n report, own schema (PR ids 9000101..9000112, work items 9000001..9000013, project 'fx': far above real Azure ids). Dates are relative to NOW.
-- Needs the tables from sync/src/schema.sql (the azure-sync service creates them on its first run).
-- Load:  n8n/sql.sh < n8n/fixtures/seed.sql      Remove:  n8n/sql.sh < n8n/fixtures/clean.sql
SET @now = UTC_TIMESTAMP(3);

-- pr_id, repo, project, title, author, source, target, status, draft, created, first_review(=created+pickup min), merged, closed, files
INSERT INTO pr (pr_id, repo, project, title, author, source_branch, target_branch, status, is_draft, created_at, first_review_at, merged_at, closed_at, files_changed, synced_at) VALUES
 (9000101,'api','fx','Add retry to db client','Alice Rahman','feature/a1','main','MERGED',0,@now-INTERVAL 12 DAY,@now-INTERVAL 12 DAY+INTERVAL 60 MINUTE,@now-INTERVAL 10 DAY,@now-INTERVAL 10 DAY,10,@now),
 (9000102,'api','fx','Big migration','Bob Karim','feature/b1','main','MERGED',0,@now-INTERVAL 9 DAY,@now-INTERVAL 9 DAY+INTERVAL 240 MINUTE,@now-INTERVAL 7 DAY,@now-INTERVAL 7 DAY,40,@now),
 (9000103,'web','fx','Rename vars','Carol Das','feature/c1','main','MERGED',0,@now-INTERVAL 8 DAY,@now-INTERVAL 8 DAY+INTERVAL 30 MINUTE,@now-INTERVAL 6 DAY,@now-INTERVAL 6 DAY,3,@now),
 (9000104,'web','fx','Stale open work','Dan Hossain','feature/d0','main','OPEN',0,@now-INTERVAL 10 DAY,NULL,NULL,NULL,5,@now),
 (9000105,'api','fx','WIP draft','Eve Chowdhury','feature/e0','main','OPEN',1,@now-INTERVAL 2 DAY,NULL,NULL,NULL,1,@now),
 (9000106,'infra','fx','Abandoned experiment','Alice Rahman','feature/a0','main','CLOSED',0,@now-INTERVAL 14 DAY,NULL,NULL,@now-INTERVAL 11 DAY,2,@now),
 (9000107,'api','fx','Follow-up fix on migration','Bob Karim','feature/b1','main','MERGED',0,@now-INTERVAL 6 DAY,@now-INTERVAL 6 DAY+INTERVAL 90 MINUTE,@now-INTERVAL 5 DAY,@now-INTERVAL 5 DAY,2,@now),
 (9000108,'api','fx','Hotfix: crash on startup','Carol Das','hotfix/crit-1','main','MERGED',0,@now-INTERVAL 4 DAY,@now-INTERVAL 4 DAY+INTERVAL 10 MINUTE,@now-INTERVAL 3 DAY,@now-INTERVAL 3 DAY,1,@now),
 (9000109,'web','fx','No-comment PR','Dan Hossain','feature/d1','main','MERGED',0,@now-INTERVAL 5 DAY,@now-INTERVAL 5 DAY+INTERVAL 500 MINUTE,@now-INTERVAL 4 DAY,@now-INTERVAL 4 DAY,8,@now),
 (9000110,'infra','fx','Bot and self comments only','Eve Chowdhury','feature/e1','main','MERGED',0,@now-INTERVAL 3 DAY,@now-INTERVAL 3 DAY+INTERVAL 45 MINUTE,@now-INTERVAL 2 DAY,@now-INTERVAL 2 DAY,4,@now),
 (9000111,'web','fx','Root PR before window','Alice Rahman','feature/a2','main','MERGED',0,@now-INTERVAL 20 DAY,NULL,@now-INTERVAL 18 DAY,@now-INTERVAL 18 DAY,3,@now),
 (9000112,'web','fx','Rework of root PR','Alice Rahman','feature/a2','main','MERGED',0,@now-INTERVAL 2 DAY,@now-INTERVAL 2 DAY+INTERVAL 20 MINUTE,@now-INTERVAL 1 DAY,@now-INTERVAL 1 DAY,2,@now);

-- pr_id, thread, comment, author, created, body
INSERT INTO pr_comment (pr_id, thread_id, comment_id, author, created_at, body) VALUES
 (9000101,1,1,'Bob Karim',@now-INTERVAL 11 DAY,'Looks good to me'),
 (9000101,2,1,'Carol Das',@now-INTERVAL 11 DAY,'Consider extracting this into a helper; the retry loop swallows errors from the DB client. See https://wiki.example.com/retry and ping dev@example.com'),
 (9000101,3,1,'Bob Karim',@now-INTERVAL 10 DAY,'```\nfoo(bar)\n``` can this race with the cache refresh on 10.0.3.4?'),
 (9000102,1,1,'Alice Rahman',@now-INTERVAL 8 DAY,'LGTM'),
 (9000102,2,1,'Carol Das',@now-INTERVAL 8 DAY,'Thanks Dan Hossain for the earlier note, but this migration needs a rollback path and a lock timeout, otherwise it deadlocks under load.'),
 (9000102,2,2,'Dan Hossain',@now-INTERVAL 7 DAY,'@Carol Das agreed. Also please add an index on user_id, the query does a full scan.'),
 (9000103,1,1,'Alice Rahman',@now-INTERVAL 7 DAY,'Nit: rename var'),
 (9000103,2,1,'Bob Karim',@now-INTERVAL 6 DAY,'Approved'),
 (9000104,1,1,'Eve Chowdhury',@now-INTERVAL 8 DAY,'Needs tests before this can merge'),
 (9000107,1,1,'Alice Rahman',@now-INTERVAL 5 DAY,'Same as before, fine'),
 (9000108,1,1,'Bob Karim',@now-INTERVAL 3 DAY,'Ship it'),
 (9000110,1,1,'azure-pipelines',@now-INTERVAL 2 DAY,'Build succeeded'),
 (9000110,2,1,'Eve Chowdhury',@now-INTERVAL 2 DAY,'Self note: will clean up later'),
 (9000111,1,1,'Bob Karim',@now-INTERVAL 19 DAY,'+1'),
 (9000112,1,1,'Carol Das',@now-INTERVAL 1 DAY,'Fix for the null check, ok');

INSERT INTO pr_label (pr_id, label) VALUES (9000108,'rollback');

-- tickets: id, project, type, title, assignee, state, category, created, activated, closed, points, iteration, changed
INSERT INTO work_item (id, project, type, title, assignee, state, state_category, created_at, activated_at, closed_at, points, iteration, changed_at, synced_at) VALUES
 (9000001,'fx','User Story','Retry for DB client','Alice Rahman','Done','DONE',@now-INTERVAL 20 DAY,@now-INTERVAL 14 DAY,@now-INTERVAL 10 DAY,5,'fx\\S1',@now-INTERVAL 10 DAY,@now),
 (9000002,'fx','Bug','Null check on rework','Alice Rahman','Done','DONE',@now-INTERVAL 6 DAY,@now-INTERVAL 4 DAY,@now-INTERVAL 1 DAY,3,'fx\\S1',@now-INTERVAL 1 DAY,@now),
 (9000003,'fx','Task','Docs for retry','Alice Rahman','Closed','DONE',@now-INTERVAL 9 DAY,NULL,@now-INTERVAL 3 DAY,NULL,'fx\\S1',@now-INTERVAL 3 DAY,@now),
 (9000004,'fx','User Story','Reporting v2','Alice Rahman','Active','DOING',@now-INTERVAL 5 DAY,@now-INTERVAL 2 DAY,NULL,8,'fx\\S1',@now-INTERVAL 1 DAY,@now),
 (9000005,'fx','User Story','Big migration','Bob Karim','Done','DONE',@now-INTERVAL 15 DAY,@now-INTERVAL 11 DAY,@now-INTERVAL 7 DAY,13,'fx\\S1',@now-INTERVAL 7 DAY,@now),
 (9000006,'fx','Task','Index tuning','Bob Karim','New','TODO',@now-INTERVAL 4 DAY,NULL,NULL,2,'fx\\S2',@now-INTERVAL 4 DAY,@now),
 (9000007,'fx','Bug','Slow dashboard','Bob Karim','New','TODO',@now-INTERVAL 3 DAY,NULL,NULL,NULL,'fx\\S2',@now-INTERVAL 3 DAY,@now),
 (9000008,'fx','Bug','Crash on startup','Carol Das','Done','DONE',@now-INTERVAL 5 DAY,@now-INTERVAL 5 DAY,@now-INTERVAL 3 DAY,2,'fx\\S1',@now-INTERVAL 3 DAY,@now),
 (9000009,'fx','Task','Investigate flaky test','Carol Das','Done','DONE',@now-INTERVAL 8 DAY,@now-INTERVAL 7 DAY,@now-INTERVAL 5 DAY,1,'fx\\S1',@now-INTERVAL 5 DAY,@now),
 (9000010,'fx','User Story','Rename variables','Carol Das','Active','DOING',@now-INTERVAL 8 DAY,@now-INTERVAL 7 DAY,NULL,3,'fx\\S1',@now-INTERVAL 6 DAY,@now),
 (9000011,'fx','User Story','Stale backlog item','Dan Hossain','Active','DOING',@now-INTERVAL 30 DAY,@now-INTERVAL 20 DAY,NULL,5,'fx\\S0',@now-INTERVAL 15 DAY,@now),
 (9000012,'fx','Bug','Old done ticket','Eve Chowdhury','Done','DONE',@now-INTERVAL 40 DAY,@now-INTERVAL 35 DAY,@now-INTERVAL 30 DAY,2,'fx\\S0',@now-INTERVAL 30 DAY,@now),
 (9000013,'fx','Task','Unassigned','Eve Chowdhury','New','TODO',@now-INTERVAL 2 DAY,NULL,NULL,NULL,'fx\\S2',@now-INTERVAL 2 DAY,@now);
UPDATE work_item SET assignee = NULL WHERE id = 9000013;

-- ticket -> PR links
INSERT INTO work_item_pr (work_item_id, pr_id) VALUES (9000001,9000101),(9000005,9000102),(9000010,9000103),(9000008,9000108),(9000002,9000112);
