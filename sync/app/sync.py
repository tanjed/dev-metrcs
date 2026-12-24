from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from .azure import Azure
from .config import Config
from .db import Db
from .mapping import first_review_at, map_comments, map_pr, map_work_item, person_row, review_votes


@dataclass
class SyncResult:
    run_at: datetime  # `synced_at` of every row this run refreshed
    prs: int = 0
    comments: int = 0
    work_items: int = 0
    repos_read: int = 0
    errors: list[str] = field(default_factory=list)
    incomplete: list[str] = field(default_factory=list)  # whole parts that could not be read; each also has an entry in `errors`
    unreadable_tickets: list[int] = field(default_factory=list)  # linked to a PR, but deleted, not visible to the PAT, or not storable
    old_doing_tickets: list[int] = field(default_factory=list)  # in progress but unchanged for the whole lookback; not stored

    @property
    def ok(self) -> bool:
        return not self.errors


def run_sync(azure: Azure, db: Db, cfg: Config, now: datetime | None = None, log: Callable[[str], None] = print) -> SyncResult:
    now = now or datetime.now(UTC)
    now = now.replace(microsecond=now.microsecond // 1000 * 1000)  # what DATETIME(3) keeps
    since = now - timedelta(days=cfg.lookback_days)
    result = SyncResult(run_at=now)
    links: list[dict] = []
    synced_prs: list[int] = []
    handled: set[int] = set()  # work items stored, or skipped on purpose (other type, removed)
    rejected: set[int] = set()  # work items we could not make sense of
    repo_names: set[str] = set()
    categories: dict[str, dict] = {}
    types = {t.lower() for t in cfg.ticket_types}
    people: dict[str, dict] = {}

    def fail(message: str, part: str | None = None) -> None:
        result.errors.append(message)
        if part:
            result.incomplete.append(part)
        log("ERROR " + message)

    def meet(identity: dict | None) -> None:
        if row := person_row(identity, now):
            people[row["unique_name"]] = row

    def categories_of(project: str) -> dict:
        if project not in categories:
            try:
                categories[project] = azure.get_state_categories(project)
            except Exception as e:
                categories[project] = {}
                log(f"state categories of {project} unavailable ({e}); using state-name lists")
        return categories[project]

    def store_work_items(items: list[dict], default_project: str = "") -> None:
        rows, done = [], set()
        for wi in items:
            f = wi.get("fields") or {}
            if (f.get("System.WorkItemType") or "").lower() not in types:
                done.add(wi["id"])
                continue
            project = f.get("System.TeamProject") or default_project
            try:
                row = map_work_item(wi, project, cfg.states, categories_of(project), cfg.org, cfg.due_date_field)
            except Exception as e:
                rejected.add(wi["id"])
                fail(f"ticket {wi['id']}: {e}")
                continue
            done.add(wi["id"])
            meet(f.get("System.AssignedTo"))
            if row:
                rows.append({**row, "synced_at": now})
        db.upsert("work_item", rows)
        handled.update(done)  # only after the write: a ticket without a fresh row must not look like "no ticket"
        result.work_items += len(rows)

    def doing_states(project: str) -> list[str]:
        if cfg.states.override:
            return cfg.states.doing
        found = {key.split("|", 1)[1] for key, category in categories_of(project).items() if category == "InProgress" and key.split("|", 1)[0] in types}
        return sorted(found) or cfg.states.doing

    def load_pr(project: str, repo: dict, raw: dict):
        pr_id = raw["pullRequestId"]
        try:
            threads = azure.get_threads(project, repo["id"], pr_id)
            comments = map_comments(pr_id, threads)
            for identity in (raw.get("createdBy"), *(c.get("author") for t in threads for c in t.get("comments") or [])):
                meet(identity)
            files = azure.count_changed_files(project, repo["id"], pr_id)
            ids = azure.get_pr_work_item_ids(project, repo["id"], pr_id)
            author = (raw.get("createdBy") or {}).get("displayName")
            pr, labels = map_pr(raw, project, cfg.org, files, first_review_at(author, comments + review_votes(threads)))
            return {**pr, "synced_at": now}, labels, comments, [{"work_item_id": i, "pr_id": pr_id} for i in ids]
        except Exception as e:
            fail(f"PR {pr_id} ({project}/{repo['name']}): {e}")
            return None

    db.init()
    with ThreadPoolExecutor(cfg.concurrency) as pool:
        for project in cfg.projects:
            try:
                repos = azure.list_repos(project)
            except Exception as e:
                fail(f"repos of {project}: {e}", f"repositories of {project}")
                continue
            repo_names.update(r["name"].lower() for r in repos)
            for repo in repos:
                if cfg.repos and repo["name"].lower() not in cfg.repos:
                    continue
                try:
                    prs = azure.list_pull_requests(project, repo, since)
                except Exception as e:
                    fail(f"PRs of {project}/{repo['name']}: {e}", f"PRs of {project}/{repo['name']}")
                    continue
                result.repos_read += 1
                log(f"{project}/{repo['name']}: {len(prs)} PRs")
                loaded = [r for r in pool.map(lambda raw: load_pr(project, repo, raw), prs) if r]
                comments = [c for r in loaded for c in r[2]]
                db.upsert("pr", [r[0] for r in loaded])
                db.upsert("pr_label", [label for r in loaded for label in r[1]])
                db.upsert("pr_comment", comments)
                synced_prs += [r[0]["pr_id"] for r in loaded]
                links += [link for r in loaded for link in r[3]]
                result.prs += len(loaded)
                result.comments += len(comments)
            try:
                store_work_items(azure.get_work_items(azure.query_work_item_ids(project, since, cfg.ticket_types)), project)
                result.old_doing_tickets += azure.query_old_doing_ids(project, since, cfg.ticket_types, doing_states(project))
            except Exception as e:
                fail(f"work items of {project}: {e}", f"tickets of {project}")

    if not result.incomplete:  # otherwise the name may belong to a project we could not list
        for name in sorted(set(cfg.repos or []) - repo_names):
            fail(f"AZURE_DEVOPS_REPOS: no repository is named {name}", f"repository {name} (AZURE_DEVOPS_REPOS)")

    db.replace_pr_links(synced_prs, links)

    # Tickets the lookback query did not return: linked to a PR, or still in progress in our table.
    linked = {link["work_item_id"] for link in links}
    try:
        store_work_items(azure.get_work_items(sorted((linked | set(db.doing_work_item_ids())) - handled - rejected)))
    except Exception as e:
        fail(f"linked and in-progress tickets: {e}", "linked and in-progress tickets")
    result.unreadable_tickets = sorted(linked - handled)
    if people:
        db.upsert("person", list(people.values()))

    log(f"sync done: {result.prs} PRs, {result.comments} comments, {result.work_items} work items, {len(result.errors)} errors")
    return result
