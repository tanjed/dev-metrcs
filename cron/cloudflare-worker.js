// Free Cloudflare Worker Cron Trigger to wake your InstaBox Free VM once daily.
// Set secrets via Wrangler (NEVER hardcode them):
//   npx wrangler secret put INSTABOX_API_KEY
//   npx wrangler secret put INSTABOX_MACHINE_ID

export default {
  async scheduled(_controller, env, _ctx) {
    const url = `https://api.instabox.sh/v1/machines/${env.INSTABOX_MACHINE_ID}/exec`;
    const body = {
      cmd: "nohup sh -c 'cd /data/pr-report && docker compose up -d && for i in $(seq 1 60); do curl -fsS http://127.0.0.1:5678/healthz >/dev/null && break; sleep 3; done && curl -fsS -X POST http://127.0.0.1:5678/webhook/pr-report' >> /data/pr-report/logs/n8n-cron.log 2>&1 </dev/null & echo $!",
    };

    const resp = await fetch(url, {
      method: "POST",
      headers: {
        "X-API-Key": env.INSTABOX_API_KEY,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
    });

    if (!resp.ok) {
      const text = await resp.text();
      console.error(`InstaBox trigger failed (${resp.status}): ${text}`);
      throw new Error(`InstaBox trigger returned ${resp.status}`);
    }
    console.log("Daily PR report trigger dispatched:", await resp.text());
  },
};
