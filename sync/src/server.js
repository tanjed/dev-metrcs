const http = require('http');
const { loadConfig, loadCheckConfig } = require('./config');
const { createAzure } = require('./azure');
const { createDb } = require('./db');
const { runSync } = require('./sync');
const { createDaily } = require('./daily');
const { postMessage } = require('./teams');

const db = createDb(process.env);
let running = null; // one sync at a time; a second request waits for the first and gets its result

async function doSync() {
  const cfg = loadConfig(process.env); // throws a clear message if AZURE_DEVOPS_* is not set yet
  const azure = await createAzure(cfg);
  return runSync({ azure, db, cfg });
}

const sync = () => { running = running || doSync().finally(() => { running = null; }); return running; };
const daily = createDaily({ sync, db, post: postMessage, cfg: loadCheckConfig(process.env) });

http.createServer(async (req, res) => {
  const send = (code, body) => { res.writeHead(code, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(body)); };
  const { pathname, searchParams } = new URL(req.url, 'http://localhost');
  const flag = (name) => searchParams.get(name) === '1';
  if (req.method === 'GET' && pathname === '/health') return send(200, { ok: true });
  if (req.method === 'POST' && pathname === '/sync') {
    try {
      return send(200, await sync());
    } catch (e) {
      console.error('sync crashed:', e);
      return send(500, { ok: false, errors: [String(e.message || e)] });
    }
  }
  // ?dry_run=1 returns the messages without posting; ?due_only=1 runs only if today's check is still due
  if (req.method === 'POST' && pathname === '/check') {
    const result = await (flag('due_only') ? daily.tick() : daily.run({ dryRun: flag('dry_run') }));
    return send(result.ok ? 200 : 500, result);
  }
  send(404, { error: 'not found' });
}).listen(Number(process.env.PORT || 8099), () => {
  console.log('azure-sync listening');
  daily.tick();
  setInterval(daily.tick, 60000);
});
