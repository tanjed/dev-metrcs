# Engineering effort platform

## Purpose
Show the real effort behind each developer's work: the points of finished tickets and the quality of their reviews. Never a ranking by counts.

## How it runs
1. `azure-sync` (`sync/app/main.py`) runs three loops: the daily sync and ticket check (`daily.py`), the watcher (`watcher.py`: review requests, AI review queue, ticket comments) and the poster (`posting.py`).
2. `hooks.py` is a separate, internet-facing app. It stores event ids; the watcher reads the details from Azure itself.
3. `ai_worker.py` is a separate container: `checkout.py` reads code from git objects without checking it out, `ai_review.py` is the Pydantic AI agent, `grading.py` grades human review comments.
4. Grafana reads MySQL with a user limited to the dashboard tables (`scripts/grafana_db_user.sh`).

## Rules
- New code is Python; AI features use Pydantic AI. Pure logic lives in files without I/O (`gaps.py`, `reviewers.py`, `card.py`, `mapping.py`).
- Only `Azure.create_thread` writes to Azure, and only `posting.py` calls it. The write token never reaches the AI container.
- Every feature is off until its setting is filled in.
- Comments we post end with `AI_FOOTER`, so they never count as human review.
- Text from Azure goes into `TextRun`s in Teams cards; a `TextBlock` would interpret it.

Setup and commands: `README.md`. Designs: `docs/superpowers/specs/`.
