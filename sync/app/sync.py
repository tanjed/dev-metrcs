from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from .azure import Azure
from .config import Config
from .db import Db
from .mapping import first_review_at, map_comments, map_pr, map_work_item, review_votes


@dataclass
class SyncResult:
    run_at: datetime  # `synced_at` of every row this run refreshed
    prs: int = 0
    comments: int = 0
    work_items: int = 0
    errors: list[str] = field(default_factory=list)
    unreadable_tickets: list[int] = field(default_factory=list)  # linked to a PR, but deleted or not visible to the PAT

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
    fetched: set[int] = set()  # work item ids Azure returned in this run
    categories: dict[str, dict] = {}
    types = {t.lower() for t in cfg.ticket_types}

    def fail(message: str) -> None:
        result.errors.append(message)
        log("ERROR " + message)

    def categories_of(project: str) -> dict:
        if project not in categories:
            try:
                categories[project] = azure.get_state_categories(project)
            except Exception as e:
                categories[project] = {}
                log(f"state categories of {project} unavailable ({e}); using state-name lists")
        return categories[project]

    def store_work_items(items: list[dict], default_project: str = "") -> None:
        rows = []
        for wi in items:
            f = wi.get("fields") or {}
            if (f.get("System.WorkItemType") or "").lower() not in types:
                continue
            project = f.get("System.TeamProject") or default_project
            row = map_work_item(wi, project, cfg.states, categories_of(project), cfg.org, cfg.due_date_field)
            if row:
                rows.append({**row, "synced_at": now})
        db.upsert("work_item", rows)
        result.work_items += len(rows)

    def load_pr(project: str, repo: dict, raw: dict):
        pr_id = raw["pullRequestId"]
        try:
            threads = azure.get_threads(project, repo["id"], pr_id)
            comments = map_comments(pr_id, threads)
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
                fail(f"repos of {project}: {e}")
                continue
            for repo in repos:
                if cfg.repos and repo["name"].lower() not in cfg.repos:
                    continue
                try:
                    prs = azure.list_pull_requests(project, repo, since)
                except Exception as e:
                    fail(f"PRs of {project}/{repo['name']}: {e}")
                    continue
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
                items = azure.get_work_items(azure.query_work_item_ids(project, since, cfg.ticket_types))
                fetched.update(wi["id"] for wi in items)
                store_work_items(items, project)
            except Exception as e:
                fail(f"work items of {project}: {e}")

    db.replace_pr_links(synced_prs, links)

    # Tickets the lookback query did not return: linked to a PR, or still in progress in our table.
    linked = {link["work_item_id"] for link in links} - fetched
    try:
        items = azure.get_work_items(sorted((linked | set(db.doing_work_item_ids())) - fetched))
        store_work_items(items)
        fetched.update(wi["id"] for wi in items)
    except Exception as e:
        fail(f"linked and in-progress tickets: {e}")
    result.unreadable_tickets = sorted(linked - fetched)

    log(f"sync done: {result.prs} PRs, {result.comments} comments, {result.work_items} work items, {len(result.errors)} errors")
    return result
