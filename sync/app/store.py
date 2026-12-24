"""SQL for the watcher and the AI worker: events, PRs already handled, review requests and jobs."""
from collections.abc import Sequence
from datetime import datetime

from .db import Db
from .gaps import BOT_PATTERN


class Store:
    def __init__(self, db: Db):
        self._db, self._q = db, db.query

    def init(self) -> None:
        self._db.init()

    # --- events ---
    def add_events(self, events: Sequence[dict], now: datetime) -> None:
        """An event id seen before is ignored, so a repeated delivery does nothing."""
        for e in events:
            self._q("INSERT IGNORE INTO hook_event (event_id, kind, ref_id, received_at, next_try_at) VALUES (%s, %s, %s, %s, %s)", (e["event_id"], e["kind"], e["ref_id"], now, now))

    def due_events(self, now: datetime) -> list[dict]:
        return self._q("SELECT * FROM hook_event WHERE state = 'NEW' AND next_try_at <= %s ORDER BY received_at, event_id LIMIT 50", (now,))

    def finish_event(self, event_id: str, note: str | None = None) -> None:
        self._q("UPDATE hook_event SET state = 'DONE', note = %s WHERE event_id = %s", (note and note[:300], event_id))

    def retry_event(self, event_id: str, attempts: int, at: datetime | None, error: str) -> None:
        """at=None gives up."""
        self._q("UPDATE hook_event SET state = IF(%s IS NULL, 'FAILED', 'NEW'), attempts = %s, next_try_at = COALESCE(%s, next_try_at), note = %s WHERE event_id = %s",
                (at, attempts, at, error[:300], event_id))

    def prune(self, before: datetime) -> None:
        self._q("DELETE FROM hook_event WHERE state <> 'NEW' AND received_at < %s", (before,))

    # --- marks ---
    def get_mark(self, name: str) -> datetime | None:
        rows = self._q("SELECT at FROM app_mark WHERE name = %s", (name,))
        return rows[0]["at"] if rows else None

    def set_mark(self, name: str, at: datetime) -> None:
        self._q("REPLACE INTO app_mark (name, at) VALUES (%s, %s)", (name, at))

    # --- PRs ---
    def is_ready_known(self, pr_id: int) -> bool:
        return bool(self._q("SELECT 1 FROM pr_ready WHERE pr_id = %s", (pr_id,)))

    def add_ready(self, pr_ids: Sequence[int], now: datetime, baseline: bool = False) -> None:
        for i in pr_ids:
            self._q("INSERT IGNORE INTO pr_ready (pr_id, seen_at, baseline) VALUES (%s, %s, %s)", (i, now, baseline))

    def open_ready_prs(self, before: datetime) -> list[int]:
        return [r["pr_id"] for r in self._q("SELECT pr_id FROM pr WHERE status = 'OPEN' AND is_draft = 0 AND created_at < %s", (before,))]

    def missed_prs(self, since: datetime) -> list[int]:
        """Open, ready PRs seen by a sync after `since` that were never handled."""
        return [r["pr_id"] for r in self._q("SELECT pr_id FROM pr WHERE status = 'OPEN' AND is_draft = 0 AND synced_at >= %s AND pr_id NOT IN (SELECT pr_id FROM pr_ready)", (since,))]

    def is_watched(self, project: str, repo: str) -> bool:
        return bool(self._q("SELECT 1 FROM watched_repo WHERE project = %s AND repo = %s", (project, repo)))

    def watch_synced_repos(self, since: datetime, opened_before: datetime, now: datetime) -> None:
        """A repository that shows up for the first time brings its old open PRs along; those are not news."""
        for r in self._q("SELECT DISTINCT project, repo FROM pr WHERE synced_at >= %s AND NOT EXISTS (SELECT 1 FROM watched_repo w WHERE w.project = pr.project AND w.repo = pr.repo)", (since,)):
            self._q("INSERT IGNORE INTO pr_ready (pr_id, seen_at, baseline) SELECT pr_id, %s, 1 FROM pr WHERE project = %s AND repo = %s AND status = 'OPEN' AND is_draft = 0 AND created_at < %s",
                    (now, r["project"], r["repo"], opened_before))
            self._q("INSERT IGNORE INTO watched_repo (project, repo, since) VALUES (%s, %s, %s)", (r["project"], r["repo"], now))

    # --- people ---
    def known_names(self) -> list[str]:
        return [r["name"] for r in self._q("SELECT DISTINCT name FROM person")]

    def active_people(self, since: datetime, project: str | None = None, repo: str | None = None) -> list[str]:
        where, args = (" AND p.project = %s AND p.repo = %s", (project, repo)) if repo else ("", ())
        rows = self._q(f"SELECT p.author AS name FROM pr p WHERE p.created_at >= %s{where} UNION SELECT c.author FROM pr_comment c JOIN pr p ON p.pr_id = c.pr_id WHERE c.created_at >= %s{where}",
                       (since, *args, since, *args))
        return [r["name"] for r in rows if r["name"]]

    def emails(self) -> dict[str, str]:
        """Only names that belong to one address: mentioning the wrong namesake is worse than no mention."""
        return {r["name"]: r["address"] for r in self._q("SELECT name, MAX(unique_name) AS address FROM person GROUP BY name HAVING COUNT(*) = 1")}

    def last_asked(self) -> dict[str, datetime]:
        return {r["name"]: r["at"] for r in self._q("SELECT name, MAX(asked_at) AS at FROM review_request GROUP BY name")}

    def add_asked(self, pr_id: int, names: Sequence[str], now: datetime) -> None:
        for name in names:
            self._q("REPLACE INTO review_request (pr_id, name, asked_at) VALUES (%s, %s, %s)", (pr_id, name, now))

    # --- tickets ---
    def doing_tickets(self, since: datetime) -> list[dict]:
        return self._q("SELECT assignee, points FROM work_item WHERE state_category = 'DOING' AND assignee IS NOT NULL AND changed_at >= %s "
                       "AND synced_at >= (SELECT MAX(synced_at) FROM work_item) - INTERVAL 1 DAY", (since,))  # not refreshed: removed or deleted in Azure

    def changed_tickets(self, since: datetime) -> list[dict]:
        return self._q("SELECT id, type, project, changed_at FROM work_item WHERE changed_at >= %s", (since,))

    # --- messages ---
    def begin_send(self, name: str, now: datetime) -> bool:
        """Call before posting; False = already sent. If this cannot be written, nothing is posted, so a broken database never repeats a message.

        A row that was begun but not ended means we stopped in between and cannot know if Teams got it: repeated at most twice.
        """
        rows = self._q("SELECT tries, sent FROM sent_message WHERE name = %s", (name,))
        if rows and (rows[0]["sent"] or rows[0]["tries"] >= 3):
            return False
        self._q("INSERT INTO sent_message (name, at) VALUES (%s, %s) AS new ON DUPLICATE KEY UPDATE tries = sent_message.tries + 1, at = new.at", (name, now))
        return True

    def end_send(self, name: str, ok: bool, now: datetime) -> None:
        self._q("UPDATE sent_message SET sent = 1, at = %s WHERE name = %s", (now, name)) if ok else self._q("DELETE FROM sent_message WHERE name = %s", (name,))

    # --- AI review ---
    def add_review_job(self, pr_id: int, now: datetime) -> None:
        self._q("INSERT IGNORE INTO review_job (pr_id, created_at) VALUES (%s, %s)", (pr_id, now))

    def claim_review(self, now: datetime, retry_before: datetime, stale_before: datetime) -> dict | None:
        """The oldest waiting job, now marked as running. A job left running by a crash becomes available again."""
        self._q("UPDATE review_job SET state = IF(attempts >= 3, 'FAILED', 'NEW'), note = 'interrupted' WHERE state = 'RUNNING' AND started_at < %s", (stale_before,))
        rows = self._q("SELECT * FROM review_job WHERE state = 'NEW' AND (started_at IS NULL OR started_at <= %s) ORDER BY created_at LIMIT 1", (retry_before,))
        if not rows:
            return None
        self._q("UPDATE review_job SET state = 'RUNNING', attempts = attempts + 1, started_at = %s WHERE pr_id = %s", (now, rows[0]["pr_id"]))
        return {**rows[0], "attempts": rows[0]["attempts"] + 1}

    def release_review(self, pr_id: int, note: str) -> None:
        self._q("UPDATE review_job SET state = 'NEW', attempts = GREATEST(attempts - 1, 0), note = %s WHERE pr_id = %s", (note[:300], pr_id))

    def add_run(self, pr_id: int, now: datetime) -> int:
        with self._db._transaction() as c:
            c.execute("INSERT INTO ai_run (pr_id, started_at) VALUES (%s, %s)", (pr_id, now.replace(tzinfo=None)))
            return c.lastrowid

    def end_run(self, run: int, input_tokens: int, output_tokens: int) -> None:
        self._q("UPDATE ai_run SET input_tokens = %s, output_tokens = %s WHERE id = %s", (input_tokens, output_tokens, run))

    def reviews_started_since(self, since: datetime) -> int:
        """Every paid run, repeats included."""
        return self._q("SELECT COUNT(*) AS n FROM ai_run WHERE started_at >= %s AND (input_tokens IS NULL OR input_tokens > 0)", (since,))[0]["n"]

    def finish_review(self, pr_id: int, state: str, now: datetime, *, note: str | None = None, summary: str | None = None, model: str | None = None,
                      input_tokens: int | None = None, output_tokens: int | None = None) -> None:
        self._q("UPDATE review_job SET state = %s, finished_at = %s, note = %s, summary = %s, model = %s, input_tokens = %s, output_tokens = %s WHERE pr_id = %s",
                (state, now, note, summary, model, input_tokens, output_tokens, pr_id))

    def save_findings(self, pr_id: int, findings: Sequence) -> None:
        self._q("DELETE FROM review_finding WHERE pr_id = %s", (pr_id,))
        for n, f in enumerate(findings, 1):
            self._q("INSERT INTO review_finding (pr_id, n, path, line, severity, title, body) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                    (pr_id, n, f.path, f.line, f.severity, f.title[:300], f.comment[:8000]))

    def reviews_to_post(self) -> list[dict]:
        """Recent ones only, so switching posting on does not flood old PRs."""
        return self._q("SELECT pr_id, summary FROM review_job WHERE state = 'DONE' AND finished_at >= UTC_TIMESTAMP() - INTERVAL 1 DAY ORDER BY finished_at")

    def findings(self, pr_id: int) -> list[dict]:
        return self._q("SELECT * FROM review_finding WHERE pr_id = %s ORDER BY n", (pr_id,))

    def set_finding_thread(self, pr_id: int, n: int, thread_id: int) -> None:
        self._q("UPDATE review_finding SET thread_id = %s WHERE pr_id = %s AND n = %s", (thread_id, pr_id, n))

    def set_posted(self, pr_id: int, state: str, now: datetime) -> None:
        self._q("UPDATE review_job SET state = %s, posted_at = IF(%s = 'POSTED', %s, NULL) WHERE pr_id = %s", (state, state, now, pr_id))

    # --- grades ---
    def ungraded_comments(self, since: datetime, limit: int) -> list[dict]:
        """Comments people left on somebody else's PR: not graded yet, or answered since. `replies` counts later answers from others."""
        replies = ("(SELECT COUNT(*) FROM pr_comment o WHERE o.pr_id = c.pr_id AND o.thread_id = c.thread_id AND o.comment_id > c.comment_id "
                   "AND LOWER(o.author) <> LOWER(c.author) AND NOT REGEXP_LIKE(o.author, %s, 'i'))")
        return self._q(f"SELECT c.*, p.author AS pr_author, p.files_changed, p.status, {replies} AS replies FROM pr_comment c JOIN pr p ON p.pr_id = c.pr_id "
                       "LEFT JOIN comment_grade g ON g.pr_id = c.pr_id AND g.thread_id = c.thread_id AND g.comment_id = c.comment_id "
                       f"WHERE (g.pr_id IS NULL OR {replies} > g.replies) AND c.created_at >= %s AND LOWER(c.author) <> LOWER(COALESCE(p.author, '')) "
                       "AND NOT REGEXP_LIKE(c.author, %s, 'i') ORDER BY c.created_at LIMIT %s", (BOT_PATTERN, BOT_PATTERN, since, BOT_PATTERN, limit))

    def thread_comments(self, pr_id: int) -> list[dict]:
        return self._q("SELECT thread_id, comment_id, author, body FROM pr_comment WHERE pr_id = %s ORDER BY thread_id, comment_id", (pr_id,))

    def apply_weights(self, weights: dict[str, float]) -> None:
        """Give comments that are already graded the weights of today's rubric."""
        for tier, weight in weights.items():
            self._q("UPDATE comment_grade SET weight = %s WHERE tier = %s AND rejected = 0", (weight, tier))

    def add_grades(self, rows: Sequence[dict]) -> None:
        cols = ("pr_id", "thread_id", "comment_id", "tier", "weight", "tags", "rationale", "model", "graded_at", "rejected", "replies")
        for r in rows:
            self._q(f"REPLACE INTO comment_grade ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})", [r[c] for c in cols])
