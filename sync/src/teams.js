// Post one message to a Teams Workflows webhook. The URL is a secret: never put it in an error or a log line.
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function postMessage(url, message, { fetch = globalThis.fetch, sleep = wait } = {}) {
  let problem;
  for (let i = 1; i <= 3; i++) {
    try {
      const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(message), signal: AbortSignal.timeout(30000) });
      if (res.ok) return;
      problem = `HTTP ${res.status}`;
    } catch (e) { problem = `network error ${(e.cause && e.cause.code) || e.code || e.name}`; } // e.message may contain the URL
    if (i < 3) await sleep(1000 * 2 ** i);
  }
  throw new Error(`Teams did not accept the message after 3 tries (${problem})`);
}

module.exports = { postMessage };
