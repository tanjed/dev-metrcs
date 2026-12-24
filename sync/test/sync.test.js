const test = require('node:test');
const assert = require('node:assert');
const { runSync } = require('../src/sync');
const { stateConfig } = require('../src/map');

const d = (s) => s;
function fakes({ failThreadsFor } = {}) {
  const calls = [];
  const azure = {
    listRepos: async (p) => (p === 'Core' ? [{ id: 'r1', name: 'orders-api' }, { id: 'r2', name: 'legacy' }] : []),
    listPullRequests: async (p, repo) => (repo.name === 'orders-api' ? [
      { pullRequestId: 1, title: 'A', status: 'completed', createdBy: { displayName: 'Alice' }, repository: { name: 'orders-api' },
        sourceRefName: 'refs/heads/f/a', targetRefName: 'refs/heads/main', creationDate: d('2026-12-01T10:00:00Z'), closedDate: d('2026-12-02T10:00:00Z'), labels: [] },
      { pullRequestId: 2, title: 'B', status: 'active', isDraft: true, createdBy: { displayName: 'Bob' }, repository: { name: 'orders-api' },
        sourceRefName: 'refs/heads/f/b', targetRefName: 'refs/heads/main', creationDate: d('2026-12-05T10:00:00Z'), labels: [{ name: 'x' }] },
    ] : []),
    getThreads: async (p, repoId, prId) => {
      if (prId === failThreadsFor) throw new Error('boom 503');
      return prId === 1 ? [{ id: 5, comments: [
        { id: 1, commentType: 'text', content: 'rename this', author: { displayName: 'Carol' }, publishedDate: d('2026-12-01T12:00:00Z') },
        { id: 2, commentType: 'text', content: 'ok', author: { displayName: 'Alice' }, publishedDate: d('2026-12-01T13:00:00Z') }] }] : [];
    },
    countChangedFiles: async (p, repoId, prId) => (prId === 1 ? 7 : 3),
    getPrWorkItemIds: async (p, repoId, prId) => (prId === 1 ? [42] : []),
    queryWorkItemIds: async () => [42, 43, 44],
    getWorkItems: async (ids) => ids.map((id) => ({ id, fields: {
      'System.State': id === 44 ? 'Removed' : id === 42 ? 'Done' : 'Active', 'System.WorkItemType': 'Task',
      'System.AssignedTo': { displayName: 'Alice' }, 'System.CreatedDate': d('2026-12-01T00:00:00Z'),
      'System.ChangedDate': d('2026-12-03T00:00:00Z'), 'Microsoft.VSTS.Common.ClosedDate': d('2026-12-03T00:00:00Z') } })),
  };
  const db = { tables: {}, upsert: async (t, rows) => { (db.tables[t] = db.tables[t] || []).push(...rows); calls.push([t, rows.length]); }, init: async () => {},
    replacedFor: null, doing: [],
    replacePrLinks: async (prIds, links) => { db.replacedFor = prIds; (db.tables.work_item_pr = db.tables.work_item_pr || []).push(...links); },
    doingWorkItemIds: async () => db.doing };
  return { azure, db };
}
const cfg = () => ({ org: 'Acme', projects: ['Core'], repos: null, lookbackDays: 45, concurrency: 2, states: stateConfig({}) });
const now = new Date('2026-12-10T00:00:00Z');
const silent = () => {};

test('syncs PRs, comments, labels, first review, files changed and work items', async () => {
  const { azure, db } = fakes();
  const s = await runSync({ azure, db, cfg: cfg(), now, log: silent });
  assert.equal(s.ok, true);
  const pr1 = db.tables.pr.find((r) => r.pr_id === 1);
  assert.equal(pr1.files_changed, 7);
  assert.equal(pr1.first_review_at.toISOString(), '2026-12-01T12:00:00.000Z');
  assert.equal(pr1.status, 'MERGED'); assert.equal(pr1.project, 'Core');
  assert.equal(db.tables.pr_comment.length, 2);
  assert.deepEqual(db.tables.pr_label, [{ pr_id: 2, label: 'x' }]);
  // removed work item (44) skipped; PR-linked ticket recorded
  assert.deepEqual(db.tables.work_item.map((r) => r.id).sort(), [42, 43]);
  assert.deepEqual(db.tables.work_item_pr, [{ work_item_id: 42, pr_id: 1 }]);
  assert.equal(s.prs, 2); assert.equal(s.comments, 2); assert.equal(s.workItems, 2);
});

test('repo filter limits which repositories are synced', async () => {
  const { azure, db } = fakes();
  const c = cfg(); c.repos = ['legacy'];
  const s = await runSync({ azure, db, cfg: c, now, log: silent });
  assert.equal(s.prs, 0); assert.equal(s.ok, true);
});

test('one PR failing does not abort the run; it is reported and ok=false', async () => {
  const { azure, db } = fakes({ failThreadsFor: 2 });
  const s = await runSync({ azure, db, cfg: cfg(), now, log: silent });
  assert.equal(s.ok, false);
  assert.equal(s.errors.length, 1);
  assert.match(s.errors[0], /PR 2.*boom 503/);
  assert.ok(db.tables.pr.some((r) => r.pr_id === 1)); // the healthy PR still landed
  assert.equal(db.tables.pr.some((r) => r.pr_id === 2), false); // failed PR is not half-written
});

test('work item fetch failure is reported but PRs still sync', async () => {
  const { azure, db } = fakes();
  azure.queryWorkItemIds = async () => { throw new Error('wiql 401'); };
  const s = await runSync({ azure, db, cfg: cfg(), now, log: silent });
  assert.equal(s.ok, false); assert.match(s.errors.join(' '), /work items.*wiql 401/);
  assert.equal(s.prs, 2);
});

test('ticket types are passed to the work item query and categories drive state classification', async () => {
  const { azure, db } = fakes();
  let seenTypes = null;
  azure.queryWorkItemIds = async (p, since, types) => { seenTypes = types; return [50]; };
  azure.getStateCategories = async () => ({ 'task|custom review': 'InProgress' });
  azure.getWorkItems = async (ids) => ids.map((id) => ({ id, fields: { 'System.State': 'Custom Review', 'System.WorkItemType': 'Task',
    'System.AssignedTo': { displayName: 'Alice' }, 'System.CreatedDate': d('2026-12-01T00:00:00Z'), 'System.ChangedDate': d('2026-12-03T00:00:00Z') } }));
  const c = cfg(); c.ticketTypes = ['User Story', 'Bug', 'Task'];
  const s = await runSync({ azure, db, cfg: c, now, log: silent });
  assert.deepEqual(seenTypes, ['User Story', 'Bug', 'Task']);
  assert.equal(db.tables.work_item[0].state_category, 'DOING');
  assert.equal(s.ok, true);
});

test('a failing category lookup falls back to name lists and does not fail the run', async () => {
  const { azure, db } = fakes();
  azure.getStateCategories = async () => { throw new Error('403'); };
  const s = await runSync({ azure, db, cfg: cfg(), now, log: silent });
  assert.equal(s.ok, true);
  assert.equal(db.tables.work_item.find((r) => r.id === 42).state_category, 'DONE');
});

test('first response counts a reviewer vote when there is no comment; the author voting on their own PR does not count', async () => {
  const { azure, db } = fakes();
  const vote = (id, who, at) => ({ id, properties: { CodeReviewThreadType: { $value: 'VoteUpdate' } },
    comments: [{ id: 1, commentType: 3, content: `${who} voted 10`, author: { displayName: who }, publishedDate: at }] });
  azure.getThreads = async (p, r, prId) => (prId === 2 ? [vote(1, 'Bob', d('2026-12-05T10:30:00Z')), vote(2, 'Carol', d('2026-12-05T11:00:00Z'))] : []);
  const s = await runSync({ azure, db, cfg: cfg(), now, log: silent });
  const pr2 = db.tables.pr.find((r) => r.pr_id === 2); // PR 2 is authored by Bob: only Carol's vote counts
  assert.equal(pr2.first_review_at.toISOString(), '2026-12-05T11:00:00.000Z');
  assert.equal(db.tables.pr_comment.some((c) => c.pr_id === 2), false); // votes are not stored as comments
  assert.equal(s.ok, true);
});

// Work item API stub: knows only `items` (id -> field overrides); anything else is omitted, as Azure does.
const workItems = (items) => async (ids) => ids.filter((id) => items[id]).map((id) => ({ id, fields: {
  'System.TeamProject': 'Core', 'System.State': 'Active', 'System.WorkItemType': 'Task', 'System.CreatedDate': d('2026-01-01T00:00:00Z'),
  'System.ChangedDate': d('2026-01-02T00:00:00Z'), ...items[id] } }));
function linkedTo99(items) {
  const f = fakes();
  f.azure.getPrWorkItemIds = async (p, r, prId) => (prId === 1 ? [99] : []);
  f.azure.queryWorkItemIds = async () => [];
  f.azure.getWorkItems = workItems(items);
  f.cfg = { ...cfg(), ticketTypes: ['Task', 'Bug'] };
  f.run = () => runSync({ azure: f.azure, db: f.db, cfg: f.cfg, now, log: silent });
  return f;
}

test('linked ticket outside the lookback query is fetched and stored', async () => {
  const f = linkedTo99({ 99: {} });
  const s = await f.run();
  assert.deepEqual(f.db.tables.work_item.map((r) => [r.id, r.synced_at]), [[99, now]]);
  assert.deepEqual(s.unreadableTickets, []);
  assert.equal(s.runAt, now);
});

test('linked Epic is not stored and not unreadable', async () => {
  const f = linkedTo99({ 99: { 'System.WorkItemType': 'Epic' } });
  const s = await f.run();
  assert.deepEqual(f.db.tables.work_item || [], []);
  assert.deepEqual(s.unreadableTickets, []);
});

test('linked ticket Azure omits is unreadable', async () => {
  const s = await linkedTo99({}).run();
  assert.deepEqual(s.unreadableTickets, [99]);
  assert.equal(s.ok, true);
});

test('failed linked fetch marks tickets unreadable', async () => {
  const f = linkedTo99({});
  f.azure.getWorkItems = async (ids) => { if (ids.length) throw new Error('503'); return []; };
  const s = await f.run();
  assert.deepEqual(s.unreadableTickets, [99]);
  assert.equal(s.ok, false);
});

test('links are replaced only for PRs that synced', async () => {
  const { azure, db } = fakes({ failThreadsFor: 2 });
  await runSync({ azure, db, cfg: cfg(), now, log: silent });
  assert.deepEqual(db.replacedFor, [1]);
});

test('linked ticket from another project keeps its own project and state categories', async () => {
  const f = linkedTo99({ 99: { 'System.TeamProject': 'Other', 'System.State': 'Cooking' } });
  f.azure.getStateCategories = async (p) => (p === 'Other' ? { 'task|cooking': 'InProgress' } : {});
  await f.run();
  const [row] = f.db.tables.work_item;
  assert.equal(row.project, 'Other');
  assert.equal(row.state_category, 'DOING');
  assert.match(row.url, /Acme\/Other\//);
});

test('in-progress ticket outside the lookback is refreshed; one that vanished is ignored', async () => {
  const f = linkedTo99({ 99: {}, 70: {} });
  f.db.doing = [70, 71];
  const s = await f.run();
  assert.deepEqual(f.db.tables.work_item.map((r) => r.id).sort(), [70, 99]);
  assert.deepEqual(s.unreadableTickets, []);
});
