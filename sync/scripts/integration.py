"""Integration check against the real MySQL (no Azure needed). Run from the repository root:
docker compose run --rm --no-deps -v "$PWD/sync/scripts:/app/scripts:ro" azure-sync python scripts/integration.py
"""
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.config import load_config
from app.db import Db
from app.store import Store
from app.sync import run_sync

ID = 9_000_000  # far above real Azure ids; removed at the end


def day(n): return datetime(2026, 12, n, 10, tzinfo=UTC)
def iso(n): return day(n).isoformat()
def person(name): return {"displayName": name, "uniqueName": name.replace(" ", ".") + "@itest.invalid"}


class FakeAzure:
    linked = True

    def list_repos(self, project): return [{"id": "r1", "name": "itest-repo"}]

    def list_pull_requests(self, project, repo, since):
        base = {"repository": {"name": "itest-repo"}, "sourceRefName": "refs/heads/f/x", "targetRefName": "refs/heads/main"}
        return [{**base, "pullRequestId": ID + 1, "title": "যোগ x", "status": "completed", "createdBy": person("It Alice"), "creationDate": iso(1), "closedDate": iso(3), "labels": [{"name": "rollback"}]},
                {**base, "pullRequestId": ID + 2, "title": "WIP", "status": "active", "isDraft": True, "createdBy": person("It Bob"), "creationDate": iso(2)}]

    def get_threads(self, project, repo_id, pr_id):
        c = {"id": 1, "commentType": "text", "content": "rename please", "author": person("It Bob"), "publishedDate": iso(1)}
        return [{"id": 1, "comments": [c, {**c, "id": 2, "commentType": "system"}]}] if pr_id == ID + 1 else []

    def count_changed_files(self, project, repo_id, pr_id): return 4
    def get_pr_work_item_ids(self, project, repo_id, pr_id): return [ID + 10] if self.linked and pr_id == ID + 1 else []
    def get_state_categories(self, project): return {}
    def query_work_item_ids(self, project, since, types): return [ID + 10, ID + 11]
    def query_old_doing_ids(self, project, since, types, doing_states): return []

    def get_work_items(self, ids):
        # only test ids: the sync also refetches real in-progress tickets, which this fake must never answer for
        return [{"id": i, "fields": {"System.TeamProject": "itest", "System.WorkItemType": "Task", "System.Title": f"t{i}", "System.State": "Done" if i == ID + 10 else "Active",
                                     "System.CreatedDate": iso(1), "System.ChangedDate": iso(3), "Microsoft.VSTS.Common.ClosedDate": iso(3),
                                     "Microsoft.VSTS.Scheduling.StoryPoints": 3, "Microsoft.VSTS.Scheduling.DueDate": iso(20)}} for i in ids if i >= ID]


db, azure = Db(os.environ), FakeAzure()
cfg = load_config({"AZURE_DEVOPS_ORG": "o", "AZURE_DEVOPS_PAT": "p", "AZURE_DEVOPS_PROJECTS": "itest"})
MINE = {"pr_comment": f"pr_id >= {ID}", "pr_label": f"pr_id >= {ID}", "work_item_pr": f"pr_id >= {ID}", "work_item": f"id >= {ID}", "pr": f"pr_id >= {ID}", "job_run": "job = 'itest'"}
real_unwatched = []
STORE_ROWS = {**{t: f"pr_id >= {ID}" for t in ("pr_ready", "review_request", "review_job", "review_finding", "comment_grade")}, "ai_run": f"pr_id >= {ID}", "sent_message": "name LIKE 'itest-%%'", "watched_repo": "project = 'itest'",
              "hook_event": "event_id LIKE 'itest-%%'", "app_mark": "name = 'itest'", "person": "unique_name LIKE '%%@itest.invalid'"}


def sync(): return run_sync(azure, db, cfg, now=day(10), log=lambda m: None)
def count(table): return db.query(f"SELECT COUNT(*) AS c FROM {table} WHERE {MINE[table]}")[0]["c"]


try:
    for _ in range(2):  # the second run must change nothing
        s = sync()
        assert s.ok, s.errors
        assert {t: count(t) for t in MINE} == {"pr_comment": 1, "pr_label": 1, "work_item_pr": 1, "work_item": 2, "pr": 2, "job_run": 0}
    [pr] = db.query("SELECT * FROM pr WHERE pr_id = %s", (ID + 1,))
    assert (pr["title"], pr["status"], pr["files_changed"], pr["first_review_at"], pr["merged_at"]) == ("যোগ x", "MERGED", 4, day(1), day(3))
    [wi] = db.query("SELECT * FROM work_item WHERE id = %s", (ID + 10,))
    assert (wi["state_category"], wi["closed_at"], wi["points"], wi["due_date"]) == ("DONE", day(3), 3, day(20))

    db.query("INSERT INTO pr (pr_id, repo, project, status, created_at, synced_at) VALUES (%s, 'gone-repo', 'itest', 'OPEN', %s, %s)", (ID + 3, day(1), day(9)))
    data = db.load_check_data(s.run_at)
    assert [p["pr_id"] for p in data["prs"]] == [ID + 2], "only open PRs refreshed by this run"
    assert sorted(t["id"] for t in data["tickets"]) == [ID + 10, ID + 11] and data["links"] == []

    azure.linked = False
    sync()
    assert count("work_item_pr") == 0, "a removed link disappears"

    db.set_job_day("itest", "2026-12-09")
    db.set_job_day("itest", "2026-12-10")
    assert db.get_job_day("itest") == "2026-12-10" and db.get_job_day("itest-none") is None

    # --- the watcher's and the AI worker's SQL ---
    store, now = Store(db), day(10)
    def mine(rows, key="pr_id"): return [r[key] for r in rows if r[key] >= ID]
    for _ in range(2):  # a repeated delivery is ignored
        store.add_events([{"event_id": "itest-1", "kind": "pr", "ref_id": ID + 1}], now)
    [event] = [e for e in store.due_events(now) if e["event_id"] == "itest-1"]
    store.retry_event("itest-1", 1, now + timedelta(minutes=2), "x" * 900)
    assert not [e for e in store.due_events(now) if e["event_id"] == "itest-1"]
    assert [e["attempts"] for e in store.due_events(now + timedelta(minutes=2)) if e["event_id"] == "itest-1"] == [1]
    store.retry_event("itest-1", 8, None, "gave up")
    assert db.query("SELECT state FROM hook_event WHERE event_id = 'itest-1'")[0]["state"] == "FAILED"
    store.finish_event("itest-1", None)

    assert store.get_mark("itest") is None
    store.set_mark("itest", now); store.set_mark("itest", now)
    assert store.get_mark("itest") == now

    db.query("UPDATE pr SET is_draft = 0 WHERE pr_id = %s", (ID + 2,))
    assert ID + 2 in store.open_ready_prs(day(9)) and ID + 2 not in store.open_ready_prs(day(1))
    assert ID + 2 in store.missed_prs(day(10))
    store.add_ready([ID + 2], now, baseline=True)
    assert store.is_ready_known(ID + 2) and not store.is_ready_known(ID + 1) and ID + 2 not in store.missed_prs(day(10))

    assert sorted(set(store.active_people(day(1) - timedelta(days=1), "itest", "itest-repo"))) == ["It Alice", "It Bob"]
    assert "It Bob" in store.active_people(day(1) - timedelta(days=1)) and store.active_people(day(9), "itest", "itest-repo") == []
    assert store.emails()["It Bob"] == "it.bob@itest.invalid"
    db.query("INSERT INTO person VALUES ('other@itest.invalid', 'It Bob', %s)", (now,))
    db.query("INSERT INTO pr_comment (pr_id, thread_id, comment_id, author, created_at, body) VALUES (%s, 9, 9, 'SonarQube Bot', %s, 'x'), (%s, 9, 10, 'Greg Abbott', %s, 'x')", (ID + 1, day(1), ID + 1, day(1)))
    assert "It Bob" not in store.emails(), "two people with one name: no mention"
    store.add_asked(ID + 2, ["It Bob"], now)
    assert store.last_asked()["It Bob"] == now
    assert all({"assignee", "points"} <= set(t) for t in store.doing_tickets(day(1))) and ID + 11 in mine(store.changed_tickets(day(1)), "id")
    db.query("UPDATE work_item SET synced_at = %s WHERE id = %s", (datetime(2001, 1, 1, tzinfo=UTC), ID + 11))
    assert "It Gone" not in {t["assignee"] for t in store.doing_tickets(day(1))}

    assert [store.begin_send("itest-a", now) for _ in range(4)] == [True, True, True, False], "unknown outcome: three posts at most"
    assert store.begin_send("itest-b", now)
    store.end_send("itest-b", False, now)
    assert store.begin_send("itest-b", now)
    store.end_send("itest-b", True, now)
    assert not store.begin_send("itest-b", now)

    db.query("DELETE FROM pr_ready WHERE pr_id >= %s", (ID,))
    assert not store.is_watched("itest", "itest-repo")
    db.query("INSERT INTO pr (pr_id, repo, project, status, created_at, synced_at) VALUES (%s, 'itest-repo', 'itest', 'OPEN', %s, %s)", (ID + 4, day(10), day(10)))
    for r in db.query("SELECT DISTINCT project, repo FROM pr WHERE project <> 'itest' AND NOT EXISTS (SELECT 1 FROM watched_repo w WHERE w.project = pr.project AND w.repo = pr.repo)"):
        real_unwatched.append((r["project"], r["repo"]))
    if not real_unwatched:  # the call also covers real repositories, whose state must not change here
        store.watch_synced_repos(day(10), day(9), now)
        assert store.is_watched("itest", "itest-repo") and store.is_ready_known(ID + 2) and not store.is_ready_known(ID + 4)
    assert "It Alice" in store.known_names()

    run = store.add_run(ID + 1, now)
    before = store.reviews_started_since(day(9))
    store.end_run(run, 0, 0)
    assert store.reviews_started_since(day(9)) == before - 1, "a run that cost nothing does not count"
    store.end_run(run, 5, 1)
    assert store.reviews_started_since(day(9)) == before

    # A date long ago keeps claim_review on the test job even if real ones wait.
    old = datetime(2001, 1, 1, tzinfo=UTC)
    store.add_review_job(ID + 1, old); store.add_review_job(ID + 1, now)
    if not db.query("SELECT 1 FROM review_job WHERE state = 'RUNNING'"):
        job = store.claim_review(now, now - timedelta(minutes=10), old)
        assert (job["pr_id"], job["attempts"]) == (ID + 1, 1)
        store.finish_review(ID + 1, "NEW", now, note="again")
        again = db.query("SELECT state, attempts, note FROM review_job WHERE pr_id = %s", (ID + 1,))[0]
        assert (again["state"], again["attempts"], again["note"]) == ("NEW", 1, "again")
    found = [SimpleNamespace(path="a.py", line=n or None, severity="major", title="t" * 400, comment="যোগ") for n in range(2)]
    store.save_findings(ID + 1, found); store.save_findings(ID + 1, found)
    assert [(f["n"], f["line"], f["thread_id"], f["body"]) for f in store.findings(ID + 1)] == [(1, None, None, "যোগ"), (2, 1, None, "যোগ")]
    store.set_finding_thread(ID + 1, 2, 77)
    assert store.findings(ID + 1)[1]["thread_id"] == 77
    real_now = datetime.now(UTC)
    store.finish_review(ID + 1, "DONE", real_now - timedelta(days=2), summary="s", model="m", input_tokens=1, output_tokens=2)
    assert ID + 1 not in mine(store.reviews_to_post()), "an old review is not posted later"
    store.finish_review(ID + 1, "DONE", real_now, summary="s", model="m", input_tokens=1, output_tokens=2)
    assert ID + 1 in mine(store.reviews_to_post())
    store.set_posted(ID + 1, "POSTED", real_now)
    assert ID + 1 not in mine(store.reviews_to_post())

    waiting = [c for c in store.ungraded_comments(day(1) - timedelta(days=1), 100_000) if c["pr_id"] == ID + 1]
    assert sorted(c["author"] for c in waiting) == ["Greg Abbott", "It Bob"], "no bots"
    [ungraded] = [c for c in waiting if c["author"] == "It Bob"]
    assert (ungraded["author"], ungraded["pr_author"]) == ("It Bob", "It Alice")
    store.add_grades([{**{k: ungraded[k] for k in ("pr_id", "thread_id", "comment_id")}, "tier": "L1", "weight": 1, "tags": "style", "rationale": "r", "model": "m", "graded_at": now, "rejected": 0, "replies": ungraded["replies"]}])
    assert [c["author"] for c in store.ungraded_comments(day(1) - timedelta(days=1), 100_000) if c["pr_id"] == ID + 1] == ["Greg Abbott"]
    db.query("INSERT INTO pr_comment (pr_id, thread_id, comment_id, author, created_at, body) VALUES (%s, %s, %s, 'It Alice', %s, 'No, because')", (ID + 1, ungraded["thread_id"], ungraded["comment_id"] + 50, day(1)))
    again = [c for c in store.ungraded_comments(day(1) - timedelta(days=1), 100_000) if c["pr_id"] == ID + 1 and c["author"] == "It Bob"]
    assert [c["replies"] for c in again] == [ungraded["replies"] + 1], "a new reply can reject the comment, so it is graded again"
    assert "No, because" in [c["body"] for c in store.thread_comments(ID + 1)]
    store.apply_weights({"L1": 0.5})
    assert [float(r["weight"]) for r in db.query("SELECT weight FROM comment_grade WHERE pr_id >= %s", (ID,))] == [0.5]
    db.query("UPDATE comment_grade SET rejected = 1, weight = 0 WHERE pr_id >= %s", (ID,)); store.apply_weights({"L1": 0.5})
    assert [float(r["weight"]) for r in db.query("SELECT weight FROM comment_grade WHERE pr_id >= %s", (ID,))] == [0], "rejected stays without weight"
    print("integration OK")
finally:
    for table, where in {**MINE, **STORE_ROWS}.items():
        db.query(f"DELETE FROM {table} WHERE {where}")
