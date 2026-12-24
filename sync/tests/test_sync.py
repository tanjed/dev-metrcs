from dataclasses import replace
from datetime import UTC, datetime

from app.config import load_config
from app.mapping import state_config
from app.sync import run_sync

NOW = datetime(2026, 12, 10, tzinfo=UTC)
CFG = replace(load_config({"AZURE_DEVOPS_ORG": "Acme", "AZURE_DEVOPS_PAT": "p", "AZURE_DEVOPS_PROJECTS": "Core"}), concurrency=2)


def person(name):
    return {"displayName": name}


class FakeDb:
    fail_ticket_writes = 0

    def __init__(self):
        self.tables, self.replaced_for, self.doing = {}, None, []

    def init(self): pass

    def upsert(self, table, rows):
        if table == "work_item" and rows and self.fail_ticket_writes:
            self.fail_ticket_writes -= 1
            raise ConnectionError("lost connection")
        self.tables.setdefault(table, []).extend(rows)

    def replace_pr_links(self, pr_ids, links):
        self.replaced_for = pr_ids
        self.tables.setdefault("work_item_pr", []).extend(links)

    def doing_work_item_ids(self):
        return self.doing


class FakeAzure:
    fail_threads_for = None
    tickets = {42: {"System.State": "Done"}, 43: {}, 44: {"System.State": "Removed"}}
    queried = [42, 43, 44]
    links = {1: [42]}
    categories = {}
    old_doing = []

    def list_repos(self, project):
        return [{"id": "r1", "name": "orders-api"}, {"id": "r2", "name": "legacy"}]

    def list_pull_requests(self, project, repo, since):
        if repo["name"] != "orders-api":
            return []
        base = {"repository": {"name": "orders-api"}, "sourceRefName": "refs/heads/f/a", "targetRefName": "refs/heads/main"}
        return [{**base, "pullRequestId": 1, "title": "A", "status": "completed", "createdBy": person("Alice"), "creationDate": "2026-12-01T10:00:00Z", "closedDate": "2026-12-02T10:00:00Z"},
                {**base, "pullRequestId": 2, "title": "B", "status": "active", "isDraft": True, "createdBy": person("Bob"), "creationDate": "2026-12-05T10:00:00Z", "labels": [{"name": "x"}]}]

    def get_threads(self, project, repo_id, pr_id):
        if pr_id == self.fail_threads_for:
            raise RuntimeError("boom 503")
        def c(id, who, at): return {"id": id, "commentType": "text", "content": "rename", "author": person(who), "publishedDate": at}
        if pr_id == 1:
            return [{"id": 5, "comments": [c(1, "Carol", "2026-12-01T12:00:00Z"), c(2, "Alice", "2026-12-01T13:00:00Z")]}]
        def vote(who, at): return {"id": 6, "properties": {"CodeReviewThreadType": {"$value": "VoteUpdate"}}, "comments": [{**c(1, who, at), "commentType": "system"}]}
        return [vote("Bob", "2026-12-05T10:30:00Z"), vote("Carol", "2026-12-05T11:00:00Z")]

    def count_changed_files(self, project, repo_id, pr_id):
        return 7 if pr_id == 1 else 3

    def get_pr_work_item_ids(self, project, repo_id, pr_id):
        return self.links.get(pr_id, [])

    def get_state_categories(self, project):
        return self.categories.get(project, {})

    def query_old_doing_ids(self, project, since, types, doing_states):
        self.seen_states = doing_states
        return self.old_doing

    def query_work_item_ids(self, project, since, types):
        self.seen_types = types
        return self.queried

    def get_work_items(self, ids):  # like Azure, leaves out ids it cannot read
        return [{"id": i, "fields": {"System.TeamProject": "Core", "System.State": "Active", "System.WorkItemType": "Task", "System.CreatedDate": "2026-12-01T00:00:00Z",
                                     "System.ChangedDate": "2026-12-03T00:00:00Z", **self.tickets[i]}} for i in ids if i in self.tickets]


def sync(cfg=CFG, doing=(), fail_ticket_writes=0, **azure_attrs):
    azure, db = FakeAzure(), FakeDb()
    db.fail_ticket_writes = fail_ticket_writes
    for k, v in azure_attrs.items():
        setattr(azure, k, v)
    db.doing = list(doing)
    return run_sync(azure, db, cfg, now=NOW, log=lambda m: None), db.tables, db, azure


def linked99(ticket=None, **o):
    return sync(links={1: [99]}, queried=[], tickets={} if ticket is None else {99: ticket}, **o)


def broken(*_):
    raise RuntimeError("503")


def ids(tables, table="work_item", key="id"):
    return sorted(r[key] for r in tables.get(table, []))


def test_syncs_everything():
    s, t, db, azure = sync()
    assert s.ok and (s.prs, s.comments, s.work_items, s.run_at, s.repos_read, s.incomplete) == (2, 2, 2, NOW, 2, [])
    pr1, pr2 = sorted(t["pr"], key=lambda r: r["pr_id"])
    assert (pr1["files_changed"], pr1["status"], pr1["project"], pr1["synced_at"]) == (7, "MERGED", "Core", NOW)
    assert pr1["first_review_at"] == datetime(2026, 12, 1, 12, tzinfo=UTC)
    assert pr2["first_review_at"] == datetime(2026, 12, 5, 11, tzinfo=UTC)  # a vote counts; the author's own does not
    assert t["pr_label"] == [{"pr_id": 2, "label": "x"}]
    assert ids(t) == [42, 43]  # 44 is Removed
    assert t["work_item_pr"] == [{"work_item_id": 42, "pr_id": 1}]
    assert azure.seen_types == CFG.ticket_types


def test_repo_filter():
    s, *_ = sync(replace(CFG, repos=["legacy"]))
    assert s.ok and s.prs == 0


def test_run_at_is_cut_to_milliseconds_so_it_equals_the_stored_value():
    s = run_sync(FakeAzure(), FakeDb(), CFG, now=NOW.replace(microsecond=123987), log=lambda m: None)
    assert s.run_at.microsecond == 123000


def test_one_failing_pr_is_reported_and_its_links_are_kept():
    s, t, db, _ = sync(fail_threads_for=2)
    assert not s.ok and len(s.errors) == 1 and "PR 2" in s.errors[0] and "boom 503" in s.errors[0]
    assert ids(t, "pr", "pr_id") == [1] and db.replaced_for == [1]


def test_ticket_query_failure_still_syncs_prs():
    s, *_ = sync(query_work_item_ids=broken)
    assert not s.ok and "work items of Core" in s.errors[0] and s.prs == 2


def test_category_lookup_failure_falls_back_to_names():
    s, t, *_ = sync(get_state_categories=broken)
    assert s.ok and {r["id"]: r["state_category"] for r in t["work_item"]} == {42: "DONE", 43: "DOING"}


def test_linked_ticket_outside_the_query_is_fetched():
    s, t, *_ = linked99({})
    assert [(r["id"], r["synced_at"]) for r in t["work_item"]] == [(99, NOW)] and s.unreadable_tickets == []


def test_linked_epic_is_not_stored_and_not_unreadable():
    s, t, *_ = linked99({"System.WorkItemType": "Epic"})
    assert ids(t) == [] and s.unreadable_tickets == []


def test_omitted_linked_ticket_is_unreadable():
    s, *_ = linked99()
    assert s.ok and s.unreadable_tickets == [99]


def test_failed_linked_fetch_marks_tickets_unreadable():
    s, *_ = linked99(get_work_items=lambda ids: broken() if ids else [])
    assert not s.ok and s.unreadable_tickets == [99]


def test_linked_ticket_keeps_its_own_project_and_categories():
    _, t, *_ = linked99({"System.TeamProject": "Other", "System.State": "Cooking"}, categories={"Other": {"task|cooking": "InProgress"}})
    [row] = t["work_item"]
    assert (row["project"], row["state_category"]) == ("Other", "DOING") and "/Acme/Other/" in row["url"]


def test_in_progress_ticket_outside_the_query_is_refreshed():
    s, t, *_ = sync(links={}, queried=[], tickets={70: {}}, doing=[70, 71])
    assert ids(t) == [70] and s.unreadable_tickets == []


def test_whole_parts_that_could_not_be_read_are_named():
    s, *_ = sync(list_repos=broken, tickets={70: {}}, queried=[70])
    assert (s.incomplete, s.repos_read) == (["repositories of Core"], 0)
    s, *_ = sync(list_pull_requests=broken)
    assert (s.incomplete, s.repos_read) == (["PRs of Core/orders-api", "PRs of Core/legacy"], 0)
    s, *_ = sync(query_work_item_ids=broken)
    assert (s.incomplete, s.repos_read) == (["tickets of Core"], 2)
    s, *_ = sync(fail_threads_for=2)
    assert s.incomplete == [] and len(s.errors) == 1  # one PR is an item, not a part


def test_configured_repo_that_does_not_exist_is_reported():
    s, *_ = sync(replace(CFG, repos=["legacy", "oders-api"]))
    assert s.incomplete == ["repository oders-api (AZURE_DEVOPS_REPOS)"] and "oders-api" in s.errors[0]


def test_a_ticket_that_cannot_be_stored_is_unreadable_not_missing():
    bad_date = {"Microsoft.VSTS.Scheduling.DueDate": "end of Q4"}
    s, t, *_ = sync(tickets={42: bad_date, 43: {}})
    assert ids(t) == [43] and s.unreadable_tickets == [42]  # the other ticket survives
    assert len(s.errors) == 1 and "ticket 42" in s.errors[0]


def test_a_failed_ticket_write_is_repaired_or_reported():
    s, t, *_ = sync(fail_ticket_writes=1)
    assert ids(t) == [42] and s.unreadable_tickets == []  # the linked one is fetched again
    s, *_ = sync(fail_ticket_writes=2)
    assert s.unreadable_tickets == [42]


def test_forgotten_in_progress_tickets_are_counted_but_not_stored():
    s, t, *_ = sync(old_doing=[500, 501])
    assert s.old_doing_tickets == [500, 501] and ids(t) == [42, 43]


def test_states_that_count_as_in_progress():
    cats = {"Core": {"task|cooking": "InProgress", "task|new": "Proposed", "epic|dreaming": "InProgress"}}
    assert sync(categories=cats)[3].seen_states == ["cooking"]
    assert "active" in sync()[3].seen_states  # no categories: the name lists
    own = replace(CFG, states=state_config({"DOING_STATES": "Building"}))
    assert sync(own, categories=cats)[3].seen_states == ["building"]


def test_people_are_stored_with_their_address_for_teams_mentions():
    class Azure(FakeAzure):
        def list_pull_requests(self, project, repo, since):
            prs = super().list_pull_requests(project, repo, since)
            for p in prs:
                p["createdBy"] = {**p["createdBy"], "uniqueName": "Alice@Acme.com" if p["pullRequestId"] == 1 else "vstfs:///Framework/x"}
            return prs
    db = FakeDb()
    run_sync(Azure(), db, CFG, now=NOW, log=lambda m: None)
    assert db.tables["person"] == [{"unique_name": "alice@acme.com", "name": "Alice", "seen_at": NOW}]
