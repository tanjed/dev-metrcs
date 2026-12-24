// Pure: turn gaps into Teams Adaptive Card messages. No I/O here.
// Text from Azure goes into TextRuns, which Teams shows literally; TextBlocks would interpret markdown.

const DAY = 86400000;
const TITLE_MAX = 80;
const envelope = (body) => ({ type: 'message', attachments: [{ contentType: 'application/vnd.microsoft.card.adaptive', contentUrl: null,
  content: { $schema: 'http://adaptivecards.io/schemas/adaptive-card.json', type: 'AdaptiveCard', version: '1.5', msteams: { width: 'Full' }, body } }] });
const size = (o) => Buffer.byteLength(JSON.stringify(o));
const block = (text, o = {}) => ({ type: 'TextBlock', text, wrap: true, ...o });
const run = (text, o = {}) => ({ type: 'TextRun', text, ...o });
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

function heading(now, tz) {
  const part = Object.fromEntries(new Intl.DateTimeFormat('en-GB', { timeZone: tz, weekday: 'short', day: 'numeric', month: 'short' }).formatToParts(now).map((p) => [p.type, p.value]));
  return `Daily ticket check: ${part.weekday} ${part.day} ${part.month}`;
}
const titleBlock = (text) => block(text, { size: 'Large', weight: 'Bolder' });

function shortTitle(title) {
  const chars = [...String(title || '(no title)').replace(/\s+/g, ' ').trim()];
  return chars.length > TITLE_MAX ? chars.slice(0, TITLE_MAX - 1).join('') + '…' : chars.join('');
}
const number = (id, url) => run(`#${id}`, { weight: 'Bolder', ...(url ? { color: 'Accent', selectAction: { type: 'Action.OpenUrl', url } } : {}) });
const row = (id, url, ...rest) => ({ type: 'RichTextBlock', inlines: [number(id, url), ...rest.filter(Boolean).map((t) => run('  ' + t))] });
const prList = (prs) => (prs.length ? `(PR ${prs.map((p) => '#' + p.pr_id).join(', ')})` : '');

function age(createdAt, now) {
  const days = Math.floor((now - createdAt) / DAY);
  return days < 1 ? 'opened today' : `open ${plural(days, 'day')}`;
}

function buildMessages({ gaps, failedItems = 0, now, tz, maxBytes = 27000 }) {
  const { prsWithoutTicket: prs, ticketsMissing: tickets, unchecked } = gaps;
  const title = heading(now, tz);
  const intro = [];
  if (prs.length || tickets.length) intro.push(block(`${plural(prs.length, 'PR')}, ${plural(tickets.length, 'ticket')} need attention`));
  if (failedItems) intro.push(block(`Warning: ${plural(failedItems, 'item')} could not be refreshed, so this list may be incomplete.`, { color: 'Warning' }));
  if (!intro.length && !unchecked.length) intro.push(block('All open PRs have tickets, and all tickets have points and due dates.'));

  const sections = [
    ['PRs without a ticket', prs.map((p) => row(p.pr_id, p.url, (p.is_draft ? 'Draft: ' : '') + shortTitle(p.title), p.author || 'unknown author', age(p.created_at, now)))],
    ['Tickets missing details', tickets.map(({ ticket: t, missing, prs: linked }) => row(t.id, t.url, shortTitle(t.title), t.assignee || 'unassigned', missing.map((m) => 'no ' + m).join(', '), prList(linked)))],
    ['Could not check these tickets', unchecked.map((u) => row(u.ticketId, null, prList(u.prs)))],
  ];

  const limit = maxBytes - 20; // room for the " (1/2)" added to the title below
  const pages = [];
  let page = [titleBlock(title), ...intro];
  for (const [name, rows] of sections) {
    let open = false; // is this section's heading on the current page?
    for (const r of rows) {
      const add = open ? [r] : [block(name, { weight: 'Bolder', separator: true }), r];
      if (size(envelope([...page, ...add])) > limit) {
        pages.push(page);
        page = [titleBlock(title), block(name, { weight: 'Bolder', separator: true }), r];
      } else page.push(...add);
      open = true;
    }
  }
  pages.push(page);
  if (pages.length > 1) pages.forEach((p, i) => { p[0] = titleBlock(`${title} (${i + 1}/${pages.length})`); });
  return pages.map(envelope);
}

function buildFailureMessage({ now, tz, reason }) {
  return envelope([titleBlock(heading(now, tz)), block("Today's ticket check could not run. It will retry every 30 minutes.", { color: 'Attention' }),
    { type: 'RichTextBlock', inlines: [run(String(reason).slice(0, 200))] }]);
}

module.exports = { buildMessages, buildFailureMessage };
