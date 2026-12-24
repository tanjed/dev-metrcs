# Effort platform, step 1: fuller daily sync and the 8 AM check

Date: 2026-12-24. Status: approved with the user's two answers (see the end). Items marked **(call)** are the author's choices, not the user's.

## Intent
Build a platform that shows the true effort of each developer, not who has the most tickets, PRs or reviews.
Delivery effort comes from ticket points. Review effort comes from AI grading of human review comments.
That only works if every PR has a ticket and every ticket has points and a due date, so step 1 finds the gaps every
morning and reports them in Teams.

## The whole platform
| Step | What | Trigger |
|---|---|---|
| 1 | Fuller sync + check for missing ticket, points, due date; n8n removed (this document) | daily, 8 AM |
| 2 | PR ready for review: Teams message that mentions the freest developers | Azure webhook |
| 3 | Ticket comments to Teams, filtered by type, project, task or tag | Azure webhook |
| 4 | Review queue + AI reviewer that posts inline PR comments | same webhook as step 2 |
| 5 | Effort view in Grafana, with AI grading of human review comments in the Python AI worker | daily sync |

Each step gets its own design. Decisions already made for later steps:
- **Freest** = no ticket in hand first, then fewest points in hand, never the PR author. The tickets are looked up when
  the webhook arrives, so the answer is current. "In hand" means assigned and in progress **(call)**.
- **AI review** runs once per PR, when it becomes ready for review, and posts straight to the PR as inline comments.
  The user writes the criteria in `skills/pr-reviewer/SKILL.md`. AI comments never count as human review effort **(call)**.
- **Language:** Python everywhere, with Pydantic AI for AI work (the user's choice). The service calls Azure's REST API
  directly, because the Python SDK cannot filter pull requests by date. Step 1 contains no AI.
- **Points** go to the ticket's assignee, once, when the ticket is done **(call)**. Review effort is shown beside points,
  not converted into them **(call)**.
- **Webhooks** need an always-on host with a public HTTPS address, and a project administrator to create them. Azure's
  documentation lists no event for "draft published", so step 2 must test this first.
  Fallback: the next PR update event, or the 8 AM sync.

## Goals
- At 8 AM Asia/Dhaka, every day, sync Azure DevOps and then post one Teams message (split only if too large).
- List open and draft PRs with no linked ticket.
- List open and draft PRs whose linked ticket has no points or no due date.
- List in-progress tickets with no points or no due date, even without a PR **(call:** they feed "freest" and effort).

## Non-goals
Webhooks, mentions, the AI reviewer, effort scoring, dashboard changes, and writing anything to Azure DevOps.

## Anti-goals
- Wrong accusations: a ticket that has points must never be listed because the sync missed it.
- Silent failure: no message must never be mistakable for "nothing is missing".

## Approaches
- **A. Grow the `sync/` service (first Node, now Python); add a separate worker for AI review in step 4. Used here.** One tested codebase.
  Cost: scheduling and retries are ours to write.
- **B. Keep n8n for wiring.** Fastest start, but logic stays split between workflow JSON, SQL and Node.
- **C. Run AI review in Azure Pipelines.** Keeps review load off our host, but needs setup in every repository.

**n8n is removed in this step.** The user is skipping the 15-day Teams report for now because the dashboard covers it, and
n8n's comment grades only fed that report. Remove the container, its compose overrides, its `.env.example` entries and
the setup and cron instructions that call it. Keep the `n8n/` folder (prompts, SQL, fixtures) until step 5 reuses the
grading prompt, and do not delete n8n's data directory on any host **(call)**.

## Design

### Sync changes (`sync/app/`)
- Add `work_item.due_date`, through both `schema.sql` and the `MIGRATIONS` list. Source field: `DUE_DATE_FIELD`, default
  `Microsoft.VSTS.Scheduling.DueDate`.
- Points use the first field that has a value: `StoryPoints`, `Effort`, `Size` (all under `Microsoft.VSTS.Scheduling`).
  Zero counts as having points **(call)**.
- Request only fields that exist in the organization, so a missing field does not fail the sync.
- Also fetch every ticket linked to a synced PR, whatever its age, type or project. Today tickets unchanged for 45 days
  are not fetched, which would cause false alarms.
- Replace a PR's ticket links on each sync. Today links are only added, so a removed link looks present forever.

### The check (new module, pure function over database rows)
- PRs: status `OPEN`, drafts included and marked as draft, bot authors excluded with the existing name pattern.
- Tickets: the configured `TICKET_TYPES`. A PR linked only to other types, such as an Epic, counts as having no ticket **(call)**.
- Done tickets linked to an open PR are still checked. Removed tickets do not count as a ticket.
- PRs open longer than `CHECK_MAX_AGE_DAYS` (default 45) are counted in one line, not listed **(call:** real data had 350
  such PRs, some six years old).
- In-progress tickets unchanged for that long, and without a recent open PR, are counted in the same line **(call:** real data had
  about 490). They are not stored, so the dashboard keeps showing current work.
- A ticket appears once, listing everything it is missing and any open PRs linked to it.
- If a linked ticket could not be read, report it as "could not check", not as missing.

### The message
```
Daily ticket check: Thu 24 Dec          5 PRs, 3 tickets need attention

PRs without a ticket
  #4312  Fix invoice rounding         Rahim    open 3 days
  #4320  Draft: new export screen     Karim    open 1 day

Tickets missing details
  #881   Invoice totals               Rahim    no points, no due date   (PR #4298)
  #902   Export screen                Karim    no due date
```
- Each number links to Azure DevOps. Titles are shown literally and cannot change the card's formatting.
- Nothing missing: post one line saying everything is in order **(call)**.
- Single items that could not be refreshed: post the results with a warning that says how many.
- A whole repository or project that could not be read: retry, and on the third try of the day post the list with a warning
  that names it **(call)**.
- Failed sync, no repository read, or database unreachable for 10 minutes: post a short failure message instead of a list built from old data.

### Schedule and delivery
- The service schedules itself: `CHECK_TIME` (default `08:00`) in `CHECK_TZ` (default `Asia/Dhaka`).
- A `job_run` table records each day's successful post, so restarts do not post twice.
- If the service starts after 8 AM and today's check has not been posted, it runs then.
- Teams posts are tried three times. A failed sync or post leaves the day unmarked and is retried every 30 minutes, with
  at most one failure message per day **(call)**.
- New `TEAMS_CHECK_WEBHOOK_URL` sets the channel. If empty, the message is only logged.
- `POST /check?dry_run=1` returns the message without posting. It is internal, like `/sync`, and shares the one-sync-at-a-time lock.

## Testing
- Unit: each missing combination, drafts, bots, Epic-only links, zero points, old linked tickets, removed links, the
  all-clear and failure messages, message splitting, and run-once-per-day with catch-up.
- Integration: schema migration and link replacement against real MySQL.
- Manual: a dry run on real Azure data, compared by hand with a few PRs, before the first real post.

## Left to the builder
Scheduler library, module layout, card layout details, and log wording.

## Answers from the user
1. Tasks carry points, so the check covers all `TICKET_TYPES`.
2. Skip the 15-day Teams report for now; the dashboard is enough.
