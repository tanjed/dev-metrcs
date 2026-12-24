import json
import threading
import time
from datetime import datetime

import pytest

from app.config import CheckConfig
from app.daily import Daily, SingleFlight, is_due
from app.sync import SyncResult


def dhaka(hm, day=24):
    return datetime.fromisoformat(f"2026-12-{day}T{hm}:00+06:00")


def test_is_due():
    def due(now, last_day=None, last_attempt=None):
        return is_due(now, "08:00", "Asia/Dhaka", last_day, last_attempt)
    assert not due(dhaka("07:59"))
    assert due(dhaka("08:00"))
    assert due(dhaka("15:00"), "2026-12-23")
    assert not due(dhaka("15:00"), "2026-12-24")
    assert not due(dhaka("00:30", 25), "2026-12-24")
    assert not due(dhaka("08:29"), last_attempt=dhaka("08:00"))
    assert due(dhaka("08:30"), last_attempt=dhaka("08:00"))


class World:
    """Fake sync, database, Teams and clock around a real Daily."""

    def __init__(self, webhook_url="https://hook"):
        self.at, self.syncs, self.posted, self.days, self.logs = dhaka("08:00"), 0, [], {}, []
        self.result = self.sync_error = self.post_error = None
        self.db_down, self.sync_seconds = False, 0
        self.daily = Daily(sync=self.sync, db=self, post=self.post, cfg=CheckConfig("08:00", "Asia/Dhaka", webhook_url, 45), now=lambda: self.at, log=self.logs.append)

    def sync(self):
        self.syncs += 1
        time.sleep(self.sync_seconds)
        if self.sync_error:
            raise self.sync_error
        return self.result or SyncResult(run_at=self.at, repos_read=1, prs=1)

    def post(self, url, message):
        if self.post_error:
            raise self.post_error
        self.posted.append(json.dumps(message))

    def _up(self):
        if self.db_down:
            raise ConnectionError("db down")

    def init(self): self._up()
    def get_job_day(self, job): self._up(); return self.days.get(job)
    def set_job_day(self, job, day): self._up(); self.days[job] = day
    def load_check_data(self, run_at):
        self._up()
        return {"prs": [{"pr_id": 7, "title": "x", "author": "A", "is_draft": 0, "created_at": dhaka("08:00", 20), "url": None}], "links": [], "tickets": []}

    def tick(self, hm=None, day=24):
        if hm:
            self.at = dhaka(hm, day)
        return self.daily.tick()


def test_success_posts_marks_the_day_and_does_not_repeat():
    w = World()
    w.tick("08:00")
    assert len(w.posted) == 1 and "#7" in w.posted[0] and w.days["daily-check"] == "2026-12-24"
    w.tick("09:00")
    assert w.syncs == 1
    w.tick("08:00", 25)
    assert len(w.posted) == 2


def test_a_restart_does_not_post_again():
    w = World()
    w.days["daily-check"] = "2026-12-24"
    w.tick("09:00")
    assert w.syncs == 0


def test_failed_sync_gives_one_notice_then_recovers():
    w = World()
    w.sync_error = RuntimeError("HTTP 401")
    for t in ("08:00", "08:30", "09:00"):
        w.tick(t)
    assert w.syncs == 3 and len(w.posted) == 1 and "could not run" in w.posted[0] and "401" in w.posted[0]
    assert "daily-check" not in w.days
    w.sync_error = None
    w.tick("09:30")
    assert "#7" in w.posted[1] and w.days["daily-check"] == "2026-12-24"


def test_sync_that_read_no_repository_is_a_failure():
    w = World()
    w.result = SyncResult(run_at=w.at, work_items=16, errors=["repos of P: 401"], incomplete=["repositories of P"])
    w.tick()
    assert "could not run" in w.posted[0]


def test_partial_sync_posts_with_a_warning():
    w = World()
    w.result = SyncResult(run_at=w.at, repos_read=1, prs=1, errors=["PR 9: 500"])
    w.tick()
    assert "1 item could not be refreshed" in w.posted[0] and w.days["daily-check"] == "2026-12-24"


def test_failed_post_is_retried():
    w = World()
    w.post_error = RuntimeError("HTTP 500")
    w.tick()
    assert "daily-check" not in w.days
    w.post_error = None
    w.tick("08:30")
    assert "#7" in w.posted[-1] and w.days["daily-check"] == "2026-12-24"


def test_dry_run_posts_and_marks_nothing():
    w = World()
    r = w.daily.run(dry_run=True)
    assert r["ok"] and "#7" in json.dumps(r["messages"]) and (w.posted, w.days) == ([], {})
    w.tick()
    assert len(w.posted) == 1


def test_without_webhook_url_it_syncs_once_and_logs():
    w = World(webhook_url="")
    w.tick()
    w.tick("12:00")
    assert w.syncs == 1 and w.posted == [] and w.days == {} and "#7" in "\n".join(w.logs)


def test_overlapping_runs_share_one():
    w = World()
    w.sync_seconds = 0.2
    threads = [threading.Thread(target=w.daily.run), threading.Thread(target=w.tick)]
    threads[0].start(); time.sleep(0.05); threads[1].start()
    for t in threads:
        t.join()
    assert w.syncs == 1 and len(w.posted) == 1


def test_tick_never_raises_when_the_database_is_down_and_recovers():
    w = World()
    w.db_down = True
    assert w.tick()["ok"] is False
    w.db_down = False
    w.tick("08:01")
    assert len(w.posted) == 1


def test_single_flight_shares_errors_and_starts_fresh_afterwards():
    calls = []

    def boom():
        calls.append(1)
        raise ValueError("x")
    f = SingleFlight(boom)
    for _ in range(2):
        with pytest.raises(ValueError):
            f()
    assert len(calls) == 2


def test_no_repository_read_without_an_error_is_still_a_failure():
    w = World()
    w.result = SyncResult(run_at=w.at, work_items=5)
    w.tick()
    assert "could not run" in w.posted[0] and "no repository" in w.posted[0] and "daily-check" not in w.days


def test_unread_part_is_retried_twice_then_posted_with_its_name():
    w = World()
    w.result = SyncResult(run_at=w.at, repos_read=3, prs=9, errors=["PRs of P/bus: 503"], incomplete=["PRs of P/bus"])
    w.tick("08:00")
    w.tick("08:30")
    assert len(w.posted) == 1 and "could not run" in w.posted[0] and "daily-check" not in w.days
    w.tick("09:00")
    assert "could not read PRs of P/bus" in w.posted[1] and "#7" in w.posted[1] and "refreshed" not in w.posted[1]
    assert w.days["daily-check"] == "2026-12-24"
    w.tick("08:00", 25)  # a new day starts counting again
    assert "could not run" in w.posted[2]


def test_unread_part_that_recovers_gives_the_full_list():
    w = World()
    w.result = SyncResult(run_at=w.at, repos_read=3, errors=["x"], incomplete=["tickets of P"])
    w.tick("08:00")
    w.result = None
    w.tick("08:30")
    assert "Warning" not in w.posted[1] and w.days["daily-check"] == "2026-12-24"


def test_dry_run_shows_an_incomplete_result_at_once():
    w = World()
    w.result = SyncResult(run_at=w.at, repos_read=3, errors=["x"], incomplete=["tickets of P"])
    assert "could not read tickets of P" in json.dumps(w.daily.run(dry_run=True)["messages"])


def test_database_down_gives_one_notice_after_ten_minutes():
    w = World()
    w.db_down = True
    for t in ("07:30", "08:00", "08:09"):
        w.tick(t)
    assert w.posted == []  # a normal boot stays quiet
    for t in ("08:10", "08:11", "12:00"):
        w.tick(t)
    assert len(w.posted) == 1 and "could not run" in w.posted[0]
    w.db_down = False
    w.tick("12:01")
    assert "#7" in w.posted[1]
