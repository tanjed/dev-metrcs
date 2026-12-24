// Integration check against the real MySQL (no Azure needed). Run inside the compose network:
//   docker compose run --rm --no-deps -v "$PWD/sync/scripts:/app/scripts:ro" azure-sync node scripts/integration.js
const assert = require('assert');
const { createDb } = require('../src/db');
const { runSync } = require('../src/sync');
const { stateConfig } = require('../src/map');

const ID = 9000000; // far above real Azure ids, removed at the end
const iso = (d) => new Date(Date.UTC(2026, 11, d, 10, 0, 0));
let unlinked = false;
const azure = {
  listRepos: async () => [{ id: 'r1', name: 'itest-repo' }],
  listPullRequests: async () => [
    { pullRequestId: ID + 1, title: 'Add x', status: 3, createdBy: { displayName: 'It Alice' }, repository: { name: 'itest-repo' }, sourceRefName: 'refs/heads/f/x', targetRefName: 'refs/heads/main', creationDate: iso(1), closedDate: iso(3), labels: [{ name: 'rollback' }] },
    { pullRequestId: ID + 2, title: 'WIP', status: 1, isDraft: true, createdBy: { displayName: 'It Bob' }, repository: { name: 'itest-repo' }, sourceRefName: 'refs/heads/f/y', targetRefName: 'refs/heads/main', creationDate: iso(2), labels: [] },
  ],
  getThreads: async (p, r, id) => (id === ID + 1 ? [{ id: 1, comments: [
    { id: 1, commentType: 1, content: 'rename please', author: { displayName: 'It Bob' }, publishedDate: iso(1) },
    { id: 2, commentType: 3, content: 'voted', author: { displayName: 'It Bob' }, publishedDate: iso(1) }] }] : []),
  countChangedFiles: async () => 4,
  getPrWorkItemIds: async (p, r, id) => (id === ID + 1 && !unlinked ? [ID + 10] : []),
  queryWorkItemIds: async () => [ID + 10, ID + 11],
  // only test ids: the sync also refetches real in-progress tickets, which this fake must never answer for
  getWorkItems: async (ids) => ids.filter((id) => id >= ID).map((id) => ({ id, fields: { 'System.WorkItemType': 'Task', 'System.Title': 't' + id, 'System.State': id === ID + 10 ? 'Done' : 'Active',
    'System.AssignedTo': { displayName: 'It Alice' }, 'System.CreatedDate': iso(1), 'System.ChangedDate': iso(3), 'Microsoft.VSTS.Common.ClosedDate': iso(3), 'Microsoft.VSTS.Scheduling.StoryPoints': 3, 'Microsoft.VSTS.Scheduling.DueDate': iso(20) } })),
};

(async () => {
  const db = createDb(process.env);
  const cfg = { projects: ['itest'], repos: null, lookbackDays: 45, concurrency: 2, states: stateConfig({}) };
  const q = async (sql) => (await db.query(sql))[0];
  try {
    for (const round of [1, 2]) { // second run must be a no-op (idempotent upserts)
      const s = await runSync({ azure, db, cfg, now: iso(10), log: () => {} });
      assert.ok(s.ok, 'sync ok on round ' + round + ': ' + s.errors);
      const n = async (t, w) => (await q(`SELECT COUNT(*) c FROM ${t} WHERE ${w}`))[0].c;
      assert.strictEqual(await n('pr', `project='itest'`), 2);
      assert.strictEqual(await n('pr_comment', `pr_id BETWEEN ${ID} AND ${ID + 9}`), 1);
      assert.strictEqual(await n('pr_label', `pr_id BETWEEN ${ID} AND ${ID + 9}`), 1);
      assert.strictEqual(await n('work_item', `project='itest'`), 2);
      assert.strictEqual(await n('work_item_pr', `work_item_id BETWEEN ${ID} AND ${ID + 99}`), 1);
    }
    const [pr] = await q(`SELECT status, files_changed, DATE_FORMAT(first_review_at,'%Y-%m-%d %H:%i') fr, DATE_FORMAT(merged_at,'%Y-%m-%d %H:%i') mg FROM pr WHERE pr_id=${ID + 1}`);
    assert.deepStrictEqual({ ...pr }, { status: 'MERGED', files_changed: 4, fr: '2026-12-01 10:00', mg: '2026-12-03 10:00' }, 'UTC round-trip + mapping');
    const [wi] = await q(`SELECT state_category, DATE_FORMAT(closed_at,'%Y-%m-%d %H:%i') c, points, DATE_FORMAT(due_date,'%Y-%m-%d %H:%i') due FROM work_item WHERE id=${ID + 10}`);
    assert.deepStrictEqual({ ...wi, points: Number(wi.points) }, { state_category: 'DONE', c: '2026-12-03 10:00', points: 3, due: '2026-12-20 10:00' });
    await db.query(`INSERT INTO pr (pr_id, repo, project, status, created_at, synced_at) VALUES (${ID + 3}, 'gone-repo', 'itest', 'OPEN', '2026-12-01', '2026-12-09')`);
    const data = await db.loadCheckData(iso(10));
    assert.deepStrictEqual(data.prs.map((p) => p.pr_id), [ID + 2], 'only open PRs refreshed by this run');
    assert.deepStrictEqual(data.tickets.map((t) => t.id).sort(), [ID + 10, ID + 11]);
    assert.deepStrictEqual(data.links, []);
    await db.setJobDay('itest', '2026-12-09'); await db.setJobDay('itest', '2026-12-10');
    assert.strictEqual(await db.getJobDay('itest'), '2026-12-10');
    assert.strictEqual(await db.getJobDay('itest-none'), null);
    unlinked = true;
    await runSync({ azure, db, cfg, now: iso(10), log: () => {} });
    assert.strictEqual((await q(`SELECT COUNT(*) c FROM work_item_pr WHERE pr_id=${ID + 1}`))[0].c, 0, 'a removed link disappears');
    console.log('integration OK');
  } finally {
    for (const [t, w] of [['job_run', `job='itest'`], ['pr_comment', `pr_id BETWEEN ${ID} AND ${ID + 9}`], ['pr_label', `pr_id BETWEEN ${ID} AND ${ID + 9}`], ['work_item_pr', `work_item_id BETWEEN ${ID} AND ${ID + 99}`], ['work_item', `project='itest'`], ['pr', `project='itest'`]]) await db.query(`DELETE FROM ${t} WHERE ${w}`);
    await db.close();
  }
})().catch((e) => { console.error('INTEGRATION FAIL:', e.message); process.exit(1); });
