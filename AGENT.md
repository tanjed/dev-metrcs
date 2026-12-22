# DevLake PR Inspector Orchestrator Agent

## Purpose
Coordinate deterministic Apache DevLake N-day PR reporting on an InstaBox VM, post clean Adaptive Cards to Microsoft Teams, and optionally run deep interactive review diagnostics using `skills/pr-analyzer/SKILL.md`.

## Automated Daily Execution Flow
1. External trigger (Cloudflare Worker Cron or `cron-job.org`) wakes InstaBox VM once daily via `POST /v1/machines/<id>/exec` launching `scripts/run_daily.sh` in the background (`nohup ... &`).
2. `scripts/run_daily.sh` starts Docker Compose, triggers DevLake Blueprint sync, and polls until `TASK_COMPLETED`.
3. Every `REPORT_EVERY_N_DAYS` (default `15`), `scripts/report_and_post.py`:
   - Queries DevLake MySQL (including 45-day lookback for same-branch repeat PRs & hotfixes).
   - Pseudonymizes names/repos & scrubs code blocks/emails/URLs before grading comments against `config/review_rubric.yaml` via Groq (`qwen/qwen3.8-27b`) or local Ollama (`qwen3.5:9b`).
   - Archives `report_<date>.json`, `report_<date>.md`, `review_threads_<date>.json`, and `cards_<date>.json`.
   - Posts chunked Adaptive Card v1.5 payloads (`<= 27 KB` each) to Teams Workflows webhook(s).
4. `state/last_report_date.txt` updates **only after** HTTP `200`/`202` from Teams, ensuring automatic retry on the next day if anything fails.

## Optional Interactive Deep Dive (Claude Code / Antigravity / Duet)
Set `LLM_ENABLED=false` (or use alongside automated grading), open `reports/report_<date>.json` + `reports/review_threads_<date>.json` + `config/context_notes.txt`, and invoke `skills/pr-analyzer/SKILL.md` to generate nuanced 1:1 talking points.
