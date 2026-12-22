-- Run once (README / setup script). Holds lastReportDate and posted-card markers.
CREATE TABLE IF NOT EXISTS n8n_report_state (k VARCHAR(128) PRIMARY KEY, v VARCHAR(255) NOT NULL, updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP);
