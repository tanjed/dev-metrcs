"""Puts the AI's findings on the PR. The only code that writes to Azure DevOps."""
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from .azure import Azure, AzureError
from .mapping import AI_FOOTER
from .store import Store

RETRY = timedelta(minutes=5)


def _safe(text: str) -> str:
    """The AI read text that anyone could have put in a PR, so it must not place links or pictures under our name."""
    return re.sub(r"<img\b[^>]*>?", "", re.sub(r"!?\[([^\]]*)\]\(\s*<?(?:https?:)?//[^)]*\)", r"\1", text, flags=re.I), flags=re.I)


def finding_text(f: dict) -> str:
    return f"**{f['severity'].capitalize()}: {_safe(f['title'])}**\n\n{_safe(f['body'])}\n\n{AI_FOOTER}"


def summary_text(summary: str | None, count: int) -> str:
    left = "No comments on the lines of this PR." if not count else f"Left {count} comment{'' if count == 1 else 's'} on this PR."
    return f"**AI review**\n\n{_safe(summary or '')}\n\n{left}\n\n{AI_FOOTER}"


class Poster:
    def __init__(self, *, azure: Callable[[], Azure], store: Store, now: Callable[[], datetime] = lambda: datetime.now(UTC), log: Callable[[str], None] = print):
        self._azure, self._store, self._now, self._log = azure, store, now, log
        self._not_before: dict[int, datetime] = {}

    def tick(self) -> None:
        """Never raises."""
        try:
            jobs = [j for j in self._store.reviews_to_post() if self._not_before.get(j["pr_id"], self._now()) <= self._now()]
            if not jobs:
                return
            azure = self._azure()
            try:
                for job in jobs:
                    try:
                        self._post(azure, job)
                    except Exception as e:
                        self._not_before[job["pr_id"]] = self._now() + RETRY
                        self._log(f"ERROR posting the AI review of PR {job['pr_id']}: {e}")
            finally:
                azure.close()
        except Exception as e:
            self._log(f"ERROR AI review posting: {e}")

    def _post(self, azure: Azure, job: dict) -> None:
        pr_id = job["pr_id"]
        pr = azure.get_pull_request(pr_id)
        if pr.get("status") != "active":
            self._store.set_posted(pr_id, "SKIPPED", self._now())
            return
        project, repo = pr["repository"]["project"]["name"], pr["repository"]["id"]
        # What an earlier, interrupted try already left there.
        there = {t["comments"][0].get("content"): t["id"] for t in azure.get_threads(project, repo, pr_id) if t.get("comments")}
        findings = self._store.findings(pr_id)
        placed = 0
        for f in findings:
            if f["thread_id"] is None:
                text = finding_text(f)
                thread = there.get(text) or self._place(azure, project, repo, pr_id, text, f)
                if thread is None:
                    continue
                self._store.set_finding_thread(pr_id, f["n"], thread)
            placed += 1
        text = summary_text(job["summary"], placed)
        if text not in there:
            azure.create_thread(project, repo, pr_id, text, closed=True)  # closed, so it never blocks "all comments resolved"
        self._store.set_posted(pr_id, "POSTED", self._now())
        self._log(f"posted the AI review of PR {pr_id}: {placed} of {len(findings)} comments")

    def _place(self, azure: Azure, project: str, repo: str, pr_id: int, text: str, f: dict) -> int | None:
        """On the line, else on the file. None if Azure rejects both: one odd finding must not hold up the others."""
        for line in dict.fromkeys((f["line"], None)):
            try:
                return azure.create_thread(project, repo, pr_id, text, f["path"], line)
            except AzureError as e:
                if e.status not in (400, 404):
                    raise
                self._log(f"PR {pr_id}: Azure rejected finding {f['n']} (line {line}): {e}")
        return None
