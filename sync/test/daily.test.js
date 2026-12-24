const test = require('node:test');
const assert = require('node:assert');
const { isDue, createDaily } = require('../src/daily');
const { loadCheckConfig } = require('../src/config');

const dhaka = (hm, day = 24) => new Date(`2026-12-${day}T${hm}:00+06:00`);
const base = { time: '08:00', tz: 'Asia/Dhaka', lastDay: null, lastAttemptAt: null };

test('isDue: from 08:00 local time, once per day, 30 minutes between attempts', () => {
  assert.equal(isDue({ ...base, now: dhaka('07:59') }), false);
  assert.equal(isDue({ ...base, now: dhaka('08:00') }), true);
  assert.equal(isDue({ ...base, now: dhaka('15:00'), lastDay: '2026-12-23' }), true);
  assert.equal(isDue({ ...base, now: dhaka('15:00'), lastDay: '2026-12-24' }), false);
  assert.equal(isDue({ ...base, now: dhaka('00:30', 25), lastDay: '2026-12-24' }), false); // midnight is 00, not 24
  assert.equal(isDue({ ...base, now: dhaka('08:29'), lastAttemptAt: dhaka('08:00') }), false);
  assert.equal(isDue({ ...base, now: dhaka('08:30'), lastAttemptAt: dhaka('08:00') }), true);
});

function setup({ webhookUrl = 'https://hook' } = {}) {
  const s = { at: dhaka('08:00'), syncs: 0, posted: [], days: {}, logs: [], syncResult: null, syncError: null, postError: null, dbDown: false };
  const guard = (fn) => async (...a) => { if (s.dbDown) throw new Error('ECONNREFUSED'); return fn(...a); };
  const db = {
    init: guard(() => {}),
    getJobDay: guard((j) => s.days[j] || null),
    setJobDay: guard((j, d) => { s.days[j] = d; }),
    loadCheckData: guard(() => ({ prs: [{ pr_id: 7, title: 'x', author: 'A', created_at: dhaka('08:00', 20), url: null }], links: [], tickets: [] })),
  };
  s.daily = createDaily({
    db, cfg: { time: '08:00', tz: 'Asia/Dhaka', webhookUrl }, now: () => s.at, log: (m) => s.logs.push(m),
    sync: async () => { s.syncs++; if (s.syncError) throw s.syncError; return s.syncResult || { ok: true, prs: 1, workItems: 0, errors: [], runAt: s.at, unreadableTickets: [] }; },
    post: async (url, m) => { if (s.postError) throw s.postError; s.posted.push(JSON.stringify(m)); },
  });
  return s;
}

test('success posts the list, marks the day, and does not repeat', async () => {
  const s = setup();
  await s.daily.tick();
  assert.equal(s.posted.length, 1); assert.match(s.posted[0], /#7/);
  assert.equal(s.days['daily-check'], '2026-12-24');
  s.at = dhaka('09:00'); await s.daily.tick();
  assert.equal(s.syncs, 1);
  s.at = dhaka('08:00', 25); await s.daily.tick();
  assert.equal(s.posted.length, 2);
});

test('failed sync: one failure notice across retries, then recovery posts the list', async () => {
  const s = setup(); s.syncError = new Error('HTTP 401');
  for (const t of ['08:00', '08:30', '09:00']) { s.at = dhaka(t); await s.daily.tick(); }
  assert.equal(s.syncs, 3);
  assert.equal(s.posted.length, 1); assert.match(s.posted[0], /could not run/); assert.match(s.posted[0], /401/);
  assert.equal(s.days['daily-check'], undefined);
  s.syncError = null; s.at = dhaka('09:30'); await s.daily.tick();
  assert.match(s.posted[1], /#7/); assert.equal(s.days['daily-check'], '2026-12-24');
});

test('a sync that stored nothing and has errors is a failure, not an all-clear', async () => {
  const s = setup(); s.syncResult = { ok: false, prs: 0, workItems: 0, errors: ['repos of P: 401'], runAt: s.at, unreadableTickets: [] };
  await s.daily.tick();
  assert.match(s.posted[0], /could not run/);
});

test('a partial sync still posts, with a warning', async () => {
  const s = setup(); s.syncResult = { ok: false, prs: 1, workItems: 0, errors: ['PR 9: 500'], runAt: s.at, unreadableTickets: [] };
  await s.daily.tick();
  assert.match(s.posted[0], /1 item could not be refreshed/); assert.equal(s.days['daily-check'], '2026-12-24');
});

test('a failed post leaves the day unmarked and is retried', async () => {
  const s = setup(); s.postError = new Error('HTTP 500');
  await s.daily.tick();
  assert.equal(s.days['daily-check'], undefined);
  s.postError = null; s.at = dhaka('08:30'); await s.daily.tick();
  assert.equal(s.days['daily-check'], '2026-12-24');
  assert.match(s.posted.at(-1), /#7/);
});

test('dry run returns the messages, posts nothing, marks nothing', async () => {
  const s = setup();
  const r = await s.daily.run({ dryRun: true });
  assert.match(JSON.stringify(r.messages), /#7/);
  assert.deepEqual([s.posted.length, s.days], [0, {}]);
  await s.daily.tick(); // and does not count as today's attempt
  assert.equal(s.posted.length, 1);
});

test('no webhook URL: syncs once, logs the message, does not repeat that day', async () => {
  const s = setup({ webhookUrl: '' });
  await s.daily.tick(); s.at = dhaka('12:00'); await s.daily.tick();
  assert.equal(s.syncs, 1); assert.equal(s.posted.length, 0);
  assert.deepEqual(s.days, {});
  assert.match(s.logs.join('\n'), /#7/);
});

test('tick waits for a run already in progress instead of starting another', async () => {
  const s = setup();
  await Promise.all([s.daily.run({}), s.daily.run({}), s.daily.tick()]);
  assert.equal(s.syncs, 1); assert.equal(s.posted.length, 1);
});

test('tick never rejects when the database is unreachable, and recovers on the next tick', async () => {
  const s = setup(); s.dbDown = true;
  await s.daily.tick();
  s.dbDown = false; s.at = dhaka('08:01'); await s.daily.tick();
  assert.equal(s.posted.length, 1);
});

test('loadCheckConfig: defaults and clear errors', () => {
  assert.deepEqual(loadCheckConfig({}), { time: '08:00', tz: 'Asia/Dhaka', webhookUrl: '' });
  assert.throws(() => loadCheckConfig({ CHECK_TIME: '25:00' }), /CHECK_TIME/);
  assert.throws(() => loadCheckConfig({ CHECK_TZ: 'Mars/Base' }), /CHECK_TZ/);
});
