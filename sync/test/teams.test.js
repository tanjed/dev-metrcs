const test = require('node:test');
const assert = require('node:assert');
const { postMessage } = require('../src/teams');

const URL_ = 'https://hook.example/secret-sig';
function server(...statuses) {
  const calls = [];
  const fetch = async (url, init) => { calls.push({ url, init }); const s = statuses[calls.length - 1]; if (s instanceof Error) throw s; return { ok: s >= 200 && s < 300, status: s }; };
  return { fetch, calls, sleep: async () => {} };
}
test('retries until Teams accepts the message', async () => {
  const s = server(500, new Error('ECONNRESET'), 202);
  await postMessage(URL_, { a: 1 }, s);
  assert.equal(s.calls.length, 3);
  assert.equal(s.calls[0].url, URL_);
  assert.equal(s.calls[0].init.method, 'POST');
  assert.equal(s.calls[0].init.headers['Content-Type'], 'application/json');
  assert.equal(s.calls[0].init.body, '{"a":1}');
});
test('gives up after three tries without leaking the webhook URL', async () => {
  await assert.rejects(postMessage(URL_, {}, server(500, 500, 503)), (e) => /503/.test(e.message) && !e.message.includes('secret'));
  const net = () => new Error('connect failed ' + URL_);
  await assert.rejects(postMessage(URL_, {}, server(net(), net(), net())), (e) => !String(e.stack).includes('secret') && !e.cause);
});
