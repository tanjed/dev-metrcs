from datetime import datetime

from app.mapping import classify_state, first_review_at, map_comments, map_pr, map_work_item, parse_date, review_votes, state_config

CFG = state_config({})
S = "Microsoft.VSTS.Scheduling."
C = "Microsoft.VSTS.Common."


def utc(s):
    return datetime.fromisoformat(s + "+00:00")


def raw_pr(**o):
    return {"pullRequestId": 7, "title": "Add x", "status": "completed", "isDraft": False, "createdBy": {"displayName": "Alice Rahman"},
            "repository": {"name": "my repo"}, "sourceRefName": "refs/heads/feature/x", "targetRefName": "refs/heads/main",
            "creationDate": "2026-12-01T10:00:00Z", "closedDate": "2026-12-03T12:30:00Z", "labels": [{"name": "rollback"}], **o}


def wi(id=1, **fields):
    return {"id": id, "fields": {"System.State": "Active", "System.WorkItemType": "Task", "System.CreatedDate": "2026-12-01T00:00:00Z",
                                 "System.ChangedDate": "2026-12-02T00:00:00Z", **fields}}


def ticket(fields=None, categories=None, org="Acme", due="Microsoft.VSTS.Scheduling.DueDate", cfg=CFG):
    return map_work_item(wi(**(fields or {})), "Core Team", cfg, categories, org, due)


def test_parse_date_accepts_azure_seven_digit_fractions():
    assert parse_date("2026-12-01T10:00:00.1234567Z") == utc("2026-12-01T10:00:00.123456")
    assert parse_date(None) is None


def test_map_pr():
    pr, labels = map_pr(raw_pr(), "Core Team", "Acme", files_changed=12)
    assert (pr["pr_id"], pr["status"], pr["source_branch"], pr["target_branch"]) == (7, "MERGED", "feature/x", "main")
    assert (pr["author"], pr["files_changed"], pr["project"], pr["repo"], pr["is_draft"]) == ("Alice Rahman", 12, "Core Team", "my repo", 0)
    assert pr["merged_at"] == pr["closed_at"] == utc("2026-12-03T12:30:00")
    assert pr["url"] == "https://dev.azure.com/Acme/Core%20Team/_git/my%20repo/pullrequest/7"
    assert labels == [{"pr_id": 7, "label": "rollback"}]


def test_map_pr_open_and_abandoned():
    pr, _ = map_pr(raw_pr(status="active", isDraft=True), "P", "o")
    assert (pr["status"], pr["is_draft"], pr["merged_at"], pr["closed_at"]) == ("OPEN", 1, None, None)
    pr, _ = map_pr(raw_pr(status="abandoned"), "P", "o")
    assert (pr["status"], pr["merged_at"], pr["closed_at"]) == ("CLOSED", None, utc("2026-12-03T12:30:00"))


def comment(id, content="hi", who="Bob", at="2026-12-01T11:00:00Z", **o):
    return {"id": id, "commentType": "text", "content": content, "author": {"displayName": who}, "publishedDate": at, **o}


def test_map_comments_skips_system_deleted_and_empty():
    rows = map_comments(7, [
        {"id": 10, "comments": [comment(1, "please rename"), comment(2, commentType="system"), comment(3, isDeleted=True), comment(4, "   "), comment(5, commentType="codeChange")]},
        {"id": 11, "isDeleted": True, "comments": [comment(1)]}])
    assert [r["comment_id"] for r in rows] == [1, 5]
    assert rows[0] == {"pr_id": 7, "thread_id": 10, "comment_id": 1, "author": "Bob", "created_at": utc("2026-12-01T11:00:00"), "body": "please rename"}


def test_first_review_ignores_the_author():
    def e(who, hour):
        return {"author": who, "created_at": utc(f"2026-12-01T{hour}:00:00")}
    assert first_review_at("alice", [e("Alice", 10), e("Bob", 12), e("Carol", 11)]) == utc("2026-12-01T11:00:00")
    assert first_review_at("Alice", [e("Alice", 10)]) is None


def test_review_votes():
    def vote(kind, who="Bob", **o):
        return {"id": 1, "properties": {"CodeReviewThreadType": kind}, "comments": [comment(1, who=who, commentType="system")], **o}
    rows = review_votes([vote({"$type": "System.String", "$value": "VoteUpdate"}), vote("VoteUpdate", "Carol"), vote({"$value": "PolicyStatusUpdate"}),
                         {"id": 4, "comments": [comment(1)]}, {"id": 5, "properties": None, "comments": []}, vote("VoteUpdate", isDeleted=True)])
    assert [r["author"] for r in rows] == ["Bob", "Carol"]
    assert review_votes(None) == []


def test_classify_state_by_name():
    for state, want in {"Done": "DONE", "closed": "DONE", "Active": "DOING", "In Progress": "DOING", "New": "TODO", "Mystery": "TODO", "Removed": None}.items():
        assert classify_state(state, CFG) == want
    custom = state_config({"DONE_STATES": "Shipped", "DOING_STATES": "Building"})
    assert (classify_state("Shipped", custom), classify_state("Done", custom)) == ("DONE", "TODO")


def test_classify_state_prefers_azure_category_unless_overridden():
    for state, category, want in [("Approved", "Proposed", "TODO"), ("Committed", "InProgress", "DOING"), ("Done", "Completed", "DONE"),
                                  ("Resolved", "Resolved", "DONE"), ("Removed", "Removed", None)]:
        assert classify_state(state, CFG, category) == want
    assert classify_state("Approved", state_config({"DONE_STATES": "Approved"}), "Proposed") == "DONE"


def test_map_work_item():
    r = ticket({"System.WorkItemType": "User Story", "System.Title": "Login", "System.State": "Done", "System.AssignedTo": {"displayName": "Alice Rahman"},
                C + "ActivatedDate": "2026-11-25T08:00:00Z", C + "ClosedDate": "2026-12-02T09:00:00Z", S + "StoryPoints": 5, "System.IterationPath": "Core\\S12"})
    assert (r["id"], r["type"], r["title"], r["assignee"], r["state_category"], r["points"], r["iteration"]) == (1, "User Story", "Login", "Alice Rahman", "DONE", 5, "Core\\S12")
    assert (r["activated_at"], r["closed_at"]) == (utc("2026-11-25T08:00:00"), utc("2026-12-02T09:00:00"))
    assert r["url"] == "https://dev.azure.com/Acme/Core%20Team/_workitems/edit/1"


def test_closed_date_fallbacks_and_removed():
    assert ticket({"System.State": "Done", C + "ResolvedDate": "2026-12-04T00:00:00Z"})["closed_at"] == utc("2026-12-04T00:00:00")
    assert ticket({"System.State": "Done"})["closed_at"] == utc("2026-12-02T00:00:00")
    assert ticket()["closed_at"] is None and ticket()["assignee"] is None
    assert ticket({"System.State": "Removed"}) is None


def test_category_is_looked_up_per_type_and_state():
    cats = {"bug|approved": "Proposed", "task|in review": "InProgress"}
    assert ticket({"System.State": "In Review"}, cats)["state_category"] == "DOING"
    assert ticket({"System.State": "Approved", "System.WorkItemType": "Bug"}, cats)["state_category"] == "TODO"


def test_due_date_and_first_available_points_field():
    assert ticket({S + "DueDate": "2026-12-30T00:00:00Z"})["due_date"] == utc("2026-12-30T00:00:00")
    assert ticket()["due_date"] is None and ticket()["points"] is None
    assert ticket({S + "TargetDate": "2026-12-31T00:00:00Z"}, due=S + "TargetDate")["due_date"] == utc("2026-12-31T00:00:00")
    assert ticket({S + "Effort": 8})["points"] == 8
    assert ticket({S + "Size": 2})["points"] == 2
    assert ticket({S + "StoryPoints": 0, S + "Effort": 8})["points"] == 0


def test_a_bot_is_not_a_first_review():
    from datetime import UTC, datetime
    from app.mapping import first_review_at
    def at(h): return datetime(2026, 12, 1, h, tzinfo=UTC)
    assert first_review_at("Ann", [{"author": "SonarQube Bot", "created_at": at(1)}, {"author": "Bo", "created_at": at(2)}]) == at(2)
