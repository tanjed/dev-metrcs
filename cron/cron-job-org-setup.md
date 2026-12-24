# Waking the VM for the daily check (InstaBox)

An idle InstaBox VM pauses, so nothing on it runs at `CHECK_TIME`. A request to one of its public URLs wakes it. `azure-sync` looks every minute whether today's check is still due, so it then syncs and posts by itself. The wake-up call needs no API key and no command.

1. Find the public address of Grafana: `instabox port ls <box>`, port 3002. If it is missing: `instabox port publish <box> 3002`.
2. On https://cron-job.org create a cronjob:
   - **URL:** `<public address>/api/health`
   - **Schedule:** custom, crontab expression `5,35 8,10 * * *` (08:05, 08:35, 10:05 and 10:35)
   - **Time zone:** Asia/Dhaka, or the zone in `CHECK_TZ`
   - **Request method:** GET, no headers
   - Turn on the notification for failed runs.
3. Use the test run. It must answer `200`.

Good to know:

- The later calls are for days when the VM is locked or the first try fails. The check is posted once a day, so extra calls do no harm.
- InstaBox Free limits how long the VM may run and then locks it for a while; no call can wake it then. If it is still locked at 10:35, the check runs the next time something wakes the VM that day.
- Only a VM that paused itself wakes up. After `instabox suspend` or `instabox stop`, run `instabox resume` or `instabox start`.
- Don't call more often to keep the VM awake: that uses up the run limit.
- Keep the address out of this repository.
- On a VM that is always on, you don't need this.
