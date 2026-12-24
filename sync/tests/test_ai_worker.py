from datetime import UTC, datetime, timedelta

import pytest
from pydantic_ai.exceptions import ModelConnectionError, ModelHTTPError, UsageLimitExceeded

from app.ai_review import Finding, Review
from app.checkout import Change
from app.ai_worker import ReviewWorker
from tests.test_ai_review import FakeCheckout, finding
from tests.test_watcher import FakeAzure, raw_pr

NOW = datetime(2026, 12, 24, 5, tzinfo=UTC)


class Jobs:
    def __init__(self, *ids): self.runs = []; self.rows, self.findings, self.today = {i: {"pr_id": i, "state": "NEW", "attempts": 0} for i in ids}, {}, 0
    def claim_review(self, now, retry_before, stale_before):
        for r in self.rows.values():
            if r["state"] == "NEW" and r.get("started_at", retry_before) <= retry_before:
                r.update(state="RUNNING", attempts=r["attempts"] + 1, started_at=now); self.today += 1
                return dict(r)
    def release_review(self, pr_id, note): self.rows[pr_id].update(state="NEW", attempts=self.rows[pr_id]["attempts"] - 1, note=note)
    def add_run(self, pr_id, now): self.runs.append([pr_id, None, None]); return len(self.runs) - 1
    def end_run(self, run, input_tokens, output_tokens): self.runs[run][1:] = [input_tokens, output_tokens]
    def reviews_started_since(self, since): return len([r for r in self.runs if r[1] is None or r[1] > 0])
    def finish_review(self, pr_id, state, now, **o): self.rows[pr_id].update(state=state, **o)
    def save_findings(self, pr_id, findings): self.findings[pr_id] = findings


def worker(jobs, azure, run=None, limit=30, checkout=None):
    calls = []
    def default(pr, checkout, usage):
        calls.append(pr); usage.input_tokens, usage.output_tokens = 10, 2
        return Review(summary="s", findings=[Finding(**finding()), Finding(**finding(path="nope"))])
    w = ReviewWorker(azure=lambda: azure, store=jobs, checkout=lambda raw: checkout or FakeCheckout(), run=lambda pr, c, *, usage: ((run or default)(pr, c, usage), "m"), max_per_day=limit, now=lambda: w.at, log=lambda m: None)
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
    def boom(pr, checkout, usage): raise ConnectionError("overloaded")
    w = worker(jobs, azure, boom)
    w.tick(); assert jobs.rows[5]["state"] == "NEW"
    w.tick(); assert jobs.rows[5]["attempts"] == 1  # not yet
    for _ in range(2): w.at += timedelta(minutes=11); w.tick()
    assert jobs.rows[5]["state"] == "FAILED" and "overloaded" in jobs.rows[5]["note"]


def test_hitting_the_spending_limit_is_not_retried():
    azure, jobs = FakeAzure(), Jobs(5)
    azure.prs[5] = raw_pr(5)
    def limit(pr, checkout, usage): raise UsageLimitExceeded("total_tokens_limit")
    w = worker(jobs, azure, limit); w.tick()
    assert jobs.rows[5]["state"] == "FAILED"


def test_no_more_than_the_daily_number_of_reviews():
    azure, jobs = FakeAzure(), Jobs(1, 2, 3)
    azure.prs = {i: raw_pr(i) for i in (1, 2, 3)}
    w = worker(jobs, azure, limit=2)
    while w.tick(): pass
    assert [r["state"] for r in jobs.rows.values()] == ["DONE", "DONE", "NEW"]


@pytest.mark.parametrize("error", [ModelHTTPError(529, "m"), ModelHTTPError(401, "m"), ModelHTTPError(400, "m", {"error": {"message": "Your credit balance is too low"}}), ModelConnectionError("m", "down")])
def test_an_outage_at_the_provider_delays_reviews_but_loses_none(error):
    azure, jobs, down = FakeAzure(), Jobs(5), [True]
    azure.prs[5] = raw_pr(5)
    ok = lambda pr, c, usage: worker(jobs, azure)._run(pr, c, usage=usage)[0]
    def run(pr, checkout, usage):
        if down[0]: raise error
        return ok(pr, checkout, usage)
    w = worker(jobs, azure, run)
    for _ in range(20): w.tick(); w.at += timedelta(minutes=16)
    assert jobs.rows[5]["state"] == "NEW"
    down[0] = False; w.tick()
    assert jobs.rows[5]["state"] == "DONE"


def test_after_an_outage_the_worker_waits_before_the_next_pr():
    azure, jobs, tried = FakeAzure(), Jobs(5, 6), []
    azure.prs = {5: raw_pr(5), 6: raw_pr(6)}
    def run(pr, checkout, usage): tried.append(pr); raise ModelHTTPError(429, "m")
    w = worker(jobs, azure, run)
    assert w.tick() and not w.tick() and len(tried) == 1


def test_every_paid_try_counts_towards_the_daily_limit():
    azure, jobs = FakeAzure(), Jobs(1, 2)
    azure.prs = {1: raw_pr(1), 2: raw_pr(2)}
    def boom(pr, checkout, usage): usage.input_tokens = 500; raise ValueError("bad answer")
    w = worker(jobs, azure, boom, limit=2)
    for _ in range(6): w.tick(); w.at += timedelta(minutes=11)
    assert [r[1] for r in jobs.runs] == [500, 500]


def test_forks_and_empty_changes_are_not_reviewed():
    azure, jobs = FakeAzure(), Jobs(5, 6)
    azure.prs = {5: raw_pr(5, forkSource={"repository": {"id": "f"}}), 6: raw_pr(6)}
    empty = FakeCheckout(); empty.items = []
    w = worker(jobs, azure, checkout=empty)
    w.tick(); w.tick()
    assert [r["state"] for r in jobs.rows.values()] == ["SKIPPED"] * 2 and "fork" in jobs.rows[5]["note"] and w.calls == []
