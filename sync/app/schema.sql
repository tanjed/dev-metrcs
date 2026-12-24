CREATE TABLE IF NOT EXISTS pr (
  pr_id BIGINT NOT NULL PRIMARY KEY,
  repo VARCHAR(200) NOT NULL,
  project VARCHAR(200) NOT NULL,
  title VARCHAR(500) NULL,
  author VARCHAR(200) NULL,
  source_branch VARCHAR(500) NULL,
  target_branch VARCHAR(500) NULL,
  status VARCHAR(16) NOT NULL,
  is_draft TINYINT(1) NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL,
  first_review_at DATETIME(3) NULL,
  merged_at DATETIME(3) NULL,
  closed_at DATETIME(3) NULL,
  files_changed INT NOT NULL DEFAULT 0,
  url VARCHAR(600) NULL,
  synced_at DATETIME(3) NOT NULL,
  KEY idx_pr_repo (repo), KEY idx_pr_created (created_at), KEY idx_pr_status (status)
);
CREATE TABLE IF NOT EXISTS pr_comment (
  pr_id BIGINT NOT NULL,
  thread_id BIGINT NOT NULL,
  comment_id BIGINT NOT NULL,
  author VARCHAR(200) NULL,
  created_at DATETIME(3) NOT NULL,
  body MEDIUMTEXT NULL,
  PRIMARY KEY (pr_id, thread_id, comment_id),
  KEY idx_prc_created (created_at)
);
CREATE TABLE IF NOT EXISTS pr_label (
  pr_id BIGINT NOT NULL,
  label VARCHAR(200) NOT NULL,
  PRIMARY KEY (pr_id, label)
);
CREATE TABLE IF NOT EXISTS work_item (
  id BIGINT NOT NULL PRIMARY KEY,
  project VARCHAR(200) NOT NULL,
  type VARCHAR(64) NULL,
  title VARCHAR(500) NULL,
  assignee VARCHAR(200) NULL,
  state VARCHAR(64) NOT NULL,
  state_category VARCHAR(8) NOT NULL,
  created_at DATETIME(3) NULL,
  activated_at DATETIME(3) NULL,
  closed_at DATETIME(3) NULL,
  points DECIMAL(8,2) NULL,
  due_date DATETIME(3) NULL,
  iteration VARCHAR(300) NULL,
  changed_at DATETIME(3) NULL,
  url VARCHAR(600) NULL,
  synced_at DATETIME(3) NOT NULL,
  KEY idx_wi_assignee (assignee), KEY idx_wi_closed (closed_at)
);
CREATE TABLE IF NOT EXISTS work_item_pr (
  work_item_id BIGINT NOT NULL,
  pr_id BIGINT NOT NULL,
  PRIMARY KEY (work_item_id, pr_id)
);
CREATE TABLE IF NOT EXISTS job_run (
  job VARCHAR(64) NOT NULL PRIMARY KEY,
  last_day DATE NOT NULL
);
CREATE TABLE IF NOT EXISTS person (
  unique_name VARCHAR(200) NOT NULL PRIMARY KEY,
  name VARCHAR(200) NOT NULL,
  seen_at DATETIME(3) NOT NULL
);
CREATE TABLE IF NOT EXISTS app_mark (
  name VARCHAR(64) NOT NULL PRIMARY KEY,
  at DATETIME(3) NOT NULL
);
CREATE TABLE IF NOT EXISTS hook_event (
  event_id VARCHAR(100) NOT NULL PRIMARY KEY,
  kind VARCHAR(16) NOT NULL,
  ref_id BIGINT NOT NULL,
  state VARCHAR(8) NOT NULL DEFAULT 'NEW',
  attempts INT NOT NULL DEFAULT 0,
  received_at DATETIME(3) NOT NULL,
  next_try_at DATETIME(3) NOT NULL,
  note VARCHAR(300) NULL,
  KEY idx_he_state (state, next_try_at)
);
CREATE TABLE IF NOT EXISTS pr_ready (
  pr_id BIGINT NOT NULL PRIMARY KEY,
  seen_at DATETIME(3) NOT NULL,
  baseline TINYINT(1) NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS review_request (
  pr_id BIGINT NOT NULL,
  name VARCHAR(200) NOT NULL,
  asked_at DATETIME(3) NOT NULL,
  PRIMARY KEY (pr_id, name)
);
CREATE TABLE IF NOT EXISTS sent_message (
  name VARCHAR(100) NOT NULL PRIMARY KEY,
  tries INT NOT NULL DEFAULT 1,
  sent TINYINT(1) NOT NULL DEFAULT 0,
  at DATETIME(3) NOT NULL
);
CREATE TABLE IF NOT EXISTS watched_repo (
  project VARCHAR(200) NOT NULL,
  repo VARCHAR(200) NOT NULL,
  since DATETIME(3) NOT NULL,
  PRIMARY KEY (project, repo)
);
CREATE TABLE IF NOT EXISTS ai_run (
  id BIGINT NOT NULL AUTO_INCREMENT PRIMARY KEY,
  pr_id BIGINT NOT NULL,
  started_at DATETIME(3) NOT NULL,
  input_tokens BIGINT NULL,
  output_tokens BIGINT NULL,
  KEY idx_ar_started (started_at)
);
CREATE TABLE IF NOT EXISTS review_job (
  pr_id BIGINT NOT NULL PRIMARY KEY,
  state VARCHAR(8) NOT NULL DEFAULT 'NEW',
  attempts INT NOT NULL DEFAULT 0,
  created_at DATETIME(3) NOT NULL,
  started_at DATETIME(3) NULL,
  finished_at DATETIME(3) NULL,
  posted_at DATETIME(3) NULL,
  summary TEXT NULL,
  note VARCHAR(300) NULL,
  model VARCHAR(100) NULL,
  input_tokens BIGINT NULL,
  output_tokens BIGINT NULL,
  KEY idx_rj_state (state)
);
CREATE TABLE IF NOT EXISTS review_finding (
  pr_id BIGINT NOT NULL,
  n INT NOT NULL,
  path VARCHAR(1000) NOT NULL,
  line INT NULL,
  severity VARCHAR(16) NOT NULL,
  title VARCHAR(300) NOT NULL,
  body TEXT NOT NULL,
  thread_id BIGINT NULL,
  PRIMARY KEY (pr_id, n)
);
CREATE TABLE IF NOT EXISTS comment_grade (
  pr_id BIGINT NOT NULL,
  thread_id BIGINT NOT NULL,
  comment_id BIGINT NOT NULL,
  tier VARCHAR(4) NOT NULL,
  weight DECIMAL(5,2) NOT NULL,
  tags VARCHAR(200) NOT NULL,
  rationale VARCHAR(500) NOT NULL,
  model VARCHAR(100) NOT NULL,
  graded_at DATETIME(3) NOT NULL,
  rejected TINYINT(1) NOT NULL DEFAULT 0,
  replies INT NOT NULL DEFAULT 0,
  PRIMARY KEY (pr_id, thread_id, comment_id)
);
