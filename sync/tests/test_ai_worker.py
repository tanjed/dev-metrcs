from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from pydantic_ai.exceptions import UsageLimitExceeded

from app.ai_review import Finding, Review
from app.ai_worker import ReviewWorker
from tests.test_ai_review import FakeCheckout, finding
from tests.test_watcher import FakeAzure, raw_pr

NOW = datetime(2026, 12, 24, 5, tzinfo=UTC)


class Jobs:
    def __init__(self, *ids): self.rows, self.findings, self.today = {i: {"pr_id": i, "state": "NEW", "attempts": 0} for i in ids}, {}, 0
    def claim_review(self, now, retry_before, stale_before):
        for r in self.rows.values():
            if r["state"] == "NEW" and r.get("started_at", retry_before) <= retry_before:
                r.update(state="RUNNING", attempts=r["attempts"] + 1, started_at=now); self.today += 1
                return dict(r)
    def reviews_started_since(self, since): return self.today
    def finish_review(self, pr_id, state, now, **o): self.rows[pr_id].update(state=state, **o)
    def save_findings(self, pr_id, findings): self.findings[pr_id] = findings


def worker(jobs, azure, run=None, limit=30):
    calls = []
    def default(pr, checkout):
        calls.append(pr); return Review(summary="s", findings=[Finding(**finding()), Finding(**finding(path="nope"))]), SimpleNamespace(input_tokens=10, output_tokens=2)
    w = ReviewWorker(azure=lambda: azure, store=jobs, checkout=lambda raw: FakeCheckout(), run=run or default, model="m", max_per_day=limit, now=lambda: w.at, log=lambda m: None)
    w.at, w.calls = NOW, calls
    return w


def test_reviews_a_waiting_pr_once_and_stores_valid_findings():
    azure, jobs = FakeAzure(), Jobs(5)
    azure.prs[5] = raw_pr(5, description="why")
    w = worker(jobs, azure)
    assert w.tick() and not w.tick()
    assert jobs.rows[5]["state"] == "DONE" and jobs.rows[5]["input_tokens"] == 10 and jobs.rows[5]["summary"] == "s"
    assert [f.path for f in jobs.findings[5]] == ["app.py"] and w.calls[0]["description"] == "why"


def test_a_pr_that_closed_or_went_back_to_draft_is_skipped():
    for o in ({"status": "completed"}, {"isDraft": True}):
        azure, jobs = FakeAzure(), Jobs(5)
        azure.prs[5] = raw_pr(5, **o)
        w = worker(jobs, azure); w.tick()
        assert jobs.rows[5]["state"] == "SKIPPED" and w.calls == []


def test_failures_are_retried_three_times():
    azure, jobs = FakeAzure(), Jobs(5)
    azure.prs[5] = raw_pr(5)
    def boom(pr, checkout): raise ConnectionError("overloaded")
    w = worker(jobs, azure, boom)
    w.tick(); assert jobs.rows[5]["state"] == "NEW"
    w.tick(); assert jobs.rows[5]["attempts"] == 1  # not yet
    for _ in range(2): w.at += timedelta(minutes=11); w.tick()
    assert jobs.rows[5]["state"] == "FAILED" and "overloaded" in jobs.rows[5]["note"]


def test_hitting_the_spending_limit_is_not_retried():
    azure, jobs = FakeAzure(), Jobs(5)
    azure.prs[5] = raw_pr(5)
    def limit(pr, checkout): raise UsageLimitExceeded("total_tokens_limit")
    w = worker(jobs, azure, limit); w.tick()
    assert jobs.rows[5]["state"] == "FAILED"


def test_no_more_than_the_daily_number_of_reviews():
    azure, jobs = FakeAzure(), Jobs(1, 2, 3)
    azure.prs = {i: raw_pr(i) for i in (1, 2, 3)}
    w = worker(jobs, azure, limit=2)
    while w.tick(): pass
    assert [r["state"] for r in jobs.rows.values()] == ["DONE", "DONE", "NEW"]
