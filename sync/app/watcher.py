"""Handles what the webhooks reported: asks the freest people to review a PR, queues the AI review, forwards ticket comments.

A webhook can get lost, so the PRs and tickets of the last sync are compared with what was handled as well.
"""
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from .azure import Azure, AzureError
from .card import build_review_request, build_ticket_comment
from .config import Config, WatchConfig
from .gaps import BOT
from .mapping import map_pr, map_work_item, parse_date, web
from .reviewers import choose, eligible
from .store import Store
from .sync import SyncResult
from .text import html_to_text

WATCHED, COMMENTS_FROM = "prs-watched", "comments-watched-from"
TRIES = 8  # about 4 hours in total
START_TRIES, START_RETRY = 3, timedelta(minutes=5)
PAUSE = timedelta(days=7)  # not watched for longer: treat the open PRs as old news
COMMENT_AGE = timedelta(days=7)  # how far back lost comments are looked for
LOOK_EVERY = timedelta(minutes=2)
NEW_REPO_AGE = timedelta(days=1)
KEEP_EVENTS = timedelta(days=30)


class Watcher:
    def __init__(self, *, azure: Callable[[], Azure], store: Store, sync: Callable[[], SyncResult], post: Callable[[str, dict], None], cfg: Callable[[], Config], watch: WatchConfig,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC), log: Callable[[str], None] = print):
        self._azure, self._store, self._sync, self._post, self._cfg, self._watch, self._now, self._log = azure, store, sync, post, cfg, watch, now, log
        self._tables = self._ready = False
        self._starts, self._next_start = 0, None
        self._looked_at: datetime | None = None

    def tick(self) -> None:
        """Never raises."""
        try:
            if not self._tables:  # also when everything is off: the dashboards and their database user need them
                self._store.init()
                self._tables = True
            if not (self._watch.prs_on or self._watch.comments_on):
                return
            if not self._ready:
                self._ready = self._start()
            if not self._ready:
                return
            if self._looked_at is None or self._now() - self._looked_at >= LOOK_EVERY:
                self._look_for_missed()
                self._looked_at = self._now()
            if events := self._store.due_events(self._now()):
                azure = self._azure()
                try:
                    for event in events:
                        self._handle(azure, event)
                finally:
                    azure.close()
        except Exception as e:
            self._log(f"ERROR watcher: {e}")

    def _start(self) -> bool:
        """PRs that are already open when watching begins are not announced."""
        now = self._now()
        if self._watch.comments_on and not self._store.get_mark(COMMENTS_FROM):
            self._store.set_mark(COMMENTS_FROM, now)
        last = self._store.get_mark(WATCHED)
        if not self._watch.prs_on or (last and now - last <= PAUSE):
            return True
        if self._next_start and now < self._next_start:
            return False
        self._starts, self._next_start = self._starts + 1, now + START_RETRY
        result = self._sync()
        if not result.repos_read or (result.errors and self._starts < START_TRIES):  # what we could not read would look new later
            self._log("watcher: waiting for a complete sync before announcing PRs: " + (result.errors or ["no repository found"])[0])
            return False
        self._store.add_ready(self._store.open_ready_prs(now), now, baseline=True)
        self._store.watch_synced_repos(now - timedelta(days=1), now, now)
        self._store.set_mark(WATCHED, now)
        return True

    def _look_for_missed(self) -> None:
        now, events = self._now(), []
        if self._watch.prs_on:
            self._store.set_mark(WATCHED, now)
            self._store.watch_synced_repos(now - timedelta(days=2), now - NEW_REPO_AGE, now)
            events += [{"event_id": f"missed-pr-{i}-{now:%Y%m%d}", "kind": "pr", "ref_id": i} for i in self._store.missed_prs(now - timedelta(days=2))]
        if self._watch.comments_on:
            wanted = self._watch.comment_filter
            events += [{"event_id": f"missed-comment-{t['id']}-{t['changed_at']:%Y%m%d%H%M%S}-{now:%Y%m%d}", "kind": "comment", "ref_id": t["id"]}
                       for t in self._store.changed_tickets(now - COMMENT_AGE) if wanted.matches(id=t["id"], type=t.get("type"), project=t.get("project"), tags=None)]
        self._store.add_events(events, now)
        self._store.prune(now - KEEP_EVENTS)

    def _handle(self, azure: Azure, event: dict) -> None:
        try:
            note = (self._pr if event["kind"] == "pr" else self._comments)(azure, event["ref_id"])
        except Exception as e:
            if isinstance(e, AzureError) and e.status == 404:
                self._store.finish_event(event["event_id"], "not found, or not visible to the token")
                return
            attempts = event["attempts"] + 1
            self._log(f"ERROR {event['kind']} {event['ref_id']} (try {attempts} of {TRIES}): {e}")
            self._store.retry_event(event["event_id"], attempts, None if attempts >= TRIES else self._now() + timedelta(minutes=2**attempts), str(e))
            return
        self._store.finish_event(event["event_id"], note)

    def _in_scope(self, project: str, repo: str | None = None) -> bool:
        cfg = self._cfg()
        return project.lower() in {p.lower() for p in cfg.projects} and (repo is None or not cfg.repos or repo.lower() in cfg.repos)

    def _pr(self, azure: Azure, pr_id: int) -> str:
        if not self._watch.prs_on:
            return "PR watching is off"
        if self._store.is_ready_known(pr_id):
            return "already handled"
        raw = azure.get_pull_request(pr_id)
        project = raw["repository"]["project"]["name"]
        pr, _ = map_pr(raw, project, self._cfg().org)
        if not self._in_scope(project, pr["repo"]):
            return "outside the configured projects and repositories"
        if pr["status"] != "OPEN" or pr["is_draft"]:
            return "not open for review"
        if BOT.search(pr["author"] or ""):
            return "opened by a bot"
        if not self._store.is_watched(project, pr["repo"]) and self._now() - pr["created_at"] > NEW_REPO_AGE:
            self._store.add_ready([pr_id], self._now(), baseline=True)
            return "opened before this repository was watched"
        if self._watch.ai_review:
            self._store.add_review_job(pr_id, self._now())
        asked: list[str] = []
        if self._watch.pr_webhook_url:
            asked, emails = self._freest(azure, pr), self._store.emails()
            self._send(f"pr-{pr_id}", self._watch.pr_webhook_url, build_review_request(pr, [(n, emails.get(n)) for n in asked]))
        self._store.add_ready([pr_id], self._now())
        self._store.add_asked(pr_id, asked, self._now())
        self._log(f"PR {pr_id} is ready for review; asked {len(asked)} people")
        return "handled"

    def _send(self, name: str, url: str, message: dict) -> None:
        if not self._store.begin_send(name, self._now()):
            return
        try:
            self._post(url, message)
        except Exception:
            self._store.end_send(name, False, self._now())
            raise
        self._store.end_send(name, True, self._now())

    def _freest(self, azure: Azure, pr: dict) -> list[str]:
        since = self._now() - timedelta(days=self._cfg().lookback_days)
        names = self._store.active_people(since, pr["project"], pr["repo"])
        if len(eligible(names, pr["author"], self._watch.away)) < 2:
            names = [*names, *self._store.active_people(since)]
        return choose(names, author=pr["author"], in_hand=self._in_hand(azure, since), last_asked=self._store.last_asked(), away=self._watch.away, count=self._watch.reviewers)

    def _in_hand(self, azure: Azure, since: datetime) -> dict[str, list]:
        """Points of every in-progress ticket by person; tickets nobody touched since `since` do not count."""
        try:
            tickets = [t for project in self._cfg().projects for t in self._live_tickets(azure, project, since)]
        except Exception as e:
            self._log(f"live tickets unavailable ({e}); using the last sync")
            tickets = self._store.doing_tickets(since)
        in_hand = defaultdict(list)
        for t in tickets:
            in_hand[t["assignee"]].append(t["points"])
        return in_hand

    def _live_tickets(self, azure: Azure, project: str, since: datetime) -> list[dict]:
        cfg = self._cfg()
        categories = azure.get_state_categories(project)
        rows = [map_work_item(w, project, cfg.states, categories, cfg.org, cfg.due_date_field) for w in azure.get_work_items(azure.query_work_item_ids(project, since, cfg.ticket_types))]
        return [r for r in rows if r and r["state_category"] == "DOING" and r["assignee"]]

    def _comments(self, azure: Azure, ticket_id: int) -> str:
        if not self._watch.comments_on:
            return "comment forwarding is off"
        found = azure.get_work_items([ticket_id])
        if not found:
            return "not found, or not visible to the token"
        fields = found[0].get("fields") or {}
        project, kind = fields.get("System.TeamProject") or "", fields.get("System.WorkItemType")
        tags = [t.strip() for t in (fields.get("System.Tags") or "").split(";") if t.strip()]
        if not self._in_scope(project) or not self._watch.comment_filter.matches(id=ticket_id, type=kind, project=project, tags=tags):
            return "filtered out"
        now = self._now()
        since = max(self._store.get_mark(COMMENTS_FROM) or now, now - COMMENT_AGE)
        fresh = sorted((c for c in azure.get_ticket_comments(project, ticket_id) if parse_date(c["createdDate"]) >= since), key=lambda c: c["createdDate"])
        ticket = {"id": ticket_id, "type": kind, "project": project, "title": fields.get("System.Title"), "url": f"{web(self._cfg().org, project)}/_workitems/edit/{ticket_id}"}
        for c in fresh:
            text = c.get("text") if c.get("format") == "markdown" else html_to_text(c.get("text"))
            self._send(f"comment-{ticket_id}-{c['id']}", self._watch.comment_webhook_url, build_ticket_comment(ticket, (c.get("createdBy") or {}).get("displayName"), text or "", parse_date(c["createdDate"])))
        return "handled"
