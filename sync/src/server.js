const http = require('http');
const { loadConfig } = require('./config');
const { createAzure } = require('./azure');
const { createDb } = require('./db');
const { runSync } = require('./sync');

const db = createDb(process.env);
let running = null; // one sync at a time; a second request waits for the first and gets its result

async function doSync() {
  const cfg = loadConfig(process.env); // throws a clear message if AZURE_DEVOPS_* is not set yet
  const azure = await createAzure(cfg);
  return runSync({ azure, db, cfg });
}

http.createServer(async (req, res) => {
  const send = (code, body) => { res.writeHead(code, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(body)); };
  if (req.method === 'GET' && req.url === '/health') return send(200, { ok: true });
  if (req.method === 'POST' && req.url === '/sync') {
    try {
      running = running || doSync().finally(() => { running = null; });
      return send(200, await running);
    } catch (e) {
      console.error('sync crashed:', e);
      return send(500, { ok: false, errors: [String(e.message || e)] });
    }
  }
  send(404, { error: 'not found' });
}).listen(Number(process.env.PORT || 8099), () => console.log('azure-sync listening'));
