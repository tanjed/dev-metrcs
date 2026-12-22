-- Fixture data for the n8n report (ids prefixed fx-). Dates are relative to NOW so the window is always valid.
-- Load: docker compose exec -T mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" lake' < n8n/fixtures/seed.sql
SET @now = UTC_TIMESTAMP(3);

INSERT INTO accounts (id, full_name, user_name, email, is_bot, created_at) VALUES
 ('fx-acc-alice','Alice Rahman','alice','alice@corp.example',0,@now),
 ('fx-acc-bob','Bob Karim','bob','bob@corp.example',0,@now),
 ('fx-acc-carol','Carol Das','carol','carol@corp.example',0,@now),
 ('fx-acc-dan','Dan Hossain','dan','dan@corp.example',0,@now),
 ('fx-acc-eve','Eve Chowdhury','eve','eve@corp.example',0,@now),
 ('fx-acc-bot','azure-pipelines','azure-pipelines','',1,@now);

INSERT INTO repos (id, name, created_at) VALUES
 ('fx-repo-api','api',@now),('fx-repo-web','web',@now),('fx-repo-infra','infra',@now);

-- id, repo, key, author(name,id), head_ref, status, title, draft, created_days_ago, merged_days_ago, closed_days_ago, additions, deletions
INSERT INTO pull_requests (id, base_repo_id, head_repo_id, pull_request_key, author_name, author_id, head_ref, base_ref, status, title, is_draft, created_date, merged_date, closed_date, additions, deletions, url, created_at) VALUES
 ('fx-pr-1','fx-repo-api','fx-repo-api',101,'Alice Rahman','fx-acc-alice','feature/a1','main','MERGED','Add retry to db client',0,@now-INTERVAL 12 DAY,@now-INTERVAL 10 DAY,@now-INTERVAL 10 DAY,300,100,'https://dev.example/pr/101',@now),
 ('fx-pr-2','fx-repo-api','fx-repo-api',102,'Bob Karim','fx-acc-bob','feature/b1','main','MERGED','Big migration',0,@now-INTERVAL 9 DAY,@now-INTERVAL 7 DAY,@now-INTERVAL 7 DAY,700,400,'https://dev.example/pr/102',@now),
 ('fx-pr-3','fx-repo-web','fx-repo-web',103,'Carol Das','fx-acc-carol','feature/c1','main','MERGED','Rename vars',0,@now-INTERVAL 8 DAY,@now-INTERVAL 6 DAY,@now-INTERVAL 6 DAY,50,20,'https://dev.example/pr/103',@now),
 ('fx-pr-4','fx-repo-web','fx-repo-web',104,'Dan Hossain','fx-acc-dan','feature/d0','main','OPEN','Stale open work',0,@now-INTERVAL 10 DAY,NULL,NULL,90,10,'https://dev.example/pr/104',@now),
 ('fx-pr-5','fx-repo-api','fx-repo-api',105,'Eve Chowdhury','fx-acc-eve','feature/e0','main','OPEN','WIP draft',1,@now-INTERVAL 2 DAY,NULL,NULL,10,0,'https://dev.example/pr/105',@now),
 ('fx-pr-6','fx-repo-infra','fx-repo-infra',106,'Alice Rahman','fx-acc-alice','feature/a0','main','CLOSED','Abandoned experiment',0,@now-INTERVAL 14 DAY,NULL,@now-INTERVAL 11 DAY,40,0,'https://dev.example/pr/106',@now),
 ('fx-pr-7','fx-repo-api','fx-repo-api',107,'Bob Karim','fx-acc-bob','feature/b1','main','MERGED','Follow-up fix on migration',0,@now-INTERVAL 6 DAY,@now-INTERVAL 5 DAY,@now-INTERVAL 5 DAY,20,5,'https://dev.example/pr/107',@now),
 ('fx-pr-8','fx-repo-api','fx-repo-api',108,'Carol Das','fx-acc-carol','hotfix/crit-1','main','MERGED','Hotfix: crash on startup',0,@now-INTERVAL 4 DAY,@now-INTERVAL 3 DAY,@now-INTERVAL 3 DAY,10,2,'https://dev.example/pr/108',@now),
 ('fx-pr-9','fx-repo-web','fx-repo-web',109,'Dan Hossain','fx-acc-dan','feature/d1','main','MERGED','No-comment PR',0,@now-INTERVAL 5 DAY,@now-INTERVAL 4 DAY,@now-INTERVAL 4 DAY,120,30,'https://dev.example/pr/109',@now),
 ('fx-pr-10','fx-repo-infra','fx-repo-infra',110,'Eve Chowdhury','fx-acc-eve','feature/e1','main','MERGED','Bot and self comments only',0,@now-INTERVAL 3 DAY,@now-INTERVAL 2 DAY,@now-INTERVAL 2 DAY,80,10,'https://dev.example/pr/110',@now),
 ('fx-pr-11','fx-repo-web','fx-repo-web',111,'Alice Rahman','fx-acc-alice','feature/a2','main','MERGED','Root PR before window',0,@now-INTERVAL 20 DAY,@now-INTERVAL 18 DAY,@now-INTERVAL 18 DAY,60,10,'https://dev.example/pr/111',@now),
 ('fx-pr-12','fx-repo-web','fx-repo-web',112,'Alice Rahman','fx-acc-alice','feature/a2','main','MERGED','Rework of root PR',0,@now-INTERVAL 2 DAY,@now-INTERVAL 1 DAY,@now-INTERVAL 1 DAY,25,5,'https://dev.example/pr/112',@now);

INSERT INTO pull_request_comments (id, pull_request_id, account_id, body, created_date, created_at) VALUES
 ('fx-c-01','fx-pr-1','fx-acc-bob','Looks good to me',@now-INTERVAL 11 DAY,@now),
 ('fx-c-02','fx-pr-1','fx-acc-carol','Consider extracting this into a helper; the retry loop swallows errors from the DB client. See https://wiki.example.com/retry and ping dev@example.com',@now-INTERVAL 11 DAY,@now),
 ('fx-c-03','fx-pr-1','fx-acc-bob','```\nfoo(bar)\n``` can this race with the cache refresh on 10.0.3.4?',@now-INTERVAL 10 DAY,@now),
 ('fx-c-04','fx-pr-2','fx-acc-alice','LGTM',@now-INTERVAL 8 DAY,@now),
 ('fx-c-05','fx-pr-2','fx-acc-carol','Thanks Dan Hossain for the earlier note, but this migration needs a rollback path and a lock timeout, otherwise it deadlocks under load.',@now-INTERVAL 8 DAY,@now),
 ('fx-c-06','fx-pr-2','fx-acc-dan','@Carol Das agreed. Also please add an index on user_id, the query does a full scan.',@now-INTERVAL 7 DAY,@now),
 ('fx-c-07','fx-pr-3','fx-acc-alice','Nit: rename var',@now-INTERVAL 7 DAY,@now),
 ('fx-c-08','fx-pr-3','fx-acc-bob','Approved',@now-INTERVAL 6 DAY,@now),
 ('fx-c-09','fx-pr-4','fx-acc-eve','Needs tests before this can merge',@now-INTERVAL 8 DAY,@now),
 ('fx-c-10','fx-pr-7','fx-acc-alice','Same as before, fine',@now-INTERVAL 5 DAY,@now),
 ('fx-c-11','fx-pr-8','fx-acc-bob','Ship it',@now-INTERVAL 3 DAY,@now),
 ('fx-c-12','fx-pr-10','fx-acc-bot','Build succeeded',@now-INTERVAL 2 DAY,@now),
 ('fx-c-13','fx-pr-10','fx-acc-eve','Self note: will clean up later',@now-INTERVAL 2 DAY,@now),
 ('fx-c-14','fx-pr-11','fx-acc-bob','+1',@now-INTERVAL 19 DAY,@now),
 ('fx-c-15','fx-pr-12','fx-acc-carol','Fix for the null check, ok',@now-INTERVAL 1 DAY,@now);

-- pickup/review/cycle minutes for merged PRs in window (project_pr_metrics.id = pull_request id)
INSERT INTO project_pr_metrics (id, project_name, pr_pickup_time, pr_review_time, pr_cycle_time, created_at) VALUES
 ('fx-pr-1','fx',60,120,600,@now),('fx-pr-2','fx',240,300,1500,@now),('fx-pr-3','fx',30,60,400,@now),
 ('fx-pr-7','fx',90,30,300,@now),('fx-pr-8','fx',10,20,100,@now),('fx-pr-9','fx',500,100,900,@now),
 ('fx-pr-10','fx',45,45,200,@now),('fx-pr-12','fx',20,40,150,@now);
INSERT INTO pull_request_labels (pull_request_id, label_name, created_at) VALUES ('fx-pr-8','rollback',@now);
