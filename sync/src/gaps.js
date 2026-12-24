// Pure: which open PRs have no ticket, and which tickets have no points or due date. No I/O here.

const BOT = /(bot|pipeline|azure-pipelines|dependabot|renovate|microsoft\.visualstudio|project collection build service)/i; // = bot_author_regex in config/review_rubric.yaml

function findGaps({ prs, links, tickets, unreadable }) {
  const people = prs.filter((p) => !BOT.test(p.author || '')).sort((a, b) => a.created_at - b.created_at);
  const prById = new Map(people.map((p) => [p.pr_id, p]));
  const ticketById = new Map(tickets.map((t) => [t.id, t]));
  const unread = new Set(unreadable);

  const prsOf = new Map(); // ticket id -> its open PRs
  const covered = new Set(); // PRs with a real ticket, or one we could not read
  for (const l of links) {
    const pr = prById.get(l.pr_id);
    if (!pr) continue;
    prsOf.set(l.work_item_id, [...(prsOf.get(l.work_item_id) || []), pr]);
    if (ticketById.has(l.work_item_id) || unread.has(l.work_item_id)) covered.add(l.pr_id);
  }

  const ticketsMissing = [];
  for (const ticket of [...tickets].sort((a, b) => a.id - b.id)) {
    const linked = prsOf.get(ticket.id) || [];
    if (!linked.length && ticket.state_category !== 'DOING') continue;
    const missing = [ticket.points == null && 'points', ticket.due_date == null && 'due date'].filter(Boolean);
    if (missing.length) ticketsMissing.push({ ticket, missing, prs: linked });
  }

  return {
    prsWithoutTicket: people.filter((p) => !covered.has(p.pr_id)),
    ticketsMissing,
    unchecked: [...unread].filter((id) => prsOf.has(id)).map((id) => ({ ticketId: id, prs: prsOf.get(id) })),
  };
}

module.exports = { findGaps };
