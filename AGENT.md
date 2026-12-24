# Engineering effort platform

## Purpose
Show the real effort behind each developer's work, starting with complete ticket data: every PR has a ticket, and every ticket has points and a due date.

## How it runs
1. `azure-sync` (`sync/`, Python) wakes up its daily check at `CHECK_TIME`. On a VM that sleeps, `cron/` wakes it.
2. It pulls PRs, review comments, tickets and PR-to-ticket links from Azure DevOps into MySQL. It never writes to Azure DevOps.
3. `app/gaps.py` finds what is missing, `app/card.py` builds the message, `app/teams.py` posts it. `job_run` records the day, so it is posted once.
4. Grafana reads the same MySQL tables.

Setup and commands: `README.md`. Designs: `docs/superpowers/specs/`. New code is Python; AI features will use Pydantic AI.

## Optional interactive deep dive (Claude Code or similar)
Open a report JSON plus the review threads, and invoke `skills/pr-analyzer/SKILL.md` for 1:1 talking points.
