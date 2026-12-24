import json
from datetime import UTC, datetime, timedelta

from app.azure import AzureError
from app.config import load_config, load_watch_config
from app.sync import SyncResult
from app.watcher import Watcher

NOW = datetime(2026, 12, 24, 5, tzinfo=UTC)
CFG = load_config({"AZURE_DEVOPS_ORG": "Acme", "AZURE_DEVOPS_PAT": "p", "AZURE_DEVOPS_PROJECTS": "Core"})
PR_URL, COMMENT_URL = "https://teams/pr", "https://teams/comment"


def who(name): return {"displayName": name, "uniqueName": f"{name.lower()}@acme.com"}


def raw_pr(id, **o):
    return {"pullRequestId": id, "title": "Fix rounding", "status": "active", "isDraft": False, "createdBy": who("Rahim"), "creationDate": "2026-12-24T04:00:00Z",
            "sourceRefName": "refs/heads/f", "targetRefName": "refs/heads/main", "repository": {"id": "r1", "name": "shop", "project": {"name": "Core"}}, **o}


def ticket(id, assignee, points=None, state="Active", **o):
    return {"id": id, "fields": {"System.TeamProject": "Core", "System.WorkItemType": "Task", "System.Title": f"T{id}", "System.State": state, "System.Tags": "api; urgent",
                                 "System.AssignedTo": who(assignee), "System.ChangedDate": "2026-12-20T00:00:00Z", "Microsoft.VSTS.Scheduling.StoryPoints": points, **o}}


def comment(id, text="<div>please check</div>", at="2026-12-24T04:30:00Z", by="Karim"):
    return {"id": id, "text": text, "createdBy": who(by), "createdDate": at}


class FakeAzure:
    def __init__(self): self.prs, self.tickets, self.comments, self.down = {}, {}, {}, False
    def close(self): pass
    def _up(self):
        if self.down: raise AzureError("HTTP 503 for x after 4 tries", 503)
    def get_pull_request(self, id):
        self._up()
        if id not in self.prs: raise AzureError("HTTP 404 for x", 404)
        return self.prs[id]
    def get_state_categories(self, project): return {}
    def query_work_item_ids(self, project, since, types): self._up(); return list(self.tickets)
    def get_work_items(self, ids): self._up(); return [self.tickets[i] for i in ids if i in self.tickets]
    def get_ticket_comments(self, project, id): self._up(); return self.comments.get(id, [])


class MemoryStore:
    """Same behaviour as Store; the SQL itself is covered by scripts/integration.py."""
    def __init__(self):
        self.events, self.ready, self.marks, self.sent, self.asked, self.jobs = {}, set(), {}, set(), [], []
        self.in_repo, self.everyone, self.open_ready, self.unseen, self.fresh_tickets = ["Karim", "Sadia", "Rahim"], ["Karim", "Sadia", "Rahim", "Mitu"], [], [], []
        self.missed_calls, self.repos, self.sending, self.read_only = 0, {("Core", "shop")}, {}, False
    def init(self): pass
    def add_events(self, events, now):
        for e in events: self.events.setdefault(e["event_id"], {**e, "attempts": 0, "next_try_at": now, "state": "NEW"})
    def due_events(self, now): return [dict(e) for e in self.events.values() if e["state"] == "NEW" and e["next_try_at"] <= now]
    def finish_event(self, id, note=None): self.events[id].update(state="DONE", note=note)
    def retry_event(self, id, attempts, at, error): self.events[id].update(attempts=attempts, next_try_at=at, error=error, state="FAILED" if at is None else "NEW")
    def get_mark(self, name): return self.marks.get(name)
    def set_mark(self, name, at): self.marks[name] = at
    def is_ready_known(self, id): return id in self.ready
    def add_ready(self, ids, now, baseline=False): self.ready |= set(ids)
    def open_ready_prs(self, before): return self.open_ready
    def missed_prs(self, since): self.missed_calls += 1; return [i for i in self.unseen if i not in self.ready]
    def changed_tickets(self, since): return self.fresh_tickets
    def active_people(self, since, project=None, repo=None): return self.in_repo if repo else self.everyone
    def last_asked(self): return {}
    def add_asked(self, pr_id, names, now): self.asked.append((pr_id, names))
    def emails(self): return {n: f"{n.lower()}@acme.com" for n in ("Karim", "Sadia")}
    def doing_tickets(self, since): return [{"assignee": "Karim", "points": 1}]
    def is_watched(self, project, repo): return (project, repo) in self.repos
    def watch_synced_repos(self, since, opened_before, now): self.watch_calls = getattr(self, "watch_calls", 0) + 1
    def begin_send(self, name, now):
        if self.read_only: raise ConnectionError("read only")
        if name in self.sent or self.sending.get(name, 0) >= 3: return False
        self.sending[name] = self.sending.get(name, 0) + 1
        return True
    def end_send(self, name, ok, now):
        if self.read_only: raise ConnectionError("read only")
        if ok: self.sent.add(name)
        else: self.sending.pop(name, None)
    def add_review_job(self, pr_id, now): self.jobs.append(pr_id)
    def prune(self, before): pass


class Rig:
    def __init__(self, env=None, active=True, **sync):
        self.at, self.azure, self.store, self.posts, self.logs, self.syncs, self.teams_down = NOW, FakeAzure(), MemoryStore(), [], [], 0, False
        self.sync_result = SyncResult(run_at=NOW, repos_read=1, **sync)
        if active:
            self.store.marks = {"prs-watched": NOW, "comments-watched-from": NOW - timedelta(hours=1)}
        env = {"TEAMS_PR_WEBHOOK_URL": PR_URL, "TEAMS_COMMENT_WEBHOOK_URL": COMMENT_URL} if env is None else env
        self.w = Watcher(azure=lambda: self.azure, store=self.store, sync=self.sync, post=self.post, cfg=lambda: CFG, watch=load_watch_config(env), now=lambda: self.at, log=self.logs.append)
    def sync(self): self.syncs += 1; return self.sync_result
    def post(self, url, message):
        if self.teams_down: raise RuntimeError("Teams did not accept the message")
        self.posts.append((url, message))
    def event(self, kind, id, event_id=None): self.store.add_events([{"event_id": event_id or f"{kind}-{id}-{len(self.store.events)}", "kind": kind, "ref_id": id}], self.at)
    def tick(self, minutes=0): self.at += timedelta(minutes=minutes); self.w.tick()
    def texts(self): return [json.dumps(m, ensure_ascii=False) for _, m in self.posts]


def test_a_ready_pr_asks_the_freest_people_once():
    r = Rig()
    r.azure.prs[5] = raw_pr(5)
    r.azure.tickets = {1: ticket(1, "Karim", 8), 2: ticket(2, "Sadia", 3, state="Closed")}
    r.event("pr", 5); r.event("pr", 5)
    r.tick(); r.event("pr", 5); r.tick()
    assert [u for u, _ in r.posts] == [PR_URL]
    assert r.store.asked == [(5, ["Sadia", "Karim"])]  # Sadia's only ticket is closed; the author Rahim is never asked
    assert "Fix rounding" in r.texts()[0] and "sadia@acme.com" in r.texts()[0]
    assert all(e["state"] == "DONE" for e in r.store.events.values())


def test_a_draft_waits_until_it_is_ready():
    r = Rig()
    r.azure.prs[5] = raw_pr(5, isDraft=True)
    r.event("pr", 5); r.tick()
    assert r.posts == [] and 5 not in r.store.ready
    r.azure.prs[5] = raw_pr(5)
    r.event("pr", 5); r.tick()
    assert len(r.posts) == 1


def test_no_message_for_closed_bot_or_other_projects_prs():
    r = Rig()
    r.azure.prs = {1: raw_pr(1, status="completed"), 2: raw_pr(2, createdBy=who("Dependabot")), 3: raw_pr(3, repository={"id": "x", "name": "x", "project": {"name": "Other"}})}
    for i in (1, 2, 3, 404): r.event("pr", i)
    r.tick()
    assert r.posts == [] and {e["state"] for e in r.store.events.values()} == {"DONE"}


def test_too_few_people_in_the_repository_widens_to_everyone():
    r = Rig()
    r.store.in_repo = ["Rahim", "Karim"]
    r.azure.prs[5] = raw_pr(5)
    r.event("pr", 5); r.tick()
    assert set(r.store.asked[0][1]) <= {"Karim", "Sadia", "Mitu"} and len(r.store.asked[0][1]) == 2


def test_teams_failure_is_retried_later_and_gives_up_in_the_end():
    r = Rig()
    r.azure.prs[5] = raw_pr(5)
    r.event("pr", 5, "e"); r.teams_down = True
    r.tick(); r.tick()  # the second tick is too early for a retry
    assert r.store.events["e"]["attempts"] == 1 and 5 not in r.store.ready
    r.teams_down = False; r.tick(5)
    assert len(r.posts) == 1
    r.event("pr", 6, "f"); r.azure.down = True
    for _ in range(12): r.tick(120)
    assert r.store.events["f"]["state"] == "FAILED"


def test_live_ticket_lookup_failing_falls_back_to_the_last_sync():
    r = Rig()
    r.azure.prs[5] = raw_pr(5)
    r.azure.query_work_item_ids = lambda *a: (_ for _ in ()).throw(AzureError("x", 500))
    r.event("pr", 5); r.tick()
    assert r.store.asked == [(5, ["Sadia", "Karim"])]


def test_first_start_does_not_announce_prs_that_are_already_open():
    r = Rig(active=False)
    r.store.open_ready = [1, 2]
    r.azure.prs = {1: raw_pr(1), 9: raw_pr(9)}
    r.event("pr", 1); r.event("pr", 9)
    r.tick()
    assert r.syncs == 1 and len(r.posts) == 1 and r.store.asked[0][0] == 9
    r.tick(); assert r.syncs == 1


def test_first_start_waits_for_a_complete_list_but_not_forever():
    r = Rig(active=False, errors=["PR 3: boom"])
    r.azure.prs[9] = raw_pr(9)
    r.event("pr", 9)
    r.tick(); r.tick()
    assert r.syncs == 1 and r.posts == []
    r.tick(6); r.tick(6)
    assert r.syncs == 3 and len(r.posts) == 1


def test_a_long_pause_starts_fresh_instead_of_announcing_the_backlog():
    r = Rig()
    r.store.marks["prs-watched"] = NOW - timedelta(days=8)
    r.store.open_ready = [1]
    r.tick()
    assert r.syncs == 1 and 1 in r.store.ready


def test_prs_and_comments_whose_webhook_got_lost_are_caught_from_the_last_sync():
    r = Rig()
    r.azure.prs[5], r.azure.tickets, r.azure.comments = raw_pr(5), {7: ticket(7, "Karim")}, {7: [comment(70)]}
    r.store.unseen, r.store.fresh_tickets = [5], [{"id": 7, "changed_at": NOW}]
    r.tick()
    assert sorted(u for u, _ in r.posts) == [COMMENT_URL, PR_URL]
    r.tick(1); assert r.store.missed_calls == 1  # the local look-up runs every two minutes
    r.tick(2); assert r.store.missed_calls == 2 and len(r.posts) == 2


def test_new_comments_are_posted_once_and_in_order():
    r = Rig()
    r.azure.tickets[7] = ticket(7, "Karim")
    r.azure.comments[7] = [comment(71, "second", "2026-12-24T04:50:00Z"), comment(70, "first"), comment(60, "before we watched", "2026-12-23T04:00:00Z")]
    r.event("comment", 7); r.event("comment", 7); r.tick()
    assert [u for u, _ in r.posts] == [COMMENT_URL] * 2
    assert "first" in r.texts()[0] and "second" in r.texts()[1]


def test_comment_filters_apply():
    r = Rig({"TEAMS_COMMENT_WEBHOOK_URL": COMMENT_URL, "COMMENT_TAGS": "billing"})
    r.azure.tickets = {7: ticket(7, "Karim"), 8: ticket(8, "Karim", **{"System.Tags": "Billing"}), 9: ticket(9, "Karim", **{"System.TeamProject": "Other", "System.Tags": "Billing"})}
    r.azure.comments = {i: [comment(i * 10)] for i in (7, 8, 9)}
    for i in (7, 8, 9): r.event("comment", i)
    r.tick()
    assert r.store.sent == {"comment-8-80"}


def test_features_that_are_off_do_nothing():
    r = Rig({}, active=False)
    r.azure.prs[5] = raw_pr(5)
    r.event("pr", 5); r.event("comment", 7); r.tick()
    assert r.posts == [] and r.syncs == 0 and r.store.ready == set() and r.store.jobs == []


def test_ai_review_is_queued_once_even_without_a_teams_channel():
    r = Rig({"AI_REVIEW": "1", "AZURE_DEVOPS_WRITE_PAT": "w"})
    r.azure.prs[5] = raw_pr(5)
    r.event("pr", 5); r.event("pr", 5); r.tick()
    assert r.store.jobs == [5] and r.posts == [] and 5 in r.store.ready


def test_a_broken_database_does_not_stop_the_loop():
    r = Rig()
    def down(*a): raise ConnectionError("no db")
    r.store.due_events = down
    r.tick()
    assert any("no db" in line for line in r.logs)


def test_watching_never_starts_when_nothing_could_be_read():
    r = Rig(active=False)
    r.sync_result = SyncResult(run_at=NOW, repos_read=0, errors=["refused the token"])
    for _ in range(6): r.tick(6)
    assert "prs-watched" not in r.store.marks and r.posts == []


def test_an_old_pr_in_a_repository_new_to_us_is_old_news_but_a_new_one_is_not():
    r = Rig()
    r.store.repos = set()
    r.azure.prs = {1: raw_pr(1, creationDate="2026-12-01T00:00:00Z"), 2: raw_pr(2)}
    r.event("pr", 1); r.event("pr", 2); r.tick()
    assert [i for i, _ in r.store.asked if _] == [2] and 1 in r.store.ready and r.store.watch_calls == 1


def test_a_database_that_cannot_be_written_never_leads_to_repeated_messages():
    r = Rig()
    r.azure.prs[5] = raw_pr(5)
    r.event("pr", 5)
    def fail(*a, **k): raise ConnectionError("read only")
    r.store.read_only, r.store.retry_event, r.store.add_ready = True, fail, fail
    for _ in range(5): r.tick()
    assert r.posts == []


def test_a_crash_after_sending_repeats_a_message_twice_at_most():
    r = Rig()
    r.azure.prs[5] = raw_pr(5)
    def fail(*a, **k): raise ConnectionError("gone")
    r.store.end_send = fail
    r.event("pr", 5)
    for _ in range(9): r.tick(300)
    assert len(r.posts) == 3 and 5 in r.store.ready


def test_comments_survive_a_long_teams_outage():
    r = Rig()
    r.azure.tickets, r.azure.comments = {7: ticket(7, "Karim")}, {7: [comment(70)]}
    r.store.fresh_tickets = [{"id": 7, "changed_at": NOW}]
    r.teams_down = True
    for _ in range(10): r.tick(60 * 5)
    r.teams_down = False
    for _ in range(3): r.tick(60 * 12)
    assert len(r.posts) == 1


def test_markdown_comments_keep_their_angle_brackets():
    r = Rig()
    r.azure.tickets[7], r.azure.comments[7] = ticket(7, "Karim"), [{**comment(70, "use List<String> if a<b"), "format": "markdown"}]
    r.event("comment", 7); r.tick()
    assert "use List<String> if a<b" in r.texts()[0]


def test_tables_are_created_even_when_everything_is_off():
    r, made = Rig({}), []
    r.store.init = lambda: made.append(1)
    r.tick(); r.tick()
    assert made == [1]
