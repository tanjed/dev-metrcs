const test = require('node:test');
const assert = require('node:assert');
const { upsertSql, TABLES } = require('../src/db');
const { loadConfig } = require('../src/config');

test('upsertSql builds an idempotent upsert that never rewrites key columns', () => {
  const sql = upsertSql('pr');
  assert.match(sql, /^INSERT INTO `pr` \(`pr_id`, `repo`/);
  assert.match(sql, /VALUES \? AS new ON DUPLICATE KEY UPDATE/);
  assert.doesNotMatch(sql, /`pr_id` = new/);
  assert.match(sql, /`status` = new\.`status`/);
});
test('key-only tables still produce a valid upsert', () => {
  for (const t of ['work_item_pr', 'pr_label']) {
    const sql = upsertSql(t);
    assert.match(sql, /^INSERT IGNORE INTO/); // no non-key columns to update; `col = col` would be ambiguous with the alias
    assert.doesNotMatch(sql, /ON DUPLICATE/);
  }
  assert.throws(() => upsertSql('nope'), /unknown table/);
});
test('every table lists its key columns inside its column list', () => {
  for (const [name, t] of Object.entries(TABLES)) for (const k of t.key) assert.ok(t.cols.includes(k), `${name}.${k}`);
});
test('loadConfig requires org, PAT and projects; parses lists', () => {
  assert.throws(() => loadConfig({}), /AZURE_DEVOPS_ORG/);
  assert.throws(() => loadConfig({ AZURE_DEVOPS_ORG: 'o', AZURE_DEVOPS_PAT: 'p' }), /AZURE_DEVOPS_PROJECTS/);
  const c = loadConfig({ AZURE_DEVOPS_ORG: 'o', AZURE_DEVOPS_PAT: 'p', AZURE_DEVOPS_PROJECTS: 'A, B', AZURE_DEVOPS_REPOS: 'Orders-API,legacy', LOOKBACK_DAYS: '30' });
  assert.deepEqual(c.projects, ['A', 'B']); assert.deepEqual(c.repos, ['orders-api', 'legacy']); assert.equal(c.lookbackDays, 30);
  assert.equal(loadConfig({ AZURE_DEVOPS_ORG: 'o', AZURE_DEVOPS_PAT: 'p', AZURE_DEVOPS_PROJECTS: 'A' }).repos, null);
});

const { connectError } = require('../src/azure');
test('connectError explains bad org/PAT instead of the raw SDK message', () => {
  const e = connectError('Shohoz', new Error('Failed to find api location for area: Location id: e817'));
  assert.match(e.message, /Shohoz/); assert.match(e.message, /AZURE_DEVOPS_ORG/); assert.match(e.message, /AZURE_DEVOPS_PAT/);
  assert.match(e.message, /Failed to find api location/);
  const auth = connectError('o', Object.assign(new Error('Unauthorized'), { statusCode: 401 }));
  assert.match(auth.message, /401/);
});

test('loadConfig: ticket types default and override', () => {
  const base = { AZURE_DEVOPS_ORG: 'o', AZURE_DEVOPS_PAT: 'p', AZURE_DEVOPS_PROJECTS: 'A' };
  assert.deepEqual(loadConfig(base).ticketTypes, ['User Story', 'Bug', 'Task', 'Product Backlog Item', 'Issue']);
  assert.deepEqual(loadConfig({ ...base, TICKET_TYPES: 'Bug, Task' }).ticketTypes, ['Bug', 'Task']);
});

const { poolOptions } = require('../src/db');
test('poolOptions: TLS to MySQL (caching_sha2_password needs it on a cold auth cache), UTC dates, env host/db', () => {
  const o = poolOptions({ MYSQL_USER: 'u', MYSQL_PASSWORD: 'p' });
  assert.deepEqual(o.ssl, { rejectUnauthorized: false }); // internal compose network, self-signed server cert
  assert.equal(o.timezone, 'Z'); assert.equal(o.host, 'mysql'); assert.equal(o.database, 'lake');
  assert.equal(poolOptions({ MYSQL_HOST: 'db', MYSQL_DATABASE: 'x', MYSQL_SSL: '0' }).ssl, undefined);
});

const { MIGRATIONS } = require('../src/db');
test('url columns exist in the table definitions and have an idempotent migration for existing databases', () => {
  assert.ok(TABLES.pr.cols.includes('url')); assert.ok(TABLES.work_item.cols.includes('url'));
  assert.deepEqual(MIGRATIONS.map((m) => m.table + '.' + m.column).sort(), ['pr.url', 'work_item.due_date', 'work_item.url']);
  for (const m of MIGRATIONS) assert.match(m.ddl, new RegExp(`ALTER TABLE ${m.table} ADD COLUMN ${m.column}\\b`));
});

test('due_date is a stored column; the due date field is configurable', () => {
  assert.ok(TABLES.work_item.cols.includes('due_date'));
  const base = { AZURE_DEVOPS_ORG: 'o', AZURE_DEVOPS_PAT: 'p', AZURE_DEVOPS_PROJECTS: 'A' };
  assert.equal(loadConfig(base).dueDateField, 'Microsoft.VSTS.Scheduling.DueDate');
  assert.equal(loadConfig({ ...base, DUE_DATE_FIELD: ' Custom.Due ' }).dueDateField, 'Custom.Due');
});

test('existingFields drops fields the organization does not have, ignoring case', () => {
  const { existingFields } = require('../src/azure');
  assert.deepEqual(existingFields(['A.b', 'C.d'], ['a.B']), ['A.b']);
});
