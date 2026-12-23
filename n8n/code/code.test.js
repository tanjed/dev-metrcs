const test = require('node:test');
const assert = require('node:assert');
const { totals } = require('./totals.js');
const { gateGap } = require('./gate_gap.js');
const { buildCards, wrap } = require('./cards.js');

const threads = [
  { pr_key: 1, comments: [{ id: 'a', reviewer: 'DEV_02', in_window: true }, { id: 'b', reviewer: 'DEV_02', in_window: true }, { id: 'c', reviewer: 'DEV_02', in_window: true }] },
  { pr_key: 2, comments: [{ id: 'd', reviewer: 'DEV_03', in_window: true }, { id: 'old', reviewer: 'DEV_03', in_window: false }] },
];
const grades = [
  { pr_key: 1, comments: [{ id: 'a', tier: 'L0' }, { id: 'b', tier: 'L3' }, { id: 'c', tier: 'L4' }] },
  { pr_key: 2, comments: [{ id: 'old', tier: 'L0' }] }, // 'd' not graded
];

test('totals: weighted index over graded comments, rubric weights L0=0 L3=3 L4=5', () => {
  const t = totals(grades, threads, 3);
  assert.strictEqual(t.DEV_02.graded, 3);
  assert.strictEqual(t.DEV_02.weighted_index, 2.67); // (0+3+5)/3
  assert.strictEqual(t.DEV_02.low_sample, false);
});
test('totals: below minGraded -> null index + low_sample', () => {
  const t = totals(grades, threads, 3);
  assert.strictEqual(t.DEV_03.weighted_index, null);
  assert.strictEqual(t.DEV_03.low_sample, true);
});
test('totals: comment the LLM skipped counts UNCLASSIFIED; out-of-window ignored', () => {
  const t = totals(grades, threads, 3);
  assert.strictEqual(t.DEV_03.tiers.UNCLASSIFIED, 1);
  assert.strictEqual(t.DEV_03.tiers.L0, 0);
});

test('gateGap: only when root PR has an L0 comment', () => {
  const rework = [{ pr_key: 112, root_pr_key: 111 }, { pr_key: 107, root_pr_key: 102 }, { pr_key: 108, root_pr_key: null }];
  const g = [{ pr_key: 111, comments: [{ id: 'x', tier: 'L0' }] }, { pr_key: 102, comments: [{ id: 'y', tier: 'L3' }] }];
  const out = gateGap(rework, g);
  assert.deepStrictEqual(out.map(o => o.pr_key), [112]);
  assert.match(out[0].note, /L0/);
});

const aliasMap = [{ alias: 'DEV_01', real_name: 'Alice Rahman' }, { alias: 'REPO_01', real_name: 'api' }];
const base = (n) => ({
  metrics: Array.from({ length: n }, (_, i) => ({ dev: 'DEV_01', merged_feature_prs: i, open_active_prs: 0, draft_prs: 0, stale_open_prs: 0, abandoned_prs: 0, oversized_prs: 0, same_branch_repeat_prs: 0, hotfixes_executed: 0, median_pickup_mins: 60, reviews_given_prs: 1, review_comments: 2, review_load_share_pct: 10 })),
  totals: { DEV_01: { tiers: { L0: 1, L1: 0, L2: 0, L3: 1, L4: 0, UNCLASSIFIED: 0 }, graded: 2, weighted_index: null, low_sample: true } },
  gateGaps: [], rework: [], flagged: [], aliasMap, grafanaUrl: '', windowLabel: '2026-12-07 to 2026-12-22',
  narrative: { executive_summary: 'DEV_01 shipped in REPO_01.', developers: { DEV_01: { work_flow: 'ok', review_quality: 'ok', rework_context: '', focus_question: 'why?' } }, caveats: [] },
});

test('cards: 200 developer rows split into cards each <= 27000 bytes', () => {
  const { leads } = buildCards(base(200));
  assert.ok(leads.length > 1);
  for (const c of leads) assert.ok(Buffer.byteLength(JSON.stringify(c)) <= 27000);
});
test('cards: aliases are replaced by real names, none leak', () => {
  const { leads } = buildCards(base(3));
  const all = JSON.stringify(leads);
  assert.ok(!/\b(DEV|REPO)_\d+\b/.test(all));
  assert.ok(all.includes('Alice Rahman'));
});
test('cards: empty window -> single no-activity card', () => {
  const { leads } = buildCards({ ...base(0), metrics: [], totals: {}, narrative: { executive_summary: '', developers: {}, caveats: [] } });
  assert.strictEqual(leads.length, 1);
  assert.match(JSON.stringify(leads[0]), /No PR or ticket activity/);
});
test('wrap: message envelope with adaptive card attachment', () => {
  const w = wrap({ type: 'AdaptiveCard', body: [] });
  assert.strictEqual(w.attachments[0].contentType, 'application/vnd.microsoft.card.adaptive');
});

const tix = (dev, o = {}) => ({ dev, tickets_done: 3, bugs_done: 1, in_progress: 1, not_started: 2, points_done: 8, avg_cycle_days: 3.5, done_without_merged_pr: 1, open_with_merged_pr: 0, ...o });
test('cards: ticket throughput table with real names, one row per developer', () => {
  const { leads } = buildCards({ ...base(1), tickets: [tix('DEV_01'), tix('DEV_01', { tickets_done: 0, avg_cycle_days: null })] });
  const all = JSON.stringify(leads);
  assert.match(all, /Ticket Throughput/);
  assert.ok(!/\b(DEV|REPO)_\d+\b/.test(all));
  const t = JSON.parse(all).flatMap(c => c.attachments[0].content.body).find(b => b.type === 'Table' && /Done/.test(JSON.stringify(b.rows[0])));
  assert.strictEqual(t.rows.length, 3); // header + 2
  assert.match(JSON.stringify(t.rows[1]), /Alice Rahman/);
  assert.match(JSON.stringify(t.rows[2]), /—/); // null cycle days shows a dash
});
test('cards: tickets only (no PR activity) still produces a report, not the empty card', () => {
  const { leads } = buildCards({ ...base(0), metrics: [], totals: {}, tickets: [tix('DEV_01')], narrative: { executive_summary: 'tickets moved', developers: {}, caveats: [] } });
  const all = JSON.stringify(leads);
  assert.match(all, /Ticket Throughput/);
  assert.doesNotMatch(all, /No PR activity/);
});
test('cards: no PRs and no tickets -> empty card says no activity', () => {
  const { leads } = buildCards({ ...base(0), metrics: [], tickets: [], totals: {}, narrative: { executive_summary: '', developers: {}, caveats: [] } });
  assert.match(JSON.stringify(leads[0]), /No PR or ticket activity/);
});
test('cards: 150 ticket rows split into cards each <= 27000 bytes', () => {
  const { leads } = buildCards({ ...base(0), metrics: [], totals: {}, tickets: Array.from({ length: 150 }, () => tix('DEV_01')), narrative: { executive_summary: 's', developers: {}, caveats: [] } });
  assert.ok(leads.length > 1);
  for (const c of leads) assert.ok(Buffer.byteLength(JSON.stringify(c)) <= 27000);
});
