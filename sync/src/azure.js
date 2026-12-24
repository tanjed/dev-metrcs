const azdev = require('azure-devops-node-api');
const { PullRequestStatus, PullRequestTimeRangeType } = require('azure-devops-node-api/interfaces/GitInterfaces');
const { WorkItemErrorPolicy } = require('azure-devops-node-api/interfaces/WorkItemTrackingInterfaces');
const { POINT_FIELDS, DUE_DATE_FIELD } = require('./map');

const WI_FIELDS = ['System.TeamProject', 'System.Id', 'System.WorkItemType', 'System.Title', 'System.State', 'System.AssignedTo', 'System.CreatedDate',
  'System.ChangedDate', 'System.IterationPath', 'Microsoft.VSTS.Common.ActivatedDate', 'Microsoft.VSTS.Common.ClosedDate',
  'Microsoft.VSTS.Common.ResolvedDate', 'Microsoft.VSTS.Common.StateChangeDate', ...POINT_FIELDS];

// Asking for a field the organization does not have fails the whole request.
function existingFields(wanted, available) {
  const have = new Set(available.map((f) => f.toLowerCase()));
  return wanted.filter((f) => have.has(f.toLowerCase()));
}

async function retry(fn, tries = 4) {
  for (let i = 1; ; i++) {
    try { return await fn(); } catch (e) {
      const code = e && (e.statusCode || e.code);
      const transient = [429, 500, 502, 503, 504, 'ECONNRESET', 'ETIMEDOUT', 'ENOTFOUND', 'EAI_AGAIN'].includes(code);
      if (!transient || i >= tries) throw e;
      await new Promise((r) => setTimeout(r, 500 * 2 ** i));
    }
  }
}

async function pages(fetchPage, size = 100) {
  const out = [];
  for (let skip = 0; ; skip += size) {
    const page = await retry(() => fetchPage(skip, size));
    out.push(...page);
    if (page.length < size) return out;
  }
}

function connectError(org, e) {
  const code = e && e.statusCode ? ` (HTTP ${e.statusCode})` : '';
  return new Error(`cannot use Azure DevOps organization "${org}"${code}: check AZURE_DEVOPS_ORG and AZURE_DEVOPS_PAT (needs Code: Read and Work Items: Read). Details: ${e && e.message}`);
}

async function createAzure({ org, pat, dueDateField = DUE_DATE_FIELD }) {
  const conn = new azdev.WebApi(`https://dev.azure.com/${encodeURIComponent(org)}`, azdev.getPersonalAccessTokenHandler(pat));
  let git, wit;
  try { git = await conn.getGitApi(); wit = await conn.getWorkItemTrackingApi(); } catch (e) { throw connectError(org, e); }
  const wiqlStr = (s) => String(s).replace(/'/g, "''");

  let fields = null; // loaded once, on the first work item request
  const workItemFields = async () => {
    if (fields) return fields;
    fields = existingFields([...new Set([...WI_FIELDS, dueDateField])], (await retry(() => wit.getFields())).map((f) => f.referenceName));
    if (!fields.includes(dueDateField)) console.error(`WARNING: this organization has no field "${dueDateField}" (DUE_DATE_FIELD), so every ticket will look like it has no due date`);
    return fields;
  };

  return {
    listRepos: async (project) => (await retry(() => git.getRepositories(project))).filter((r) => !r.isDisabled).map((r) => ({ id: r.id, name: r.name })),

    // open PRs of any age + PRs created or closed inside the lookback, de-duplicated
    async listPullRequests(project, repo, since) {
      const q = (criteria) => pages((skip, top) => git.getPullRequests(repo.id, { ...criteria }, project, undefined, skip, top));
      const [active, created, closed] = await Promise.all([
        q({ status: PullRequestStatus.Active }),
        q({ status: PullRequestStatus.All, minTime: since, queryTimeRangeType: PullRequestTimeRangeType.Created }),
        q({ status: PullRequestStatus.All, minTime: since, queryTimeRangeType: PullRequestTimeRangeType.Closed }),
      ]);
      return [...new Map([...active, ...created, ...closed].map((p) => [p.pullRequestId, p])).values()];
    },

    getThreads: (project, repoId, prId) => retry(() => git.getThreads(repoId, prId, project)),

    // PR size: distinct files in the latest iteration (Azure DevOps exposes no line counts)
    async countChangedFiles(project, repoId, prId) {
      const iterations = await retry(() => git.getPullRequestIterations(repoId, prId, project));
      if (!iterations.length) return 0;
      const last = Math.max(...iterations.map((i) => i.id));
      const paths = new Set();
      for (let skip = 0; ;) {
        const res = await retry(() => git.getPullRequestIterationChanges(repoId, prId, last, project, 2000, skip));
        for (const c of res.changeEntries || []) paths.add((c.item && c.item.path) || String(c.changeTrackingId));
        if (!res.nextSkip) break;
        skip = res.nextSkip;
      }
      return paths.size;
    },

    getPrWorkItemIds: async (project, repoId, prId) => (await retry(() => git.getPullRequestWorkItemRefs(repoId, prId, project))).map((r) => Number(r.id)).filter(Number.isFinite),

    // state name -> category per work item type, e.g. { 'bug|approved': 'Proposed' } (Proposed/InProgress/Resolved/Completed/Removed)
    async getStateCategories(project) {
      const out = {};
      for (const t of await retry(() => wit.getWorkItemTypes(project))) {
        for (const s of t.states || []) out[`${String(t.name).toLowerCase()}|${String(s.name).toLowerCase()}`] = s.category;
      }
      return out;
    },

    async queryWorkItemIds(project, since, types) {
      const day = since.toISOString().slice(0, 10);
      const typeFilter = types && types.length ? ` AND [System.WorkItemType] IN (${types.map((t) => `'${wiqlStr(t)}'`).join(', ')})` : '';
      const wiql = `SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = '${wiqlStr(project)}' AND [System.ChangedDate] >= '${day}'${typeFilter}`;
      const res = await retry(() => wit.queryByWiql({ query: wiql }, { project }));
      return (res.workItems || []).map((w) => w.id);
    },

    // ids that are deleted or not visible to the PAT are left out of the result
    async getWorkItems(ids) {
      const out = [];
      if (!ids.length) return out;
      const wanted = await workItemFields();
      for (let i = 0; i < ids.length; i += 200) out.push(...await retry(() => wit.getWorkItems(ids.slice(i, i + 200), wanted, undefined, undefined, WorkItemErrorPolicy.Omit)));
      return out.filter(Boolean);
    },
  };
}

module.exports = { createAzure, existingFields, connectError, retry, pages };
