from datetime import UTC, datetime, timedelta

from app.azure import AzureError
from app.mapping import AI_FOOTER, map_comments
from app.posting import Poster
from tests.test_watcher import raw_pr

NOW = datetime(2026, 12, 24, 5, tzinfo=UTC)


def row(n, **o): return {"pr_id": 5, "n": n, "path": "a.py", "line": 3, "severity": "major", "title": f"T{n}", "body": "why", "thread_id": None, **o}


class FakeStore:
    def __init__(self, *rows): self.rows, self.state = {r["n"]: r for r in rows}, "DONE"
    def reviews_to_post(self): return [{"pr_id": 5, "summary": "One bug."}] if self.state == "DONE" else []
    def findings(self, pr_id): return list(self.rows.values())
    def set_finding_thread(self, pr_id, n, thread_id): self.rows[n]["thread_id"] = thread_id
    def set_posted(self, pr_id, state, now): self.state = state


class FakeAzure:
    def __init__(self, **pr): self.pr, self.threads, self.fail_after = raw_pr(5, **pr), [], 99
    def close(self): pass
    def get_pull_request(self, id): return self.pr
    def get_threads(self, project, repo_id, pr_id): return self.threads
    def create_thread(self, project, repo_id, pr_id, content, path=None, line=None, closed=False):
        if len(self.threads) >= self.fail_after: raise AzureError("HTTP 503", 503)
        self.threads.append({"id": len(self.threads) + 1, "path": path, "line": line, "closed": closed,
                             "comments": [{"id": 1, "commentType": "text", "content": content, "author": {"displayName": "Rahim"}, "publishedDate": "2026-12-24T05:00:00Z"}]})
        return len(self.threads)


def poster(store, azure):
    p = Poster(azure=lambda: azure, store=store, now=lambda: p.at, log=lambda m: None)
    p.at = NOW
    return p


def test_findings_go_on_their_lines_and_the_summary_is_a_closed_thread():
    store, azure = FakeStore(row(1), row(2, line=None)), FakeAzure()
    p = poster(store, azure); p.tick(); p.tick()
    assert [(t["path"], t["line"], t["closed"]) for t in azure.threads] == [("a.py", 3, False), ("a.py", None, False), (None, None, True)]
    assert "T1" in azure.threads[0]["comments"][0]["content"] and "2 comments" in azure.threads[2]["comments"][0]["content"]
    assert store.state == "POSTED"


def test_ai_comments_never_count_as_somebodys_review():
    store, azure = FakeStore(row(1)), FakeAzure()
    poster(store, azure).tick()
    assert map_comments(5, azure.threads) == []
    human = {"id": 9, "comments": [{"id": 1, "commentType": "text", "content": "> " + AI_FOOTER + "\nI disagree", "author": {"displayName": "K"}, "publishedDate": "2026-12-24T05:00:00Z"}]}
    assert len(map_comments(5, [human])) == 1


def test_continues_after_a_failure_without_posting_twice():
    store, azure = FakeStore(row(1), row(2)), FakeAzure()
    azure.fail_after = 1
    p = poster(store, azure); p.tick()
    store.rows[1]["thread_id"] = None  # as if we crashed before noting it down
    azure.fail_after = 99
    p.tick(); assert len(azure.threads) == 1  # waits before trying again
    p.at += timedelta(minutes=6); p.tick()
    assert len(azure.threads) == 3 and store.state == "POSTED"


def test_nothing_is_posted_on_a_closed_pr():
    store, azure = FakeStore(row(1)), FakeAzure(status="completed")
    poster(store, azure).tick()
    assert azure.threads == [] and store.state == "SKIPPED"


def test_a_finding_azure_rejects_does_not_block_the_rest():
    store, azure = FakeStore(row(1, line=999), row(2, path="odd")), FakeAzure()
    real = azure.create_thread
    def picky(project, repo, pr_id, content, path=None, line=None, closed=False):
        if line == 999 or path == "odd": raise AzureError("HTTP 400", 400)
        return real(project, repo, pr_id, content, path, line, closed)
    azure.create_thread = picky
    poster(store, azure).tick()
    assert [(t["path"], t["line"]) for t in azure.threads] == [("a.py", None), (None, None)] and store.state == "POSTED"
    assert "1 comment on" in azure.threads[1]["comments"][0]["content"]


def test_links_and_pictures_from_the_ai_are_not_posted():
    from app.posting import finding_text
    text = finding_text(row(1, body="see [here](https://evil/x) ![p](http://evil/y.png) and `a[i](x)` <img src=x>"))
    assert "evil" not in text and "<img" not in text and "a[i](x)" in text
