# PR Review Report

## Purpose
Every `REPORT_EVERY_N_DAYS` (15) days, post a PR and ticket report with LLM-graded review quality to Microsoft Teams. Optionally run deeper interactive review diagnostics with `skills/pr-analyzer/SKILL.md`.

## How it runs
1. A schedule (n8n's own trigger, or cron-job.org / a Cloudflare Worker for a VM that sleeps; see `cron/`) starts the n8n workflow `PR Review Report`.
2. `azure-sync` (`sync/`) pulls PRs, review comments, tickets and PR-to-ticket links from Azure DevOps into MySQL.
3. n8n runs the metric SQL (`n8n/sql/`), pseudonymizes names and repos, scrubs code, emails and URLs, and has the LLM (Claude or Groq, set in the `Config` node) grade review comments against `config/review_rubric.yaml`.
4. n8n posts Adaptive Cards (27 KB or less each) to Teams and records a dedupe marker in `n8n_report_state`, so a failed day is retried and a posted day is not repeated.

Setup, credentials and testing: `n8n/README.md`. Design: `docs/superpowers/specs/`.

## Optional interactive deep dive (Claude Code or similar)
Open a report JSON plus the review threads, and invoke `skills/pr-analyzer/SKILL.md` for 1:1 talking points.
