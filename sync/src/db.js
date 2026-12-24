const fs = require('fs');
const path = require('path');
const mysql = require('mysql2/promise');

const TABLES = {
  pr: { key: ['pr_id'], cols: ['pr_id', 'repo', 'project', 'title', 'author', 'source_branch', 'target_branch', 'status', 'is_draft', 'created_at', 'first_review_at', 'merged_at', 'closed_at', 'files_changed', 'url', 'synced_at'] },
  pr_comment: { key: ['pr_id', 'thread_id', 'comment_id'], cols: ['pr_id', 'thread_id', 'comment_id', 'author', 'created_at', 'body'] },
  pr_label: { key: ['pr_id', 'label'], cols: ['pr_id', 'label'] },
  work_item: { key: ['id'], cols: ['id', 'project', 'type', 'title', 'assignee', 'state', 'state_category', 'created_at', 'activated_at', 'closed_at', 'points', 'due_date', 'iteration', 'changed_at', 'url', 'synced_at'] },
  work_item_pr: { key: ['work_item_id', 'pr_id'], cols: ['work_item_id', 'pr_id'] },
};

// Columns added after the first release: CREATE TABLE IF NOT EXISTS will not add them to an existing table.
const MIGRATIONS = [
  { table: 'pr', column: 'url', ddl: 'ALTER TABLE pr ADD COLUMN url VARCHAR(600) NULL' },
  { table: 'work_item', column: 'due_date', ddl: 'ALTER TABLE work_item ADD COLUMN due_date DATETIME(3) NULL' },
  { table: 'work_item', column: 'url', ddl: 'ALTER TABLE work_item ADD COLUMN url VARCHAR(600) NULL' },
];

function upsertSql(table) {
  const t = TABLES[table];
  if (!t) throw new Error('unknown table ' + table);
  const upd = t.cols.filter((c) => !t.key.includes(c));
  const colList = t.cols.map((c) => `\`${c}\``).join(', ');
  if (!upd.length) return `INSERT IGNORE INTO \`${table}\` (${colList}) VALUES ?`; // key-only table: a duplicate is already the row
  const onDup = upd.map((c) => `\`${c}\` = new.\`${c}\``).join(', ');
  return `INSERT INTO \`${table}\` (${colList}) VALUES ? AS new ON DUPLICATE KEY UPDATE ${onDup}`;
}

function poolOptions(env) {
  return {
    host: env.MYSQL_HOST || 'mysql', port: Number(env.MYSQL_PORT || 3306),
    user: env.MYSQL_USER, password: env.MYSQL_PASSWORD, database: env.MYSQL_DATABASE || 'lake',
    timezone: 'Z', connectionLimit: 4, multipleStatements: true,
    // caching_sha2_password needs TLS (or an RSA key exchange) when the server's auth cache is cold. MySQL 8 ships a
    // self-signed cert; this link never leaves the compose network, so encrypt without verifying the cert.
    ssl: env.MYSQL_SSL === '0' ? undefined : { rejectUnauthorized: false },
  };
}

function createDb(env) {
  const pool = mysql.createPool(poolOptions(env));
  return {
    async init() {
      await pool.query(fs.readFileSync(path.join(__dirname, 'schema.sql'), 'utf8'));
      for (const m of MIGRATIONS) {
        const [r] = await pool.query('SELECT COUNT(*) AS c FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = ? AND COLUMN_NAME = ?', [m.table, m.column]);
        if (!r[0].c) await pool.query(m.ddl);
      }
    },
    async upsert(table, rows) {
      if (!rows.length) return;
      const cols = TABLES[table].cols;
      for (let i = 0; i < rows.length; i += 500) {
        const chunk = rows.slice(i, i + 500).map((r) => cols.map((c) => (r[c] === undefined ? null : r[c])));
        await pool.query(upsertSql(table), [chunk]);
      }
    },
    // Links are replaced, not added: a ticket unlinked in Azure must disappear here too.
    async replacePrLinks(prIds, links) {
      if (!prIds.length) return;
      const c = await pool.getConnection();
      try {
        await c.beginTransaction();
        await c.query('DELETE FROM work_item_pr WHERE pr_id IN (?)', [prIds]);
        if (links.length) await c.query(upsertSql('work_item_pr'), [links.map((l) => TABLES.work_item_pr.cols.map((k) => l[k]))]);
        await c.commit();
      } catch (e) { await c.rollback(); throw e; } finally { c.release(); }
    },
    async doingWorkItemIds() {
      const [rows] = await pool.query("SELECT id FROM work_item WHERE state_category = 'DOING'");
      return rows.map((r) => r.id);
    },
    // Only rows refreshed by the sync that ran at `runAt`; anything older may be out of date.
    async loadCheckData(runAt) {
      const [prs] = await pool.query("SELECT * FROM pr WHERE status = 'OPEN' AND synced_at = ?", [runAt]);
      const [links] = await pool.query("SELECT l.* FROM work_item_pr l JOIN pr ON pr.pr_id = l.pr_id WHERE pr.status = 'OPEN' AND pr.synced_at = ?", [runAt]);
      const [tickets] = await pool.query('SELECT * FROM work_item WHERE synced_at = ?', [runAt]);
      return { prs, links, tickets };
    },
    // Last local day ('YYYY-MM-DD') a daily job finished; a string both ways, so no timezone can shift it.
    async getJobDay(job) {
      const [rows] = await pool.query("SELECT DATE_FORMAT(last_day, '%Y-%m-%d') AS d FROM job_run WHERE job = ?", [job]);
      return rows.length ? rows[0].d : null;
    },
    async setJobDay(job, day) {
      await pool.query('REPLACE INTO job_run (job, last_day) VALUES (?, ?)', [job, day]);
    },
    query: (sql) => pool.query(sql), // used by scripts/integration.js
    close: () => pool.end(),
  };
}

module.exports = { createDb, poolOptions, upsertSql, TABLES, MIGRATIONS };
