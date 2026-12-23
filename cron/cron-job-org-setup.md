# Waking the VM for the n8n report (InstaBox)

The VM pauses when idle, so n8n's own schedule can't fire. An external cron (cron-job.org) wakes it and starts the report via the n8n webhook.

Command to run through the InstaBox exec API (`POST /v1/machines/<id>/exec`), in the background:

```bash
nohup sh -c 'cd /data/pr-report && docker compose up -d && for i in $(seq 1 60); do curl -fsS http://127.0.0.1:5678/healthz >/dev/null && break; sleep 3; done && curl -fsS -X POST "http://127.0.0.1:5678/webhook/pr-report"' >> /data/pr-report/logs/n8n-cron.log 2>&1 &
```

- Schedule it daily (e.g. 06:00 Asia/Dhaka). The workflow itself gates on `REPORT_EVERY_N_DAYS` (15), so extra calls are harmless.
- Optional query params: `?dry_run=1` (post to the test webhook only), `?force=1` (ignore the 15-day gate), `?skip_sync=1` (skip the Azure DevOps sync).
- The workflow must be **active** in n8n for `/webhook/pr-report` to exist. n8n stays bound to 127.0.0.1; the curl runs on the VM itself.
- If the VM is always on, you don't need this: the workflow's own "Daily 06:00" trigger runs it.
