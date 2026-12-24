# Waking the VM for the daily check (InstaBox)

The VM pauses when idle, so the service's own 8 AM schedule cannot fire. An external cron (cron-job.org) wakes it and starts the check.

Command to run through the InstaBox exec API (`POST /v1/machines/<id>/exec`), in the background:

```bash
nohup sh -c 'cd /data/pr-report && docker compose up -d && for i in $(seq 1 60); do docker compose exec -T azure-sync python -c "import httpx; httpx.get(\"http://127.0.0.1:8099/health\")" 2>/dev/null && break; sleep 3; done && docker compose exec -T azure-sync python -c "import httpx; print(httpx.post(\"http://127.0.0.1:8099/check?due_only=1\", timeout=1500).text)"' >> /data/pr-report/logs/daily-check.log 2>&1 </dev/null &
```

- Schedule it daily at 08:05 Asia/Dhaka, just after `CHECK_TIME`. A call before that time does nothing.
- Extra calls are harmless: `due_only=1` runs the check only if today's message has not been posted.
- The call waits for the check to finish, which keeps the VM busy until then.
- If the VM is always on, you don't need this.
