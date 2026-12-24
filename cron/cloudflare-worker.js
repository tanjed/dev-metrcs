// Free Cloudflare Worker Cron Trigger to wake your InstaBox Free VM once daily.
// Set secrets via Wrangler (NEVER hardcode them):
//   npx wrangler secret put INSTABOX_API_KEY
//   npx wrangler secret put INSTABOX_MACHINE_ID

export default {
  async scheduled(_controller, env, _ctx) {
    const url = `https://api.instabox.sh/v1/machines/${env.INSTABOX_MACHINE_ID}/exec`;
    const body = {
      cmd: String.raw`nohup sh -c 'cd /data/pr-report && docker compose up -d && for i in $(seq 1 60); do docker compose exec -T azure-sync python -c "import httpx; httpx.get(\"http://127.0.0.1:8099/health\")" 2>/dev/null && break; sleep 3; done && docker compose exec -T azure-sync python -c "import httpx; print(httpx.post(\"http://127.0.0.1:8099/check?due_only=1\", timeout=1500).text)"' >> /data/pr-report/logs/daily-check.log 2>&1 </dev/null & echo $!`,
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
    console.log("Daily check trigger dispatched:", await resp.text());
  },
};
