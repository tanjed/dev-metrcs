from fastapi.testclient import TestClient

from app.main import create_app
from app.sync import SyncResult
from tests.test_daily import dhaka


class FakeDaily:
    def __init__(self): self.calls = []
    def tick(self): self.calls.append("tick"); return {"ok": True, "skipped": True}
    def run(self, dry_run=False): self.calls.append(("run", dry_run)); return {"ok": not dry_run}


def test_routes():
    daily = FakeDaily()
    c = TestClient(create_app(sync=lambda: SyncResult(run_at=dhaka("08:00"), prs=3), daily=daily))  # no "with": the background loop stays off
    assert c.get("/health").json() == {"ok": True}
    r = c.post("/sync").json()
    assert r["ok"] is True and r["prs"] == 3 and r["errors"] == []
    assert c.post("/check").status_code == 200
    assert c.post("/check?dry_run=1").status_code == 500  # a failed run is a 500
    assert c.post("/check?due_only=1").json()["skipped"] is True
    assert daily.calls == [("run", False), ("run", True), "tick"]


def test_crashed_sync_is_a_500_with_the_reason():
    def boom(): raise ValueError("AZURE_DEVOPS_PAT is not set")
    r = TestClient(create_app(sync=boom, daily=FakeDaily())).post("/sync")
    assert r.status_code == 500 and r.json() == {"ok": False, "errors": ["AZURE_DEVOPS_PAT is not set"]}


def test_background_jobs_run_on_their_own_and_stop_with_the_app():
    import threading
    ran = threading.Event()
    with TestClient(create_app(sync=None, daily=FakeDaily(), jobs=[(ran.set, 60)])):
        assert ran.wait(2)


def test_the_service_starts_with_every_new_setting_empty(monkeypatch):
    from app.main import build
    for key in ("TEAMS_PR_WEBHOOK_URL", "TEAMS_COMMENT_WEBHOOK_URL", "AI_REVIEW", "AI_REVIEW_POST", "AZURE_DEVOPS_WRITE_PAT", "REVIEWERS_PER_PR", "COMMENT_TICKETS"):
        monkeypatch.setenv(key, "")
    assert build().title
