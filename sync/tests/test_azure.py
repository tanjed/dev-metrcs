import json
from datetime import UTC, datetime

import httpx
import pytest

from app.azure import Azure, AzureError


def client(handler, **o):
    return Azure("Acme", "pat123", transport=httpx.MockTransport(handler), sleep=lambda s: None, **o)


def ok(value):
    return httpx.Response(200, json={"value": value})


def test_bad_pat_is_explained_without_leaking_it():
    # Azure answers a bad PAT with 401, or with a sign-in page (203 or a redirect)
    for r in (httpx.Response(401), httpx.Response(203, html="<html>"), httpx.Response(302, headers={"location": "https://login"})):
        with pytest.raises(AzureError) as e:
            client(lambda req: r).list_repos("P")
        assert "AZURE_DEVOPS_PAT" in str(e.value) and "Acme" in str(e.value) and "pat123" not in str(e.value)


def test_retries_transient_errors_only():
    seen = []

    def flaky(req):
        seen.append(req)
        if len(seen) == 1:
            raise httpx.ConnectError("reset")
        return httpx.Response(503) if len(seen) == 2 else ok([{"id": "1", "name": "a"}, {"id": "2", "name": "b", "isDisabled": True}])
    assert client(flaky).list_repos("P") == [{"id": "1", "name": "a"}]
    calls = []
    with pytest.raises(AzureError, match="404"):
        client(lambda req: calls.append(1) or httpx.Response(404, json={"message": "no repo"})).list_repos("P")
    assert len(calls) == 1


def test_pull_requests_open_plus_created_or_closed_since_paged_and_deduplicated():
    seen = []

    def handler(req):
        q = req.url.params
        seen.append((q["searchCriteria.status"], q.get("searchCriteria.queryTimeRangeType"), q.get("searchCriteria.minTime"), q["$skip"]))
        if q["searchCriteria.status"] == "active":
            return ok([{"pullRequestId": i} for i in range(100)] if q["$skip"] == "0" else [{"pullRequestId": 100}])
        return ok([{"pullRequestId": 5}, {"pullRequestId": 200}])
    prs = client(handler).list_pull_requests("My Proj", {"id": "r", "name": "r"}, datetime(2026, 12, 1, tzinfo=UTC))
    assert sorted(p["pullRequestId"] for p in prs) == [*range(101), 200]
    assert ("active", None, None, "100") in seen
    assert {(s, t, m) for s, t, m, _ in seen if s == "all"} == {("all", "created", "2026-12-01T00:00:00Z"), ("all", "closed", "2026-12-01T00:00:00Z")}


def test_changed_files_counts_distinct_paths_of_the_last_iteration():
    def handler(req):
        if req.url.path.endswith("/iterations"):
            return ok([{"id": 1}, {"id": 3}, {"id": 2}])
        assert "/iterations/3/changes" in req.url.path
        first = req.url.params["$skip"] == "0"
        return httpx.Response(200, json={"changeEntries": [{"item": {"path": "/a"}}, {"item": {"path": "/b"}}] if first else [{"item": {"path": "/b"}}, {"changeTrackingId": 9}],
                                         "nextSkip": 2 if first else 0})
    assert client(handler).count_changed_files("P", "r", 1) == 3
    assert client(lambda req: ok([])).count_changed_files("P", "r", 1) == 0


def test_work_items_in_batches_with_existing_fields_and_unreadable_ones_left_out():
    batches = []

    def handler(req):
        if req.url.path.endswith("/fields"):
            return ok([{"referenceName": "System.Id"}, {"referenceName": "Microsoft.VSTS.Scheduling.DueDate"}])
        ids = [int(i) for i in req.url.params["ids"].split(",")]
        batches.append(len(ids))
        assert req.url.params["errorPolicy"].lower() == "omit"
        assert req.url.params["fields"] == "System.Id,Microsoft.VSTS.Scheduling.DueDate"
        return ok([None if i == 7 else {"id": i, "fields": {}} for i in ids])
    items = client(handler).get_work_items(list(range(250)))
    assert batches == [200, 50] and len(items) == 249
    assert client(lambda req: pytest.fail("no call expected")).get_work_items([]) == []


def test_unknown_due_date_field_warns():
    logs = []
    c = client(lambda req: ok([{"referenceName": "System.Id"}]), due_date_field="Custom.Due", log=logs.append)
    c.get_work_items([1])
    assert "Custom.Due" in logs[0]


def test_ticket_query_escapes_names():
    def handler(req):
        q = json.loads(req.content)["query"]
        assert "[System.TeamProject] = 'It''s'" in q and "IN ('Bug', 'User Story')" in q and "[System.ChangedDate] >= '2026-12-01'" in q
        return httpx.Response(200, json={"workItems": [{"id": 4}]})
    assert client(handler).query_work_item_ids("It's", datetime(2026, 12, 1, 9, tzinfo=UTC), ["Bug", "User Story"]) == [4]


def test_old_in_progress_query():
    def handler(req):
        q = json.loads(req.content)["query"]
        assert "[System.ChangedDate] < '2026-12-01'" in q and "[System.State] IN ('active', 'in review')" in q and "IN ('Bug')" in q
        return httpx.Response(200, json={"workItems": [{"id": 9}]})
    assert client(handler).query_old_doing_ids("P", datetime(2026, 12, 1, 9, tzinfo=UTC), ["Bug"], ["active", "in review"]) == [9]


def test_state_categories_and_linked_ids():
    types = [{"name": "Bug", "states": [{"name": "Approved", "category": "Proposed"}]}, {"name": "X"}]
    assert client(lambda req: ok(types)).get_state_categories("P") == {"bug|approved": "Proposed"}
    assert client(lambda req: ok([{"id": "42"}])).get_pr_work_item_ids("P", "r", 1) == [42]


def test_errors_carry_the_http_status():
    with pytest.raises(AzureError) as e:
        client(lambda req: httpx.Response(404, json={})).get_pull_request(5)
    assert e.value.status == 404


def test_pull_request_by_id_and_ticket_comments_newest_first():
    def handler(req):
        if "/pullrequests/5" in req.url.path:
            return httpx.Response(200, json={"pullRequestId": 5})
        assert req.url.path == "/Acme/My Proj/_apis/wit/workItems/7/comments"
        assert (req.url.params["api-version"], req.url.params["order"]) == ("7.1-preview.4", "desc")
        return httpx.Response(200, json={"comments": [{"id": 2}, {"id": 1, "isDeleted": True}]})
    assert client(handler).get_pull_request(5) == {"pullRequestId": 5}
    assert client(handler).get_ticket_comments("My Proj", 7) == [{"id": 2}]


def test_create_thread_on_a_line_on_a_file_and_general():
    sent = []

    def handler(req):
        assert req.method == "POST" and req.url.path == "/Acme/P/_apis/git/repositories/r/pullRequests/5/threads"
        sent.append(json.loads(req.content))
        return httpx.Response(200, json={"id": 77})
    c = client(handler)
    assert c.create_thread("P", "r", 5, "hello", "src/a.py", 3) == 77
    c.create_thread("P", "r", 5, "hello", "src/a.py")
    c.create_thread("P", "r", 5, "done", closed=True)
    assert sent[0]["threadContext"] == {"filePath": "/src/a.py", "rightFileStart": {"line": 3, "offset": 1}, "rightFileEnd": {"line": 3, "offset": 1}}
    assert sent[0]["status"] == 1 and sent[0]["comments"] == [{"parentCommentId": 0, "content": "hello", "commentType": 1}]
    assert sent[1]["threadContext"] == {"filePath": "/src/a.py"}
    assert "threadContext" not in sent[2] and sent[2]["status"] == 4


def test_a_failed_comment_is_not_sent_again_right_away():
    calls = []
    with pytest.raises(AzureError):
        client(lambda req: calls.append(1) or httpx.Response(503)).create_thread("P", "r", 5, "hello")
    assert len(calls) == 1  # it may have arrived; the poster looks before trying again


def test_a_refused_write_token_is_named():
    with pytest.raises(AzureError, match="AZURE_DEVOPS_WRITE_PAT"):
        client(lambda req: httpx.Response(401), token_name="AZURE_DEVOPS_WRITE_PAT").create_thread("P", "r", 5, "x")
