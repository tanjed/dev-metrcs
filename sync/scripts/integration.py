"""Integration check against the real MySQL (no Azure needed). Run from the repository root:
docker compose run --rm --no-deps -v "$PWD/sync/scripts:/app/scripts:ro" azure-sync python scripts/integration.py
"""
import os
from datetime import UTC, datetime

from app.config import load_config
from app.db import Db
from app.sync import run_sync

ID = 9_000_000  # far above real Azure ids; removed at the end


def day(n): return datetime(2026, 12, n, 10, tzinfo=UTC)
def iso(n): return day(n).isoformat()
def person(name): return {"displayName": name}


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
    print("integration OK")
finally:
    for table, where in MINE.items():
        db.query(f"DELETE FROM {table} WHERE {where}")
