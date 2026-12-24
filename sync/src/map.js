// Pure mapping from Azure DevOps API objects to our own table rows. No I/O here.

const list = (s, dflt) => (s || dflt).split(',').map((x) => x.trim().toLowerCase()).filter(Boolean);

function stateConfig(env) {
  return {
    done: list(env.DONE_STATES, 'Done,Closed,Resolved,Completed'),
    doing: list(env.DOING_STATES, 'Active,In Progress,Committed,Doing,Ready For Test,In Review'),
    removed: list(env.REMOVED_STATES, 'Removed'),
    override: Boolean((env.DONE_STATES || '').trim() || (env.DOING_STATES || '').trim()), // explicit lists beat Azure's categories
  };
}

// Azure DevOps state categories (from the work item type definition) -> our three buckets; Removed -> skipped.
const CATEGORY = { proposed: 'TODO', inprogress: 'DOING', resolved: 'DONE', completed: 'DONE', removed: null };

function classifyState(state, cfg, category) {
  const s = String(state || '').trim().toLowerCase();
  if (!cfg.override && category && Object.prototype.hasOwnProperty.call(CATEGORY, String(category).toLowerCase())) {
    return CATEGORY[String(category).toLowerCase()];
  }
  if (cfg.removed.includes(s)) return null;
  if (cfg.done.includes(s)) return 'DONE';
  if (cfg.doing.includes(s)) return 'DOING';
  return 'TODO';
}

const date = (v) => (v ? new Date(v) : null);
const branch = (ref) => String(ref || '').replace(/^refs\/heads\//, '');
// The SDK deserialises enums to numbers (PullRequestStatus 1/2/3, CommentType 3 = system); raw REST gives strings.
const PR_STATUS = { active: 'OPEN', 1: 'OPEN', abandoned: 'CLOSED', 2: 'CLOSED', completed: 'MERGED', 3: 'MERGED' };
const isSystem = (t) => String(t).toLowerCase() === 'system' || t === 3;

const seg = encodeURIComponent;
const base = (org, project) => (org ? `https://dev.azure.com/${seg(org)}/${seg(project)}` : null);

function mapPr(pr, { project, org, filesChanged = 0, firstReviewAt = null }) {
  const status = PR_STATUS[String(pr.status).toLowerCase()] || 'OPEN';
  const closed = status === 'OPEN' ? null : date(pr.closedDate);
  return {
    pr: {
      pr_id: pr.pullRequestId,
      repo: pr.repository && pr.repository.name,
      project,
      title: pr.title || '',
      author: (pr.createdBy && pr.createdBy.displayName) || null,
      source_branch: branch(pr.sourceRefName),
      target_branch: branch(pr.targetRefName),
      status,
      is_draft: pr.isDraft ? 1 : 0,
      created_at: date(pr.creationDate),
      first_review_at: firstReviewAt,
      merged_at: status === 'MERGED' ? closed : null,
      closed_at: closed,
      files_changed: filesChanged,
      url: org ? `${base(org, project)}/_git/${seg(pr.repository && pr.repository.name)}/pullrequest/${pr.pullRequestId}` : null,
    },
    labels: (pr.labels || []).filter((l) => l && l.name).map((l) => ({ pr_id: pr.pullRequestId, label: l.name })),
  };
}

function mapComments(prId, threads) {
  const rows = [];
  for (const t of threads || []) {
    if (t.isDeleted) continue;
    for (const c of t.comments || []) {
      if (c.isDeleted) continue;
      if (isSystem(c.commentType)) continue;
      if (!String(c.content || '').trim()) continue;
      rows.push({
        pr_id: prId, thread_id: t.id, comment_id: c.id,
        author: (c.author && c.author.displayName) || null,
        created_at: date(c.publishedDate), body: c.content,
      });
    }
  }
  return rows;
}

// Votes (approve/reject/...) are system threads typed VoteUpdate; the comment author is the voter.
function reviewVotes(threads) {
  const rows = [];
  for (const t of threads || []) {
    if (t.isDeleted) continue;
    const type = t.properties && t.properties.CodeReviewThreadType;
    if ((type && type.$value !== undefined ? type.$value : type) !== 'VoteUpdate') continue;
    const c = (t.comments || [])[0];
    if (c && c.author && c.author.displayName) rows.push({ author: c.author.displayName, created_at: date(c.publishedDate) });
  }
  return rows;
}

function firstReviewAt(prAuthor, comments) {
  const me = String(prAuthor || '').toLowerCase();
  let best = null;
  for (const c of comments) {
    if (String(c.author || '').toLowerCase() === me) continue;
    if (!best || c.created_at < best) best = c.created_at;
  }
  return best;
}

const SCHEDULING = 'Microsoft.VSTS.Scheduling.';
const POINT_FIELDS = ['StoryPoints', 'Effort', 'Size'].map((f) => SCHEDULING + f); // Agile, Scrum, CMMI templates
const DUE_DATE_FIELD = SCHEDULING + 'DueDate';

function mapWorkItem(wi, project, cfg, categories, org, dueDateField = DUE_DATE_FIELD) {
  const f = wi.fields || {};
  const azCategory = categories && categories[`${String(f['System.WorkItemType'] || '').toLowerCase()}|${String(f['System.State'] || '').toLowerCase()}`];
  const category = classifyState(f['System.State'], cfg, azCategory);
  if (category === null) return null;
  const assignee = f['System.AssignedTo'];
  const changed = date(f['System.ChangedDate']);
  const closed = category === 'DONE'
    ? date(f['Microsoft.VSTS.Common.ClosedDate']) || date(f['Microsoft.VSTS.Common.ResolvedDate']) || date(f['Microsoft.VSTS.Common.StateChangeDate']) || changed
    : null;
  const points = POINT_FIELDS.map((k) => f[k]).find((v) => v != null);
  return {
    id: wi.id, project,
    type: f['System.WorkItemType'] || null, title: f['System.Title'] || '',
    assignee: assignee ? (assignee.displayName || String(assignee)) : null,
    state: f['System.State'], state_category: category,
    created_at: date(f['System.CreatedDate']),
    activated_at: date(f['Microsoft.VSTS.Common.ActivatedDate']),
    closed_at: closed,
    points: points === undefined ? null : points,
    due_date: date(f[dueDateField]),
    iteration: f['System.IterationPath'] || null,
    changed_at: changed,
    url: org ? `${base(org, project)}/_workitems/edit/${wi.id}` : null,
  };
}

module.exports = { stateConfig, classifyState, mapPr, mapComments, reviewVotes, firstReviewAt, mapWorkItem, POINT_FIELDS, DUE_DATE_FIELD };
