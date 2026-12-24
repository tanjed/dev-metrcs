import json
import threading
from collections.abc import Callable
from concurrent.futures import Future
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from .card import build_failure_message, build_messages
from .config import CheckConfig
from .db import Db
from .gaps import find_gaps
from .sync import SyncResult

JOB = "daily-check"
FAILURE = "daily-check-failure"
RETRY = timedelta(minutes=30)
FULL_TRIES = 3  # attempts per day to get a complete list before posting an incomplete one
DB_GRACE = timedelta(minutes=10)  # MySQL may still be starting


class SingleFlight[T]:
    """Calls made while one is running wait for it and share its result."""

    def __init__(self, fn: Callable[[], T]):
        self._fn, self._lock, self._running = fn, threading.Lock(), None

    def __call__(self) -> T:
        with self._lock:
            mine = self._running is None
            if mine:
                self._running = Future()
            future = self._running
        if mine:
            try:
                future.set_result(self._fn())
            except BaseException as e:
                future.set_exception(e)
            finally:
                with self._lock:
                    self._running = None
        return future.result()

    @property
    def running(self) -> bool:
        return self._running is not None


def is_due(now: datetime, time: str, tz: str, last_day: str | None, last_attempt: datetime | None) -> bool:
    """Asked every minute, so it also covers a late start, a VM that slept past the time, and retries."""
    local = now.astimezone(ZoneInfo(tz))
    return f"{local:%H:%M}" >= time and last_day != f"{local:%Y-%m-%d}" and (last_attempt is None or now - last_attempt >= RETRY)


class Daily:
    def __init__(self, *, sync: Callable[[], SyncResult], db: Db, post: Callable[[str, dict], None], cfg: CheckConfig,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC), log: Callable[[str], None] = print):
        self._sync, self._db, self._post, self._cfg, self._now, self._log = sync, db, post, cfg, now, log
        self._ready = False  # tables exist
        self._done_day: str | None = None  # also covers "no webhook URL", which is not recorded in the database
        self._notice_day: str | None = None
        self._last_attempt: datetime | None = None
        self._attempts = ("", 0)  # day, attempts on that day
        self._db_down_since: datetime | None = None
        self._real = SingleFlight(self._run)
        self._dry = SingleFlight(self._dry_run)

    def run(self, dry_run: bool = False) -> dict:
        return self._dry() if dry_run else self._real()

    def tick(self) -> dict:
        """Run the check if today's is due. Never raises."""
        try:
            if self._real.running:
                return self._real()
            if not self._due(self._done_day):
                return {"ok": True, "skipped": True}
            try:
                if not self._ready:
                    self._db.init()
                    self._ready = True
                last_day = self._db.get_job_day(JOB)
                self._db_down_since = None
            except Exception as e:
                now = self._now()
                self._db_down_since = self._db_down_since or now
                if now - self._db_down_since >= DB_GRACE:
                    self._notify_failure(now, self._day(now), RuntimeError(f"the database is not reachable ({type(e).__name__})"))
                raise
            self._done_day = last_day or self._done_day
            if not self._due(last_day):
                return {"ok": True, "skipped": True}
            return self._real()
        except Exception as e:
            return self._failed(e)

    def _due(self, last_day: str | None) -> bool:
        return is_due(self._now(), self._cfg.time, self._cfg.tz, last_day, self._last_attempt)

    def _failed(self, e: Exception) -> dict:
        self._log(f"ERROR daily check: {e}")
        return {"ok": False, "error": str(e)}

    def _day(self, at: datetime) -> str:
        return f"{at.astimezone(ZoneInfo(self._cfg.tz)):%Y-%m-%d}"

    def _check(self, at: datetime, accept_incomplete: bool) -> list[dict]:
        s = self._sync()
        if not s.repos_read:
            raise RuntimeError("no repository could be read: " + (s.errors[0] if s.errors else "check AZURE_DEVOPS_PROJECTS and AZURE_DEVOPS_REPOS"))
        if s.incomplete and not accept_incomplete:
            raise RuntimeError("could not read " + ", ".join(s.incomplete))
        gaps = find_gaps(**self._db.load_check_data(s.run_at), unreadable=s.unreadable_tickets, old_doing=s.old_doing_tickets, now=at, max_age_days=self._cfg.max_age_days)
        return build_messages(gaps, now=at, tz=self._cfg.tz, max_age_days=self._cfg.max_age_days, 
                              unread=s.incomplete, failed_items=len(s.errors) - len(s.incomplete))

    def _send(self, messages: list[dict]) -> None:
        if not self._cfg.webhook_url:
            self._log("TEAMS_CHECK_WEBHOOK_URL is not set; message not posted: " + json.dumps(messages, ensure_ascii=False))
            return
        for m in messages:
            self._post(self._cfg.webhook_url, m)

    def _dry_run(self) -> dict:
        try:
            return {"ok": True, "messages": self._check(self._now(), accept_incomplete=True)}
        except Exception as e:
            return self._failed(e)

    def _run(self) -> dict:
        at = self._last_attempt = self._now()
        day = self._day(at)
        attempt = self._attempts[1] + 1 if self._attempts[0] == day else 1
        self._attempts = (day, attempt)
        try:
            messages = self._check(at, accept_incomplete=attempt >= FULL_TRIES)
        except Exception as e:
            self._notify_failure(at, day, e)
            return self._failed(e)
        try:
            self._send(messages)
            self._done_day = day
            if self._cfg.webhook_url:
                self._db.set_job_day(JOB, day)
        except Exception as e:
            return self._failed(e)
        self._log(f"daily check done for {day}")
        return {"ok": True, "posted": bool(self._cfg.webhook_url)}

    def _notify_failure(self, at: datetime, day: str, error: Exception) -> None:
        """At most one notice per day, also across restarts when the database is reachable."""
        try:
            if self._notice_day == day or self._noticed_in_db(day):
                return
            self._send([build_failure_message(now=at, tz=self._cfg.tz, reason=str(error))])
            self._notice_day = day
            self._db.set_job_day(FAILURE, day)
        except Exception as e:
            self._log(f"ERROR failure notice: {e}")

    def _noticed_in_db(self, day: str) -> bool:
        try:
            return self._db.get_job_day(FAILURE) == day
        except Exception:
            return False
