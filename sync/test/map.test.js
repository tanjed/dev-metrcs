const test = require('node:test');
const assert = require('node:assert');
const { mapPr, mapComments, firstReviewAt, classifyState, mapWorkItem, stateConfig } = require('../src/map');

const cfg = stateConfig({});

test('mapPr maps status, branches, dates and drafts', () => {
  const r = mapPr({
    pullRequestId: 7, title: 'Add x', status: 'completed', isDraft: false,
    createdBy: { displayName: 'Alice Rahman' }, repository: { name: 'orders-api' },
    sourceRefName: 'refs/heads/feature/x', targetRefName: 'refs/heads/main',
    creationDate: '2026-12-01T10:00:00Z', closedDate: '2026-12-03T12:30:00Z',
    labels: [{ name: 'rollback' }],
  }, { project: 'Core', filesChanged: 12, firstReviewAt: new Date('2026-12-01T11:00:00Z') });
  assert.equal(r.pr.pr_id, 7);
  assert.equal(r.pr.status, 'MERGED');
  assert.equal(r.pr.source_branch, 'feature/x');
  assert.equal(r.pr.target_branch, 'main');
  assert.equal(r.pr.author, 'Alice Rahman');
  assert.equal(r.pr.merged_at.toISOString(), '2026-12-03T12:30:00.000Z');
  assert.equal(r.pr.closed_at.toISOString(), '2026-12-03T12:30:00.000Z');
  assert.equal(r.pr.files_changed, 12);
  assert.equal(r.pr.project, 'Core');
  assert.deepEqual(r.labels, [{ pr_id: 7, label: 'rollback' }]);
});

test('mapPr: active is OPEN with no merged/closed date; abandoned is CLOSED', () => {
  const base = { pullRequestId: 1, title: 't', createdBy: { displayName: 'A' }, repository: { name: 'r' },
    sourceRefName: 'refs/heads/a', targetRefName: 'refs/heads/main', creationDate: '2026-12-01T00:00:00Z' };
  const open = mapPr({ ...base, status: 'active', isDraft: true }, { project: 'P' }).pr;
  assert.equal(open.status, 'OPEN'); assert.equal(open.is_draft, 1);
  assert.equal(open.merged_at, null); assert.equal(open.closed_at, null);
  const ab = mapPr({ ...base, status: 'abandoned', closedDate: '2026-12-02T00:00:00Z' }, { project: 'P' }).pr;
  assert.equal(ab.status, 'CLOSED'); assert.equal(ab.merged_at, null);
  assert.equal(ab.closed_at.toISOString(), '2026-12-02T00:00:00.000Z');
});

test('mapComments skips system, deleted and empty comments', () => {
  const rows = mapComments(7, [
    { id: 10, comments: [
      { id: 1, commentType: 'text', content: 'please rename', author: { displayName: 'Bob' }, publishedDate: '2026-12-01T11:00:00Z' },
      { id: 2, commentType: 'system', content: 'Bob voted 10', author: { displayName: 'Bob' }, publishedDate: '2026-12-01T11:01:00Z' },
      { id: 3, commentType: 'text', content: 'x', isDeleted: true, author: { displayName: 'Bob' }, publishedDate: '2026-12-01T11:02:00Z' },
      { id: 4, commentType: 'text', content: '   ', author: { displayName: 'Bob' }, publishedDate: '2026-12-01T11:03:00Z' },
    ] },
    { id: 11, isDeleted: true, comments: [{ id: 1, commentType: 'text', content: 'gone', author: { displayName: 'C' }, publishedDate: '2026-12-01T12:00:00Z' }] },
  ]);
  assert.equal(rows.length, 1);
  assert.deepEqual({ ...rows[0], created_at: rows[0].created_at.toISOString() },
    { pr_id: 7, thread_id: 10, comment_id: 1, author: 'Bob', created_at: '2026-12-01T11:00:00.000Z', body: 'please rename' });
});

test('firstReviewAt = earliest comment by someone other than the PR author', () => {
  const t = (s) => new Date(s);
  const rows = [
    { author: 'Alice', created_at: t('2026-12-01T10:05:00Z') },
    { author: 'Bob', created_at: t('2026-12-01T12:00:00Z') },
    { author: 'Carol', created_at: t('2026-12-01T11:00:00Z') },
  ];
  assert.equal(firstReviewAt('Alice', rows).toISOString(), '2026-12-01T11:00:00.000Z');
  assert.equal(firstReviewAt('Alice', [rows[0]]), null);
  assert.equal(firstReviewAt('alice', rows).toISOString(), '2026-12-01T11:00:00.000Z');
});

test('classifyState: configurable lists, case-insensitive, unknown -> TODO, removed -> null', () => {
  assert.equal(classifyState('Done', cfg), 'DONE');
  assert.equal(classifyState('closed', cfg), 'DONE');
  assert.equal(classifyState('Active', cfg), 'DOING');
  assert.equal(classifyState('In Progress', cfg), 'DOING');
  assert.equal(classifyState('New', cfg), 'TODO');
  assert.equal(classifyState('Removed', cfg), null);
  const custom = stateConfig({ DONE_STATES: 'Shipped', DOING_STATES: 'Building' });
  assert.equal(classifyState('Shipped', custom), 'DONE');
  assert.equal(classifyState('Done', custom), 'TODO');
});

test('mapWorkItem maps fields, assignee identity, closed date fallbacks, points', () => {
  const r = mapWorkItem({ id: 42, fields: {
    'System.WorkItemType': 'User Story', 'System.Title': 'Login', 'System.State': 'Done',
    'System.AssignedTo': { displayName: 'Alice Rahman', uniqueName: 'a@x.com' },
    'System.CreatedDate': '2026-11-20T08:00:00Z', 'Microsoft.VSTS.Common.ActivatedDate': '2026-11-25T08:00:00Z',
    'Microsoft.VSTS.Common.ClosedDate': '2026-12-02T09:00:00Z', 'Microsoft.VSTS.Scheduling.StoryPoints': 5,
    'System.IterationPath': 'Core\\Sprint 12', 'System.ChangedDate': '2026-12-02T09:00:00Z',
  } }, 'Core', cfg);
  assert.equal(r.id, 42); assert.equal(r.assignee, 'Alice Rahman'); assert.equal(r.state_category, 'DONE');
  assert.equal(r.closed_at.toISOString(), '2026-12-02T09:00:00.000Z');
  assert.equal(r.activated_at.toISOString(), '2026-11-25T08:00:00.000Z');
  assert.equal(r.points, 5); assert.equal(r.project, 'Core'); assert.equal(r.type, 'User Story');
  // resolved-only item still counts as closed via fallbacks; unassigned -> null assignee
  const r2 = mapWorkItem({ id: 43, fields: { 'System.State': 'Done', 'System.WorkItemType': 'Bug',
    'System.CreatedDate': '2026-12-01T00:00:00Z', 'System.ChangedDate': '2026-12-05T00:00:00Z',
    'Microsoft.VSTS.Common.ResolvedDate': '2026-12-04T00:00:00Z' } }, 'Core', cfg);
  assert.equal(r2.closed_at.toISOString(), '2026-12-04T00:00:00.000Z'); assert.equal(r2.assignee, null);
  const r3 = mapWorkItem({ id: 44, fields: { 'System.State': 'Done', 'System.WorkItemType': 'Task',
    'System.CreatedDate': '2026-12-01T00:00:00Z', 'System.ChangedDate': '2026-12-06T00:00:00Z' } }, 'Core', cfg);
  assert.equal(r3.closed_at.toISOString(), '2026-12-06T00:00:00.000Z');
  assert.equal(mapWorkItem({ id: 45, fields: { 'System.State': 'Removed', 'System.CreatedDate': '2026-12-01T00:00:00Z' } }, 'Core', cfg), null);
});

test('SDK returns numeric enums: PullRequestStatus 1/2/3 and CommentType 3 (system)', () => {
  const base = { pullRequestId: 9, title: 't', createdBy: { displayName: 'A' }, repository: { name: 'r' },
    sourceRefName: 'refs/heads/a', targetRefName: 'refs/heads/main', creationDate: new Date('2026-12-01T00:00:00Z') };
  assert.equal(mapPr({ ...base, status: 1 }, { project: 'P' }).pr.status, 'OPEN');
  assert.equal(mapPr({ ...base, status: 2, closedDate: new Date('2026-12-02T00:00:00Z') }, { project: 'P' }).pr.status, 'CLOSED');
  const m = mapPr({ ...base, status: 3, closedDate: new Date('2026-12-02T00:00:00Z') }, { project: 'P' }).pr;
  assert.equal(m.status, 'MERGED'); assert.equal(m.merged_at.toISOString(), '2026-12-02T00:00:00.000Z');
  const rows = mapComments(9, [{ id: 1, comments: [
    { id: 1, commentType: 1, content: 'real', author: { displayName: 'B' }, publishedDate: new Date('2026-12-01T01:00:00Z') },
    { id: 2, commentType: 3, content: 'system noise', author: { displayName: 'B' }, publishedDate: new Date('2026-12-01T01:01:00Z') },
    { id: 3, commentType: 2, content: 'code change note', author: { displayName: 'B' }, publishedDate: new Date('2026-12-01T01:02:00Z') },
  ] }]);
  assert.deepEqual(rows.map((r) => r.comment_id), [1, 3]); // text and code-change kept; system (id 2) dropped
});

test('classifyState prefers the Azure state category over name guesses; env lists override both', () => {
  const c = stateConfig({});
  assert.equal(classifyState('Approved', c, 'Proposed'), 'TODO');   // Bug/PBI "Approved" is not started
  assert.equal(classifyState('Committed', c, 'InProgress'), 'DOING');
  assert.equal(classifyState('In Review', c, 'InProgress'), 'DOING');
  assert.equal(classifyState('Done', c, 'Completed'), 'DONE');
  assert.equal(classifyState('Resolved', c, 'Resolved'), 'DONE');
  assert.equal(classifyState('Removed', c, 'Removed'), null);
  assert.equal(classifyState('Mystery', c, undefined), 'TODO');       // no category: fall back to name lists
  assert.equal(classifyState('Active', c, undefined), 'DOING');
  const ov = stateConfig({ DONE_STATES: 'Approved' });
  assert.equal(classifyState('Approved', ov, 'Proposed'), 'DONE');    // explicit env list wins
});

test('mapWorkItem looks the category up per type and state', () => {
  const f = (state, type) => ({ id: 1, fields: { 'System.State': state, 'System.WorkItemType': type, 'System.CreatedDate': '2026-12-01T00:00:00Z', 'System.ChangedDate': '2026-12-02T00:00:00Z' } });
  const cats = { 'bug|approved': 'Proposed', 'task|in review': 'InProgress' };
  assert.equal(mapWorkItem(f('Approved', 'Bug'), 'P', cfg, cats).state_category, 'TODO');
  assert.equal(mapWorkItem(f('In Review', 'Task'), 'P', cfg, cats).state_category, 'DOING');
  assert.equal(mapWorkItem(f('Approved', 'Bug'), 'P', cfg).state_category, 'TODO'); // categories optional
});

const { reviewVotes } = require('../src/map');
test('reviewVotes: VoteUpdate system threads become review events (voter + time); other system threads ignored', () => {
  const vote = (id, who, at, type = { $type: 'System.String', $value: 'VoteUpdate' }) => ({ id, properties: { CodeReviewThreadType: type },
    comments: [{ id: 1, commentType: 3, content: `${who} voted 10`, author: { displayName: who }, publishedDate: at }] });
  const rows = reviewVotes([
    vote(1, 'Bob', '2026-12-01T12:00:00Z'),
    vote(2, 'Carol', '2026-12-01T13:00:00Z', 'VoteUpdate'),               // plain-string form
    vote(3, 'Dan', '2026-12-01T14:00:00Z', { $value: 'PolicyStatusUpdate' }), // not a vote
    { id: 4, comments: [{ id: 1, commentType: 1, content: 'hi', author: { displayName: 'Eve' }, publishedDate: '2026-12-01T15:00:00Z' }] }, // normal thread
    { ...vote(5, 'Fay', '2026-12-01T16:00:00Z'), isDeleted: true },
  ]);
  assert.deepEqual(rows.map((r) => [r.author, r.created_at.toISOString()]),
    [['Bob', '2026-12-01T12:00:00.000Z'], ['Carol', '2026-12-01T13:00:00.000Z']]);
  assert.deepEqual(reviewVotes(undefined), []);
});

test('web urls: PR and ticket links are built from org/project/repo (null when org unknown)', () => {
  const raw = { pullRequestId: 77, title: 't', status: 1, createdBy: { displayName: 'A' }, repository: { name: 'my repo' },
    sourceRefName: 'refs/heads/a', targetRefName: 'refs/heads/main', creationDate: '2026-12-01T00:00:00Z' };
  assert.equal(mapPr(raw, { project: 'Core Team', org: 'Acme' }).pr.url, 'https://dev.azure.com/Acme/Core%20Team/_git/my%20repo/pullrequest/77');
  assert.equal(mapPr(raw, { project: 'P' }).pr.url, null);
  const wi = { id: 5, fields: { 'System.State': 'Done', 'System.WorkItemType': 'Bug', 'System.CreatedDate': '2026-12-01T00:00:00Z', 'System.ChangedDate': '2026-12-02T00:00:00Z' } };
  assert.equal(mapWorkItem(wi, 'Core Team', cfg, undefined, 'Acme').url, 'https://dev.azure.com/Acme/Core%20Team/_workitems/edit/5');
  assert.equal(mapWorkItem(wi, 'Core Team', cfg).url, null);
});

test('mapWorkItem: due date and first available points field; zero is a value', () => {
  const S = 'Microsoft.VSTS.Scheduling.';
  const wi = (f) => ({ id: 1, fields: { 'System.State': 'Active', 'System.WorkItemType': 'Task', 'System.ChangedDate': '2026-12-02T00:00:00Z', ...f } });
  const m = (f, field) => mapWorkItem(wi(f), 'P', cfg, undefined, 'o', field);
  assert.equal(m({ [S + 'DueDate']: '2026-12-30T00:00:00Z' }).due_date.toISOString(), '2026-12-30T00:00:00.000Z');
  assert.equal(m({}).due_date, null);
  assert.equal(m({ [S + 'TargetDate']: '2026-12-31T00:00:00Z' }, S + 'TargetDate').due_date.toISOString(), '2026-12-31T00:00:00.000Z');
  assert.equal(m({ [S + 'Effort']: 8 }).points, 8);
  assert.equal(m({ [S + 'Size']: 2 }).points, 2);
  assert.equal(m({ [S + 'StoryPoints']: 0, [S + 'Effort']: 8 }).points, 0);
  assert.equal(m({}).points, null);
});
