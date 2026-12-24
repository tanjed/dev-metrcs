const { mapPr, mapComments, reviewVotes, firstReviewAt, mapWorkItem } = require('./map');

async function pool(items, size, fn) {
  const out = [];
  let i = 0;
  await Promise.all(Array.from({ length: Math.min(size, items.length) }, async () => {
    while (i < items.length) { const idx = i++; out[idx] = await fn(items[idx]); }
  }));
  return out;
}

// One full sync. `azure` and `db` are injected so this is testable without the network or MySQL.
async function runSync({ azure, db, cfg, now = new Date(), log = console.log }) {
  const since = new Date(now.getTime() - cfg.lookbackDays * 86400000);
  const sum = { ok: true, prs: 0, comments: 0, workItems: 0, errors: [], runAt: now, unreadableTickets: [] };
  const fail = (msg) => { sum.ok = false; sum.errors.push(msg); log('ERROR ' + msg); };

  await db.init();
  const prLinks = []; // [{work_item_id, pr_id}]
  const syncedPrs = [];
  const fetched = new Set(); // work item ids Azure returned in this run

  const categoryCache = {};
  async function categoriesOf(project) {
    if (!(project in categoryCache)) {
      try { categoryCache[project] = azure.getStateCategories ? await azure.getStateCategories(project) : undefined; }
      catch (e) { categoryCache[project] = undefined; log(`state categories of ${project} unavailable (${e.message}); using state-name lists`); }
    }
    return categoryCache[project];
  }
  const types = cfg.ticketTypes && cfg.ticketTypes.map((t) => t.toLowerCase());
  async function storeWorkItems(items, defaultProject) {
    const rows = [];
    for (const wi of items) {
      const f = wi.fields || {};
      if (types && !types.includes(String(f['System.WorkItemType'] || '').toLowerCase())) continue;
      const project = f['System.TeamProject'] || defaultProject;
      const row = mapWorkItem(wi, project, cfg.states, await categoriesOf(project), cfg.org, cfg.dueDateField);
      if (row) rows.push({ ...row, synced_at: now });
    }
    await db.upsert('work_item', rows);
    sum.workItems += rows.length;
  }

  for (const project of cfg.projects) {
    let repos;
    try { repos = await azure.listRepos(project); } catch (e) { fail(`repos of ${project}: ${e.message}`); continue; }
    if (cfg.repos) repos = repos.filter((r) => cfg.repos.includes(r.name.toLowerCase()));

    for (const repo of repos) {
      let prs;
      try { prs = await azure.listPullRequests(project, repo, since); } catch (e) { fail(`PRs of ${project}/${repo.name}: ${e.message}`); continue; }
      log(`${project}/${repo.name}: ${prs.length} PRs`);

      const results = await pool(prs, cfg.concurrency, async (raw) => {
        try {
          const [threads, files, wiIds] = await Promise.all([
            azure.getThreads(project, repo.id, raw.pullRequestId),
            azure.countChangedFiles(project, repo.id, raw.pullRequestId),
            azure.getPrWorkItemIds(project, repo.id, raw.pullRequestId),
          ]);
          const comments = mapComments(raw.pullRequestId, threads);
          const { pr, labels } = mapPr(raw, { project, org: cfg.org, filesChanged: files, firstReviewAt: null });
          pr.first_review_at = firstReviewAt(pr.author, [...comments, ...reviewVotes(threads)]);
          return { pr, labels, comments, links: wiIds.map((id) => ({ work_item_id: id, pr_id: pr.pr_id })) };
        } catch (e) {
          fail(`PR ${raw.pullRequestId} (${project}/${repo.name}): ${e.message}`);
          return null;
        }
      });
      const ok = results.filter(Boolean);
      const stamp = (r) => ({ ...r, synced_at: now });
      await db.upsert('pr', ok.map((r) => stamp(r.pr)));
      await db.upsert('pr_label', ok.flatMap((r) => r.labels));
      await db.upsert('pr_comment', ok.flatMap((r) => r.comments));
      ok.forEach((r) => { syncedPrs.push(r.pr.pr_id); prLinks.push(...r.links); });
      sum.prs += ok.length;
      sum.comments += ok.reduce((n, r) => n + r.comments.length, 0);
    }

    try {
      const ids = await azure.queryWorkItemIds(project, since, cfg.ticketTypes);
      const items = await azure.getWorkItems(ids);
      items.forEach((wi) => fetched.add(wi.id));
      await storeWorkItems(items, project);
    } catch (e) { fail(`work items of ${project}: ${e.message}`); }
  }

  await db.replacePrLinks(syncedPrs, prLinks);

  // Tickets the lookback query did not return: linked to a PR, or still in progress in our table.
  const linked = [...new Set(prLinks.map((l) => l.work_item_id))].filter((id) => !fetched.has(id));
  const rest = [...new Set([...linked, ...await db.doingWorkItemIds()])].filter((id) => !fetched.has(id));
  try {
    const items = await azure.getWorkItems(rest);
    await storeWorkItems(items);
    items.forEach((wi) => fetched.add(wi.id));
  } catch (e) { fail(`linked and in-progress tickets: ${e.message}`); }
  sum.unreadableTickets = linked.filter((id) => !fetched.has(id));

  log(`sync done: ${sum.prs} PRs, ${sum.comments} comments, ${sum.workItems} work items, ${sum.errors.length} errors`);
  return sum;
}

module.exports = { runSync, pool };
