const { findGaps } = require('./gaps');
const { buildMessages, buildFailureMessage } = require('./card');

const JOB = 'daily-check';
const FAILURE = 'daily-check-failure';
const RETRY_MS = 30 * 60000;

function localParts(now, tz) {
  const p = Object.fromEntries(new Intl.DateTimeFormat('en-GB', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
    .formatToParts(now).map((x) => [x.type, x.value]));
  return { day: `${p.year}-${p.month}-${p.day}`, time: `${p.hour}:${p.minute}` };
}

// Asked every minute, so it also covers a late start, a VM that slept past the time, and retries.
function isDue({ now, time, tz, lastDay, lastAttemptAt }) {
  const local = localParts(now, tz);
  return local.time >= time && lastDay !== local.day && (!lastAttemptAt || now - lastAttemptAt >= RETRY_MS);
}

function createDaily({ sync, db, post, cfg, now = () => new Date(), log = console.log }) {
  const { time, tz, webhookUrl } = cfg;
  let ready = false;         // tables exist
  let doneDay = null;        // also covers "no webhook URL", which is not recorded in the database
  let failureNoticeDay = null;
  let lastAttemptAt = null;
  const active = { dry: null, real: null };

  async function send(messages) {
    if (!webhookUrl) { log('TEAMS_CHECK_WEBHOOK_URL is not set; message not posted: ' + JSON.stringify(messages)); return; }
    for (const m of messages) await post(webhookUrl, m);
  }

  async function check(at) {
    const s = await sync();
    if (s.errors.length && !s.prs && !s.workItems) throw new Error('sync failed: ' + s.errors[0]);
    const gaps = findGaps({ ...await db.loadCheckData(s.runAt), unreadable: s.unreadableTickets });
    return buildMessages({ gaps, failedItems: s.errors.length, now: at, tz });
  }

  async function reportFailure(at, day, error) {
    try {
      if (failureNoticeDay === day || await db.getJobDay(FAILURE).catch(() => null) === day) return;
      await send([buildFailureMessage({ now: at, tz, reason: error.message })]);
      failureNoticeDay = day;
      await db.setJobDay(FAILURE, day);
    } catch (e) { log('ERROR failure notice: ' + e.message); }
  }

  async function doRun(dryRun) {
    const at = now();
    const { day } = localParts(at, tz);
    if (!dryRun) lastAttemptAt = at;
    let messages;
    try { messages = await check(at); } catch (e) {
      log('ERROR daily check: ' + e.message);
      if (!dryRun) await reportFailure(at, day, e);
      return { ok: false, error: e.message };
    }
    if (dryRun) return { ok: true, messages };
    try {
      await send(messages);
      doneDay = day;
      if (webhookUrl) await db.setJobDay(JOB, day);
    } catch (e) {
      log('ERROR daily check: ' + e.message);
      return { ok: false, error: e.message };
    }
    log(`daily check done for ${day}`);
    return { ok: true, posted: Boolean(webhookUrl) };
  }

  function run({ dryRun = false } = {}) {
    const slot = dryRun ? 'dry' : 'real';
    active[slot] = active[slot] || doRun(dryRun).finally(() => { active[slot] = null; });
    return active[slot];
  }

  // Runs the check if today's is due. Never rejects.
  async function tick() {
    try {
      if (active.real) return await active.real;
      const due = (lastDay) => isDue({ now: now(), time, tz, lastDay, lastAttemptAt });
      if (!due(doneDay)) return { ok: true, skipped: true };
      if (!ready) { await db.init(); ready = true; }
      if (!due(await db.getJobDay(JOB))) return { ok: true, skipped: true };
      return await run();
    } catch (e) {
      log('ERROR daily check: ' + e.message);
      return { ok: false, error: e.message };
    }
  }

  return { run, tick };
}

module.exports = { createDaily, isDue };
