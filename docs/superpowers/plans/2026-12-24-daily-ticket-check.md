# Daily Ticket Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every day at 8 AM Asia/Dhaka, sync Azure DevOps and post one Teams message listing PRs without a ticket and tickets without points or a due date; remove n8n.

**Architecture:** Everything lives in the existing `sync/` Node service. The sync stores more fields and accurate links; a pure function finds the gaps; a card builder formats them; a one-minute tick decides whether today's check is due. The tick covers the schedule, catch-up after a restart or VM sleep, and retries.

**Tech Stack:** Node 22 (CommonJS, `node:test`), `azure-devops-node-api`, `mysql2`, MySQL 8.4, Teams Adaptive Cards 1.5. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-24-effort-platform-step1-daily-check-design.md`

> **Changed during the build (user's decision):** the service was ported from Node to Python (3.13, FastAPI, httpx, PyMySQL, uv, pytest) after Task 5, with the same behavior. File names below refer to the Node version; `sync/app/` holds the Python modules of the same names. PRs older than `CHECK_PR_MAX_AGE_DAYS` (45) are counted, not listed.

## Global Constraints
- Read-only towards Azure DevOps. The PAT keeps Code (Read) and Work Items (Read).
- Defaults: `CHECK_TIME=08:00`, `CHECK_TZ=Asia/Dhaka`, `DUE_DATE_FIELD=Microsoft.VSTS.Scheduling.DueDate`, `TEAMS_CHECK_WEBHOOK_URL` empty (log only).
- Points come from the first field with a value: `StoryPoints`, `Effort`, `Size` (prefix `Microsoft.VSTS.Scheduling.`). Zero counts as having points.
- A ticket that could not be read is "could not check", never "missing".
- Never log webhook URLs or the PAT.
- Keep the `n8n/` folder. Never delete n8n data directories or volumes.
- Work on a feature branch. Run unit tests with `cd sync && npm test`.

## Review Focus
1. Azure or Teams is down at 8 AM: retry every 30 minutes, with at most one failure notice per day (Task 5).
2. A linked ticket is deleted or not visible to the PAT: listed as "could not check" (Tasks 2, 3).
3. A PR row left `OPEN` from a repository no longer synced: not reported (Tasks 2, 3).
4. One PR with several tickets, or one ticket with several PRs: each ticket appears once, with all its PRs (Task 3).
5. Missing author, assignee or URL, or a title containing markdown: the card still renders, with the title shown literally (Task 4).

## File Structure
| File | Responsibility |
|---|---|
| `sync/src/azure.js`, `map.js`, `sync.js`, `db.js`, `schema.sql`, `config.js` (modify) | extra fields, linked tickets, link replacement, new queries and settings |
| `sync/src/gaps.js` (create) | pure: rows in, gaps out |
| `sync/src/card.js` (create) | pure: gaps in, Teams messages out |
| `sync/src/teams.js` (create) | post one message, with retries |
| `sync/src/daily.js` (create) | when to run, and one run from start to finish |
| `sync/src/server.js` (modify) | wiring, `/check`, one-minute tick |

---

### Task 1: Due date and points fields

**Files:** Modify `sync/src/map.js`, `azure.js`, `db.js`, `schema.sql`, `config.js`. Test: `sync/test/map.test.js`, `sync/test/db.test.js`.

**Interfaces (produces):**
- `mapWorkItem(wi, project, cfg, categories, org, dueDateField = 'Microsoft.VSTS.Scheduling.DueDate')`; the row gains `due_date: Date|null`.
- `loadConfig(env).dueDateField: string`
- `createAzure({ org, pat, dueDateField })`
- `existingFields(wanted: string[], available: string[]): string[]`, exported from `azure.js`; case-insensitive.

- [ ] **Step 1: Write failing tests**
```js
test('mapWorkItem: due date and first available points field; zero is a value', () => {
  const S = 'Microsoft.VSTS.Scheduling.';
  const wi = (f) => ({ id: 1, fields: { 'System.State': 'Active', 'System.WorkItemType': 'Task', 'System.ChangedDate': '2026-12-02T00:00:00Z', ...f } });
  const m = (f, field) => mapWorkItem(wi(f), 'P', cfg, undefined, 'o', field);
  assert.equal(m({ [S + 'DueDate']: '2026-12-30T00:00:00Z' }).due_date.toISOString(), '2026-12-30T00:00:00.000Z');
  assert.equal(m({}).due_date, null);
  assert.equal(m({ [S + 'TargetDate']: '2026-12-31T00:00:00Z' }, S + 'TargetDate').due_date.toISOString(), '2026-12-31T00:00:00.000Z');
  assert.equal(m({ [S + 'Effort']: 8 }).points, 8);
  assert.equal(m({ [S + 'Size']: 2 }).points, 2);
  assert.equal(m({ [S + 'StoryPoints']: 0, [S + 'Effort']: 8 }).points, 0);
  assert.equal(m({}).points, null);
});
```
In `db.test.js`: change the expected migration list to `['pr.url', 'work_item.due_date', 'work_item.url']`; assert `TABLES.work_item.cols.includes('due_date')`; assert the `dueDateField` default and override; assert `existingFields(['A.b', 'C.d'], ['a.B'])` equals `['A.b']`.
- [ ] **Step 2: Run `npm test`.** Expected: the new assertions fail.
- [ ] **Step 3: Implement.** The column is `due_date DATETIME(3) NULL`, in `schema.sql`, `TABLES` and `MIGRATIONS`. Add `System.TeamProject`, `Effort`, `Size` and the due date field to the requested fields. On the first `getWorkItems` call, load the organization's field list from the work item tracking API, filter with `existingFields`, and cache the result.
- [ ] **Step 4: Run `npm test`.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: sync ticket due dates and Effort/Size points`

### Task 2: Accurate PR-ticket links

**Files:** Modify `sync/src/sync.js`, `azure.js`, `db.js`, `sync/scripts/integration.js`. Test: `sync/test/sync.test.js`.

**Interfaces (produces):**
- `db.replacePrLinks(prIds: number[], links: {work_item_id, pr_id}[])`: one transaction that deletes the links of `prIds`, then inserts. Does nothing for empty `prIds`.
- `db.doingWorkItemIds(): Promise<number[]>`
- `azure.getWorkItems(ids)` uses the API's "omit" error policy, so an unreadable id is absent instead of failing its batch.
- The `runSync` result gains `runAt: Date` (equal to `now`) and `unreadableTickets: number[]`.

**Behavior:** after the project loops, fetch `(linked ids + doingWorkItemIds()) - ids already fetched`. Refetching in-progress tickets keeps long-untouched ones current. Store only types in `cfg.ticketTypes` (all types if unset), so Epics never enter the dashboards. Use the item's own `System.TeamProject` for its project and state categories, cached per project. Linked ids still absent go to `unreadableTickets`; if the fetch throws, all requested linked ids do, and the error is recorded. Every refreshed row gets `synced_at = now`; readers treat any other row as not refreshed.

- [ ] **Step 1: Write failing tests.** Extend the fake db with `replacePrLinks` (push links to `tables.work_item_pr`, record `prIds`) and `doingWorkItemIds` (returns `[]`). Tests, each asserting exactly what its name says:
  - `linked ticket outside the lookback query is fetched and stored`: PR 1 links to 99, absent from the WIQL result; a row with id 99 is stored, `synced_at` equals `now`.
  - `linked Epic is not stored and not unreadable`
  - `linked ticket Azure omits is unreadable`: `unreadableTickets` equals `[99]` and `ok` is `true`.
  - `failed linked fetch marks tickets unreadable`: `unreadableTickets` equals `[99]` and `ok` is `false`.
  - `links are replaced only for PRs that synced`: with PR 2 failing, the recorded `prIds` equal `[1]`.
  - `linked ticket from another project keeps its own project`
  - `in-progress ticket outside the lookback is refreshed`
- [ ] **Step 2: Run `npm test`.** Expected: the new tests fail.
- [ ] **Step 3: Implement** the behavior above.
- [ ] **Step 4: Extend `integration.js`** with a third round in which `getPrWorkItemIds` returns `[]`; assert the PR has 0 links. Add a `due_date` round-trip assertion.
- [ ] **Step 5: Run** `npm test`, then from the repository root `docker compose build azure-sync && docker compose run --rm --no-deps -v "$PWD/sync/scripts:/app/scripts:ro" azure-sync node scripts/integration.js`. Expected: all pass, then `integration OK`. MySQL must be running.
- [ ] **Step 6: Commit** `fix: keep PR-ticket links accurate and fetch old linked tickets`

### Task 3: Find the gaps

**Files:** Create `sync/src/gaps.js`, `sync/test/gaps.test.js`. Modify `sync/src/db.js`.

**Interfaces:**
- Consumes: `runAt` and `unreadableTickets` from Task 2.
- Produces: `db.loadCheckData(runAt): Promise<{ prs, links, tickets }>`: `OPEN` PRs with `synced_at = runAt`, the links of those PRs, and all tickets with `synced_at = runAt`. Rows use database column names.
- Produces: `findGaps({ prs, links, tickets, unreadable }): Gaps`
```js
// Gaps = {
//   prsWithoutTicket: [pr],                                 // oldest first
//   ticketsMissing: [{ ticket, missing: ['points','due date'], prs: [pr] }], // by ticket id
//   unchecked: [{ ticketId, prs: [pr] }] }
```

**Rules:** ignore PRs by bot authors (pattern from `config/review_rubric.yaml`, `bot_author_regex`). A linked id with no ticket row that is not in `unreadable` is not a ticket. A PR with an unreadable link is never in `prsWithoutTicket`. Check a ticket when an open PR links to it (any state) or its `state_category` is `DOING`.

- [ ] **Step 1: Write failing tests**, one per rule, plus:
```js
test('each ticket appears once with all its PRs; complete tickets are left out', () => {
  const g = findGaps({ prs: [pr(1), pr(2)], links: [link(10, 1), link(10, 2), link(11, 1)], unreadable: [],
    tickets: [ticket(10, { points: null, due_date: null }), ticket(11, { points: 0, due_date: new Date() })] });
  assert.deepEqual(g.prsWithoutTicket, []);
  assert.equal(g.ticketsMissing.length, 1);
  assert.deepEqual(g.ticketsMissing[0].missing, ['points', 'due date']);
  assert.deepEqual(g.ticketsMissing[0].prs.map((p) => p.pr_id), [1, 2]);
});
```
  Also: only points missing; only due date missing; draft PR included; `TODO` ticket without a PR ignored; `DOING` ticket without a PR checked; `DONE` ticket linked to an open PR checked.
- [ ] **Step 2: Run `npm test`.** Expected: fails, module not found.
- [ ] **Step 3: Implement** `findGaps` and `loadCheckData`.
- [ ] **Step 4: Extend `integration.js`:** `loadCheckData(iso(10))` returns the open draft PR and both tickets; insert an `OPEN` PR with an older `synced_at` and assert it is not returned. Run both commands from Task 2, Step 5. Expected: pass.
- [ ] **Step 5: Commit** `feat: find PRs without tickets and tickets without points or due date`

### Task 4: Teams message

**Files:** Create `sync/src/card.js`, `sync/src/teams.js`, `sync/test/card.test.js`, `sync/test/teams.test.js`.

**Interfaces (produces):**
- `buildMessages({ gaps, failedItems = 0, now, tz, maxBytes = 27000 }): object[]`
- `buildFailureMessage({ now, tz, reason }): object`
- `postMessage(url, message, { fetch = globalThis.fetch, sleep } = {}): Promise<void>`: 3 tries, any 2xx is success, then throws an error containing the HTTP status but not the URL.

**Exact copy:**
- Title: `Daily ticket check: Thu 24 Dec`
- Summary: `5 PRs, 3 tickets need attention` (singular: `1 PR, 1 ticket need attention`)
- Sections, omitted when empty: `PRs without a ticket`, `Tickets missing details`, `Could not check these tickets`
- PR row: `#4312  Fix invoice rounding  Rahim  open 3 days` (`opened today`, `open 1 day`; drafts prefix the title with `Draft: `)
- Ticket row: `#881  Invoice totals  Rahim  no points, no due date  (PR #4298)`
- All clear, only when there are no gaps, no unchecked tickets and no failed items: `All open PRs have tickets, and all tickets have points and due dates.`
- Partial sync: `Warning: 2 items could not be refreshed, so this list may be incomplete.`
- Failure: `Today's ticket check could not run. It will retry every 30 minutes.` plus `reason`, cut to 200 characters
- Fallbacks: `unknown author`, `unassigned`

**Format:** use the same message envelope as `wrap` in `n8n/code/cards.js`. Azure text goes in `RichTextBlock` / `TextRun`, which does not interpret markdown; numbers link through `selectAction` `Action.OpenUrl`, omitted when the URL is null. Cut titles to 80 characters. Split between rows, repeating the title with `(1/2)`.

- [ ] **Step 1: Write failing tests** for every line of copy above, and:
  - 400 gaps give several messages, each at most 27000 bytes as JSON, with every PR number present exactly once.
  - Title `**x** [a](http://b)` appears unchanged in a `TextRun` and in no `TextBlock`.
  - `2026-12-23T20:00:00Z` in `Asia/Dhaka` is titled `Thu 24 Dec`.
  - `failedItems: 1` with no gaps shows the warning, not the all-clear line.
  - `postMessage` succeeds on the third try after 500, 500, 202; after three failures the error lacks the URL.
- [ ] **Step 2: Run `npm test`.** Expected: fails, modules not found.
- [ ] **Step 3: Implement** both modules.
- [ ] **Step 4: Run `npm test`.** Expected: all pass.
- [ ] **Step 5: Commit** `feat: build and post the daily check message`

### Task 5: Daily run and wiring

**Files:** Create `sync/src/daily.js`, `sync/test/daily.test.js`. Modify `sync/src/server.js`, `config.js`, `db.js`, `schema.sql`, `docker-compose.yml`, `.env.example`.

**Interfaces:**
- Consumes: `findGaps`, `loadCheckData`, `buildMessages`, `buildFailureMessage`, `postMessage`, and the `runSync` result.
- Produces:
  - Table `job_run (job VARCHAR(64) PRIMARY KEY, last_day DATE NOT NULL)`; `db.getJobDay(job): Promise<'YYYY-MM-DD'|null>`, `db.setJobDay(job, day)`. Read the date as a string to avoid timezone shifts.
  - `loadCheckConfig(env): { time: 'HH:MM', tz, webhookUrl }`; throws a clear message for an invalid time or timezone.
  - `isDue({ now, time, tz, lastDay, lastAttemptAt }): boolean`: local time is at or after `time`, `lastDay` is not the local day, and the last attempt was at least 30 minutes ago.
  - `createDaily({ sync, db, post, cfg, now, log }): { tick(), run({ dryRun }) }`

**Behavior of `run`:** sync, load, find gaps, build, post, then `setJobDay('daily-check', day)`. The sync counts as failed when it throws, or when it has errors and stored no PRs and no tickets. Then post the failure message at most once per day (job `daily-check-failure`) and leave `daily-check` unmarked, so it retries. With no webhook URL, log the messages and treat the day as done in memory only. `dryRun` returns the messages and neither posts nor marks. Overlapping runs share one promise.

This check is now what refreshes the dashboards each day, so the sync must run even with no webhook URL.

- [ ] **Step 1: Write failing tests** with fakes and a controllable clock:
  - `isDue`: false at 07:59 Dhaka; true at 08:00; true at 15:00 after a late start; false once posted; false 29 minutes after an attempt; true at 30.
  - Success marks the day, and a second `tick` does nothing.
  - Failed sync: one failure notice across three retries; recovery then posts the real list and marks the day.
  - Failed post: the day stays unmarked.
  - Dry run neither posts nor marks.
  - No webhook URL: one sync, nothing posted, no repeat that day.
  - `tick` never rejects, even when the database is unreachable.
  - `loadCheckConfig` defaults; `25:00` and `Mars/Base` throw.
- [ ] **Step 2: Run `npm test`.** Expected: fails, module not found.
- [ ] **Step 3: Implement** `daily.js`, config and database functions. `tick` calls `db.init()` until it has succeeded once, so `job_run` exists before it is read.
- [ ] **Step 4: Wire `server.js`:** call `tick` at start and every 60 seconds. Pass the existing shared `running` sync promise as `sync`. Routes: `POST /check?dry_run=1` returns the messages; `POST /check?due_only=1` runs only if today is not done; plain `POST /check` always runs. Parse the path separately from the query, and keep `/sync` and `/health` unchanged.
- [ ] **Step 5: Add the four settings** from Global Constraints to the `azure-sync` environment in `docker-compose.yml` and to `.env.example`. Note there that the webhook value needs single quotes.
- [ ] **Step 6: Verify.** Run `npm test`. Then run `docker compose up -d --build azure-sync` with `TEAMS_CHECK_WEBHOOK_URL` empty, and `docker compose exec azure-sync node -e "fetch('http://localhost:8099/check?dry_run=1',{method:'POST'}).then(r=>r.text()).then(console.log)"`. Expected: tests pass and the message JSON is printed.
- [ ] **Step 7: Commit** `feat: run the ticket check daily at 8 AM`

### Task 6: Remove n8n and update the docs

**Files:** Modify `docker-compose.yml`, `docker/docker-compose.linux.yml`, `docker/docker-compose.mac.yml`, `.env.example`, `scripts/setup_instabox.sh`, `cron/cloudflare-worker.js`, `cron/wrangler.toml`, `cron/cron-job-org-setup.md`, `README.md`, `AGENT.md`, `n8n/README.md`, `sync/package.json` (description).

- [ ] **Step 1: Remove** the `n8n` service and `n8n-data` volume entry from the compose files, and the n8n, LLM key and old Teams entries from `.env.example`. Remove the `n8n-data` directory, encryption key and workflow steps from `setup_instabox.sh`.
- [ ] **Step 2: Change the wake-up command** in both cron files to start the stack, wait for `/health`, then call `POST /check?due_only=1`, using `docker compose exec -T azure-sync node -e ...` because the port is not published. Log to `logs/daily-check.log`. Schedule `5 2 * * *` UTC (08:05 Dhaka), so the check is already due.
- [ ] **Step 3: Update the docs.** `README.md` and `AGENT.md` describe sync, daily check and Grafana, the new settings, the dry-run command, and the upgrade command `docker compose up -d --build --remove-orphans`. State that n8n's data stays on disk. `n8n/README.md` starts with: "n8n is no longer run. These files are kept because the review grading prompt will be reused."
- [ ] **Step 4: Verify.** `docker compose config -q` exits 0 with each platform's `COMPOSE_FILE`; `bash -n scripts/setup_instabox.sh` and `node --check cron/cloudflare-worker.js` pass; `grep -rn "5678\|N8N_" --exclude-dir=.git --exclude-dir=node_modules --exclude-dir=data --exclude-dir=docs --exclude-dir=n8n --exclude=.env .` prints nothing; the Grafana dashboard still loads.
- [ ] **Step 5: Commit** `chore: remove n8n; the daily check runs in azure-sync`

### Task 7: Check against real data (with the user)
- [ ] **Step 1:** Run the dry run against real Azure DevOps. The user compares at least three PRs and three tickets with Azure. If most tickets lack a due date, check whether the team uses another field, and set `DUE_DATE_FIELD`.
- [ ] **Step 2:** The user sets `TEAMS_CHECK_WEBHOOK_URL`, a test channel first. Run `POST /check` and confirm that the card renders and its links open.
- [ ] **Step 3:** Switch to the real channel only after the user agrees.
