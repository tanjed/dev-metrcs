import pytest
from fastapi.testclient import TestClient

from app.hooks import MAX_BODY, create_hooks, parse_event

PR = {"id": "e-1", "eventType": "git.pullrequest.updated", "resource": {"pullRequestId": 42, "repository": {"id": "r"}}}
COMMENT = {"id": "e-2", "eventType": "workitem.commented", "resource": {"id": 7, "rev": 4, "fields": {"System.History": "hi"}}}


def app(secret="s3cret", store=None):
    saved = []
    return TestClient(create_hooks(secret, store or saved.append)), saved


def test_only_the_ids_are_kept():
    assert parse_event(PR) == {"event_id": "e-1", "kind": "pr", "ref_id": 42}
    assert parse_event({**PR, "eventType": "git.pullrequest.created"})["kind"] == "pr"
    assert parse_event(COMMENT) == {"event_id": "e-2", "kind": "comment", "ref_id": 7}


@pytest.mark.parametrize("body", [{}, [], "x", {**PR, "eventType": "build.complete"}, {**PR, "resource": None}, {**PR, "resource": {"pullRequestId": "42; DROP"}},
                                  {**PR, "resource": {"pullRequestId": True}}, {**PR, "resource": {"pullRequestId": -1}}, {**PR, "id": None}, {**PR, "id": "x" * 101}])
def test_anything_else_is_not_an_event(body):
    assert parse_event(body) is None


def test_stores_an_event_sent_with_the_secret():
    c, saved = app()
    r = c.post("/hooks/azure", json=PR, auth=("azure", "s3cret"))
    assert r.status_code == 200 and saved == [{"event_id": "e-1", "kind": "pr", "ref_id": 42}]


def test_wrong_or_missing_secret_stores_nothing():
    c, saved = app()
    assert c.post("/hooks/azure", json=PR).status_code == 401
    assert c.post("/hooks/azure", json=PR, auth=("azure", "nope")).status_code == 401
    assert c.post("/hooks/azure", json=PR, headers={"Authorization": "Basic %%%"}).status_code == 401
    assert c.post("/hooks/azure", json=PR, auth=("azure", "sécret")).status_code == 401
    assert saved == []


def test_without_a_configured_secret_everything_is_refused():
    c, saved = app(secret="")
    assert c.post("/hooks/azure", json=PR, auth=("azure", "")).status_code == 503 and saved == []


def test_unknown_events_are_accepted_so_azure_does_not_disable_the_subscription():
    c, saved = app()
    for body in ({"id": "t", "eventType": "build.complete", "resource": {}}, None):
        assert c.post("/hooks/azure", json=body, auth=("azure", "s3cret")).status_code == 200
    assert c.post("/hooks/azure", content=b"not json", auth=("azure", "s3cret")).status_code == 200
    assert saved == []


def test_a_storage_failure_asks_azure_to_retry_without_details():
    def broken(event): raise RuntimeError("password=hunter2")
    c, _ = app(store=broken)
    r = c.post("/hooks/azure", json=PR, auth=("azure", "s3cret"))
    assert r.status_code == 503 and "hunter2" not in r.text


def test_too_large_a_body_is_refused():
    c, saved = app()
    assert c.post("/hooks/azure", content=b"x" * (MAX_BODY + 1), auth=("azure", "s3cret")).status_code == 413
    def chunks():
        for _ in range(MAX_BODY // 65536 + 2):
            yield b"x" * 65536
    assert c.post("/hooks/azure", content=chunks(), auth=("azure", "s3cret")).status_code == 413 and saved == []


def test_nothing_else_is_served():
    c, _ = app()
    assert c.get("/health").json() == {"ok": True}
    for path in ("/sync", "/check", "/docs", "/openapi.json"):
        assert c.post(path).status_code == 404 and c.get(path).status_code == 404
