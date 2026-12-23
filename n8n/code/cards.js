// n8n Code node: build Teams Adaptive Cards (v1.5), chunked to <= maxBytes, aliases un-masked to real names.
const wrap = (card) => ({ type: 'message', attachments: [{ contentType: 'application/vnd.microsoft.card.adaptive', contentUrl: null, content: card }] });
const size = (o) => Buffer.byteLength(JSON.stringify(o));
const tb = (text, o = {}) => ({ type: 'TextBlock', text: String(text ?? ''), wrap: true, ...o });
const cell = (c, bold) => ({ type: 'TableCell', items: [tb(String(c ?? '—').slice(0, 60), { size: 'Small', weight: bold ? 'Bolder' : 'Default' })] });
const trow = (cells, bold) => ({ type: 'TableRow', cells: cells.map(c => cell(c, bold)) });
const table = (headers, rows) => ({ type: 'Table', columns: headers.map(() => ({ width: 1 })), firstRowAsHeader: true, showGridLines: true, rows: [trow(headers, true), ...rows.map(r => trow(r))] });
const card = (body) => ({ $schema: 'http://adaptivecards.io/schemas/adaptive-card.json', type: 'AdaptiveCard', version: '1.5', body });
const fmtH = (m) => (m == null ? '—' : `${(m / 60).toFixed(1)}h`);

function unmasker(aliasMap) {
  const m = new Map(aliasMap.map(x => [x.alias, x.real_name]));
  const un = (v) => typeof v === 'string' ? v.replace(/\b(?:DEV|REPO)_\d+\b/g, a => m.get(a) ?? a)
    : Array.isArray(v) ? v.map(un) : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).map(([k, x]) => [un(k), un(x)])) : v;
  return un;
}
// split a table into pieces whose single-card size stays under max
function tablePieces(title, headers, rows, max) {
  const pieces = []; let cur = [];
  for (const r of rows) {
    if (cur.length && size(wrap(card([tb(title, { weight: 'Bolder' }), table(headers, [...cur, r])]))) > max) { pieces.push(cur); cur = []; }
    cur.push(r);
  }
  if (cur.length) pieces.push(cur);
  return pieces.map((p, i) => [tb(`${title}${pieces.length > 1 ? ` (${i + 1}/${pieces.length})` : ''}`, { weight: 'Bolder', separator: true }), table(headers, p)]);
}
// pack block groups greedily into cards <= max
function pack(groups, max) {
  const cards = []; let cur = [];
  for (const g of groups) {
    if (cur.length && size(wrap(card([...cur, ...g]))) > max) { cards.push(card(cur)); cur = []; }
    cur.push(...g);
  }
  if (cur.length) cards.push(card(cur));
  return cards;
}

function buildCards({ metrics, totals, gateGaps, rework, flagged, tickets = [], narrative, aliasMap, grafanaUrl, windowLabel, maxBytes = 27000 }) {
  const un = unmasker(aliasMap);
  const [M, T, G, R, F, N, K] = [metrics, totals, gateGaps, rework, flagged, narrative, tickets].map(un);
  const title = tb(`PR Review Report — ${windowLabel}`, { size: 'Large', weight: 'Bolder' });
  if (!M.length && !K.length) {
    const c = [wrap(card([title, tb('No PR or ticket activity in this window.')]))];
    return { leads: c };
  }
  const gaps = new Map(G.map(g => [String(g.pr_key), g.note]));
  const nameOf = (m) => m.dev;
  const devRows = M.map(m => {
    const t = (T[m.dev] || { tiers: {}, weighted_index: null }), x = t.tiers || {};
    return [nameOf(m), m.merged_feature_prs, `${m.open_active_prs} (${m.draft_prs}/${m.stale_open_prs})`, m.abandoned_prs, m.oversized_prs,
      m.same_branch_repeat_prs, m.hotfixes_executed, fmtH(m.median_pickup_mins), `${m.reviews_given_prs} / ${m.review_comments} / ${m.review_load_share_pct}%`,
      `${x.L0 || 0}/${(x.L1 || 0) + (x.L2 || 0)}/${(x.L3 || 0) + (x.L4 || 0)}/${x.UNCLASSIFIED || 0}`, t.low_sample ? 'N/A — low sample' : t.weighted_index];
  });
  const groups = [[title, tb(N.executive_summary || ''), ...(N.caveats || []).map(c => tb(`⚠ ${c}`, { size: 'Small' }))]];
  groups.push(...tablePieces('Developer Metrics', ['Developer', 'Merged', 'Open (Draft/Stale)', 'Aband.', '30+ files', 'Repeat', 'Hotfix', 'Pick-up P50', 'Reviews (PRs/Cmts/Share)', 'Mix L0/L1-2/L3-4/Unc', 'Quality'], devRows, maxBytes));
  if (K.length) groups.push(...tablePieces('Ticket Throughput (Azure Boards; in progress / not started are live at report time)',
    ['Developer', 'Done', 'Bugs', 'Points', 'Avg cycle (days)', 'In progress', 'Not started', 'Done w/o merged PR', 'Open w/ merged PR'],
    K.map(k => [k.dev, k.tickets_done, k.bugs_done, k.points_done, k.avg_cycle_days, k.in_progress, k.not_started, k.done_without_merged_pr, k.open_with_merged_pr]), maxBytes));
  if (F.length) groups.push(...tablePieces('Flagged PRs', ['Type', 'PR', 'Author', 'Detail'], F.map(f => [f.flag, f.pr_key, f.author, f.detail]), maxBytes));
  if (R.length) groups.push(...tablePieces('Post-Merge Rework & Hotfix Proxy (not confirmed rollbacks)', ['PR', 'Signal', 'Branch', 'Root', 'Author', 'Gap (days)', 'Note'],
    R.map(r => [r.pr_key, r.signal_type, r.branch, r.root_pr_key, r.author, r.days_since_prev_merge, gaps.get(String(r.pr_key)) || '']), maxBytes));
  for (const [dev, d] of Object.entries(N.developers || {})) groups.push([tb(dev, { weight: 'Bolder', separator: true }),
    tb(`**Flow:** ${d.work_flow}\n\n**Reviews:** ${d.review_quality}\n\n**Rework:** ${d.rework_context || '—'}\n\n**1:1 question:** ${d.focus_question}`, { size: 'Small' })]);
  if (grafanaUrl) groups.push([{ type: 'ActionSet', actions: [{ type: 'Action.OpenUrl', title: 'Open Grafana', url: grafanaUrl }] }]);
  const leads = pack(groups, maxBytes).map(wrap);
  return { leads };
}
if (typeof module !== 'undefined') module.exports = { buildCards, wrap };
