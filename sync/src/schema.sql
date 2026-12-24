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
