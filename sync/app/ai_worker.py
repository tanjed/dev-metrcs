"""The container that talks to the AI. It can read code but has no token that can write to Azure."""
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

from pydantic_ai.exceptions import ModelAPIError, UsageLimitExceeded
from pydantic_ai.usage import RunUsage

from .ai_review import Review, build_agent, keep_valid, load_skill, review
from .azure import Azure
from .checkout import Checkout
from .config import load_ai_config, load_config
from .db import Db
from .grading import Grader, build_grader, load_rubric
from .store import Store

TRIES = 3
RETRY, STALE, OUTAGE = timedelta(minutes=10), timedelta(hours=1), timedelta(minutes=15)
GRADED = "comments-graded"


def is_outage(e: Exception) -> bool:
    """Overload, limits, a refused key or no credit: nothing is wrong with this PR, so it keeps its tries."""
    if not isinstance(e, ModelAPIError):
        return False
    return getattr(e, "status_code", None) not in (400, 413, 422) or "credit" in str(e).lower()


class ReviewWorker:
    def __init__(self, *, azure: Callable[[], Azure], store: Store, checkout: Callable[[dict], Checkout], run: Callable[[dict, Checkout, RunUsage], Review], model: str, max_per_day: int,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC), log: Callable[[str], None] = print):
        self._azure, self._store, self._checkout, self._run, self._model, self._max, self._now, self._log = azure, store, checkout, run, model, max_per_day, now, log
        self._not_before: datetime | None = None

    def tick(self) -> bool:
        """Review one waiting PR. False if there was nothing to do."""
        now = self._now()
        if self._not_before and now < self._not_before:
            return False
        if self._store.reviews_started_since(now - timedelta(days=1)) >= self._max:
            return False
        job = self._store.claim_review(now, now - RETRY, now - STALE)
        if not job:
            return False
        pr_id, usage = job["pr_id"], RunUsage()
        run = self._store.add_run(pr_id, now)
        try:
            self._review(pr_id, usage)
        except Exception as e:
            if is_outage(e):
                self._log(f"the AI provider is not available ({str(e)[:300]}); PR {pr_id} waits")
                self._not_before = self._now() + OUTAGE
                self._store.release_review(pr_id, f"waiting for the AI provider: {e}"[:300])
                return True
            final = job["attempts"] >= TRIES or isinstance(e, UsageLimitExceeded)
            self._log(f"ERROR AI review of PR {pr_id}: {type(e).__name__}: {str(e)[:300]}")
            self._store.finish_review(pr_id, "FAILED" if final else "NEW", self._now(), note=f"{type(e).__name__}: {e}"[:300])
        finally:
            self._store.end_run(run, usage.input_tokens, usage.output_tokens)
        return True

    def _review(self, pr_id: int, usage: RunUsage) -> None:
        azure = self._azure()
        try:
            raw = azure.get_pull_request(pr_id)
        finally:
            azure.close()
        if raw.get("status") != "active" or raw.get("isDraft"):
            self._store.finish_review(pr_id, "SKIPPED", self._now(), note="not open for review any more")
            return
        if raw.get("forkSource"):
            self._store.finish_review(pr_id, "SKIPPED", self._now(), note="comes from a fork, which the AI review does not support")
            return
        checkout = self._checkout(raw)
        changes = checkout.changes()
        if not changes:
            self._store.finish_review(pr_id, "SKIPPED", self._now(), note="no changes against the target branch")
            return
        pr = {"pr_id": pr_id, "title": raw.get("title"), "description": raw.get("description"), "project": raw["repository"]["project"]["name"], "repo": raw["repository"]["name"]}
        result = self._run(pr, checkout, usage)
        findings = keep_valid(result.findings, changes)
        self._store.save_findings(pr_id, findings)
        self._store.finish_review(pr_id, "DONE", self._now(), summary=result.summary[:4000], model=self._model, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens, note=None)
        self._log(f"AI review of PR {pr_id}: {len(findings)} findings, {len(result.findings) - len(findings)} left out")


def log(message: str) -> None:
    print(message, flush=True)


def main() -> None:
    env, files = os.environ, Path(os.environ.get("AI_FILES_DIR") or Path(__file__).parents[2])
    ai, cfg, store = load_ai_config(env), load_config(env), Store(Db(env))
    if not (ai.review or ai.grading):
        log("AI_REVIEW and AI_GRADING are both off; nothing to do")
        while True:  # exiting would only make Docker start us again
            time.sleep(3600)

    def checkout(raw: dict) -> Checkout:
        repo = raw["repository"]
        url = f"https://dev.azure.com/{quote(cfg.org, safe='')}/{quote(repo['project']['name'], safe='')}/_git/{quote(repo['name'], safe='')}"
        c = Checkout(Path(env.get("AI_CACHE_DIR") or "/cache"), url, token=cfg.pat, key=repo["id"])
        c.fetch(raw["sourceRefName"], raw["targetRefName"])
        return c

    reviewer = grader = None
    if ai.review:
        agent = build_agent(ai.model, load_skill(files / "skills/pr-reviewer/SKILL.md"), ai.effort)
        reviewer = ReviewWorker(azure=lambda: Azure(cfg.org, cfg.pat, log=log), store=store, checkout=checkout, model=ai.model, max_per_day=ai.max_per_day, log=log,
                                run=lambda pr, c, usage: review(agent, pr, c, max_tokens=ai.max_tokens, usage=usage))
    if ai.grading:
        rubric = load_rubric(files / "config/review_rubric.yaml")
        grader = Grader(store=store, agent=build_grader(ai.grading_model, (files / "config/grade_prompt.md").read_text(), rubric), rubric=rubric, model=ai.grading_model, log=log)
    log(f"AI worker started: reviews {'on' if reviewer else 'off'}, comment grading {'on with ' + ai.grading_model if grader else 'off'}")
    ready = False
    while True:
        busy = False
        try:
            if not ready:
                store.init()
                ready = True
            now = datetime.now(UTC)
            last = store.get_mark(GRADED) if grader else None
            if grader and (last is None or now - last >= timedelta(hours=20)):
                store.set_mark(GRADED, now)
                log(f"graded {grader.run()} review comments")
            busy = bool(reviewer and reviewer.tick())
        except Exception as e:
            log(f"ERROR AI worker: {type(e).__name__}: {str(e)[:300]}")
        if not busy:
            time.sleep(20)


if __name__ == "__main__":
    main()
