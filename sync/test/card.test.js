const test = require('node:test');
const assert = require('node:assert');
const { buildMessages, buildFailureMessage } = require('../src/card');

const tz = 'Asia/Dhaka';
const now = new Date('2026-12-24T02:00:00Z');
const ago = (days) => new Date(now.getTime() - days * 86400000);
const pr = (id, o = {}) => ({ pr_id: id, title: 'Fix invoice rounding', author: 'Rahim', is_draft: 0, created_at: ago(3), url: 'https://x/pr/' + id, ...o });
const tk = (id, o = {}) => ({ id, title: 'Invoice totals', assignee: 'Rahim', url: 'https://x/wi/' + id, ...o });
const gaps = (o = {}) => ({ prsWithoutTicket: [], ticketsMissing: [], unchecked: [], ...o });
const build = (g, o = {}) => buildMessages({ gaps: gaps(g), now, tz, ...o });
const body = (m) => m.attachments[0].content.body;
const text = (b) => (b.type === 'RichTextBlock' ? b.inlines.map((i) => i.text).join('') : b.text);
const lines = (msgs) => msgs.flatMap((m) => body(m).map(text));

test('full message: title, summary, sections and rows', () => {
  const msgs = build({
    prsWithoutTicket: [pr(4312), pr(4320, { title: 'new export screen', author: 'Karim', is_draft: 1, created_at: ago(1) }), pr(4321, { created_at: now })],
    ticketsMissing: [{ ticket: tk(881), missing: ['points', 'due date'], prs: [pr(4298)] }, { ticket: tk(902), missing: ['due date'], prs: [] }],
    unchecked: [{ ticketId: 77, prs: [pr(1), pr(2)] }],
  });
  assert.equal(msgs.length, 1);
  assert.deepEqual(lines(msgs), [
    'Daily ticket check: Thu 24 Dec',
    '3 PRs, 2 tickets need attention',
    'PRs without a ticket',
    '#4312  Fix invoice rounding  Rahim  open 3 days',
    '#4320  Draft: new export screen  Karim  open 1 day',
    '#4321  Fix invoice rounding  Rahim  opened today',
    'Tickets missing details',
    '#881  Invoice totals  Rahim  no points, no due date  (PR #4298)',
    '#902  Invoice totals  Rahim  no due date',
    'Could not check these tickets',
    '#77  (PR #1, #2)',
  ]);
  assert.equal(msgs[0].type, 'message');
  assert.equal(msgs[0].attachments[0].contentType, 'application/vnd.microsoft.card.adaptive');
});
test('singular summary; empty sections are omitted', () => {
  const l = lines(build({ prsWithoutTicket: [pr(1)], ticketsMissing: [{ ticket: tk(2), missing: ['points'], prs: [] }] }));
  assert.equal(l[1], '1 PR, 1 ticket need attention');
  assert.ok(!l.includes('Could not check these tickets'));
});
const CLEAR = 'All open PRs have tickets, and all tickets have points and due dates.';
test('all clear', () => assert.deepEqual(lines(build({})), ['Daily ticket check: Thu 24 Dec', CLEAR]));
test('partial sync warns instead of claiming all clear', () => {
  assert.deepEqual(lines(build({}, { failedItems: 1 })).slice(1), ['Warning: 1 item could not be refreshed, so this list may be incomplete.']);
  assert.equal(lines(build({ prsWithoutTicket: [pr(1)] }, { failedItems: 2 }))[2], 'Warning: 2 items could not be refreshed, so this list may be incomplete.');
});
test('unchecked tickets alone are not all clear', () => {
  assert.ok(!lines(build({ unchecked: [{ ticketId: 77, prs: [pr(1)] }] })).includes(CLEAR));
});
test('title date uses the configured timezone', () => {
  assert.match(lines(build({}, { now: new Date('2026-12-23T20:00:00Z') }))[0], /Thu 24 Dec$/);
});
test('numbers link to Azure; no link without a url; fallbacks for missing people', () => {
  const [m] = build({ prsWithoutTicket: [pr(1), pr(2, { url: null, author: null })], ticketsMissing: [{ ticket: tk(3, { assignee: null, title: null }), missing: ['points'], prs: [] }] });
  const rows = body(m).filter((b) => b.type === 'RichTextBlock');
  assert.deepEqual(rows[0].inlines[0].selectAction, { type: 'Action.OpenUrl', url: 'https://x/pr/1' });
  assert.equal('selectAction' in rows[1].inlines[0], false);
  assert.match(text(rows[1]), /unknown author/);
  assert.match(text(rows[2]), /\(no title\)  unassigned/);
});
test('titles are literal text and cut to 80 characters', () => {
  const evil = '**x** [a](http://b)';
  const [m] = build({ prsWithoutTicket: [pr(1, { title: evil }), pr(2, { title: 'y'.repeat(200) })] });
  assert.ok(body(m).some((b) => b.type === 'RichTextBlock' && b.inlines.some((i) => i.type === 'TextRun' && i.text.includes(evil))));
  assert.ok(!body(m).some((b) => b.type === 'TextBlock' && b.text.includes(evil)));
  assert.equal(text(body(m)[4]).match(/y+…?/)[0].length, 80);
});
test('long lists split into messages within the size limit, losing and repeating nothing', () => {
  const msgs = build({ prsWithoutTicket: Array.from({ length: 400 }, (_, i) => pr(1000 + i, { title: 'বাংলা '.repeat(12) })) });
  assert.ok(msgs.length > 1);
  for (const m of msgs) assert.ok(Buffer.byteLength(JSON.stringify(m)) <= 27000);
  const ids = lines(msgs).map((l) => (l.match(/^#(\d+)/) || [])[1]).filter(Boolean);
  assert.deepEqual(ids, Array.from({ length: 400 }, (_, i) => String(1000 + i)));
  msgs.forEach((m, i) => assert.equal(text(body(m)[0]), `Daily ticket check: Thu 24 Dec (${i + 1}/${msgs.length})`));
});
test('failure message', () => {
  const l = body(buildFailureMessage({ now, tz, reason: 'z'.repeat(300) })).map(text);
  assert.deepEqual(l, ['Daily ticket check: Thu 24 Dec', "Today's ticket check could not run. It will retry every 30 minutes.", 'z'.repeat(200)]);
});
