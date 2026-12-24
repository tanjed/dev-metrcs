const test = require('node:test');
const assert = require('node:assert');
const { findGaps } = require('../src/gaps');

const day = (n) => new Date(Date.UTC(2026, 11, n));
const pr = (id, o = {}) => ({ pr_id: id, title: 't' + id, author: 'Alice', is_draft: 0, created_at: day(id), url: 'u' + id, ...o });
const ticket = (id, o = {}) => ({ id, title: 'w' + id, assignee: 'Bob', state_category: 'DOING', points: 3, due_date: day(20), url: 'w' + id, ...o });
const link = (wi, p) => ({ work_item_id: wi, pr_id: p });
const find = (o) => findGaps({ prs: [], links: [], tickets: [], unreadable: [], ...o });
const missing = (g) => g.ticketsMissing.map((x) => [x.ticket.id, x.missing]);

test('each ticket appears once with all its PRs; complete tickets are left out', () => {
  const g = find({ prs: [pr(1), pr(2)], links: [link(10, 1), link(10, 2), link(11, 1)],
    tickets: [ticket(10, { points: null, due_date: null }), ticket(11, { points: 0 })] });
  assert.deepEqual(g.prsWithoutTicket, []);
  assert.deepEqual(missing(g), [[10, ['points', 'due date']]]);
  assert.deepEqual(g.ticketsMissing[0].prs.map((p) => p.pr_id), [1, 2]);
});
test('names only the missing detail', () => {
  assert.deepEqual(missing(find({ tickets: [ticket(2, { due_date: null }), ticket(1, { points: null })] })), [[1, ['points']], [2, ['due date']]]);
});
test('zero points count as points, also when MySQL returns a decimal string', () => {
  assert.deepEqual(missing(find({ tickets: [ticket(1, { points: '0.00' }), ticket(2, { points: 0 })] })), []);
});
test('PRs without a ticket: drafts included, oldest first', () => {
  const g = find({ prs: [pr(5), pr(3, { is_draft: 1 })] });
  assert.deepEqual(g.prsWithoutTicket.map((p) => p.pr_id), [3, 5]);
});
test('a link to something that is not a ticket (Epic, removed) does not count as a ticket', () => {
  assert.deepEqual(find({ prs: [pr(1)], links: [link(77, 1)] }).prsWithoutTicket.map((p) => p.pr_id), [1]);
});
test('an unreadable ticket is unchecked, never missing', () => {
  const g = find({ prs: [pr(1)], links: [link(77, 1)], unreadable: [77] });
  assert.deepEqual(g.prsWithoutTicket, []);
  assert.deepEqual(g.ticketsMissing, []);
  assert.deepEqual(g.unchecked.map((u) => [u.ticketId, u.prs.map((p) => p.pr_id)]), [[77, [1]]]);
});
test('unreadable tickets linked only to closed PRs are left out', () => {
  assert.deepEqual(find({ unreadable: [77] }).unchecked, []);
});
test('bot PRs are ignored', () => {
  const g = find({ prs: [pr(1, { author: 'Azure-Pipelines' }), pr(2, { author: 'Project Collection Build Service (x)' }), pr(3, { author: null })] });
  assert.deepEqual(g.prsWithoutTicket.map((p) => p.pr_id), [3]);
});
test('without a PR only in-progress tickets are checked; with an open PR any state is', () => {
  const none = { points: null };
  const g = find({ prs: [pr(1)], links: [link(3, 1), link(4, 1)],
    tickets: [ticket(1, { ...none, state_category: 'TODO' }), ticket(2, { ...none, state_category: 'DONE' }), ticket(3, { ...none, state_category: 'DONE' }), ticket(4, { ...none, state_category: 'TODO' }), ticket(5, none)] });
  assert.deepEqual(g.ticketsMissing.map((x) => x.ticket.id), [3, 4, 5]);
});
