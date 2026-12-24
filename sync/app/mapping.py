"""Azure DevOps REST objects -> rows of our own tables. No I/O here."""
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import quote

from .gaps import BOT

SCHEDULING = "Microsoft.VSTS.Scheduling."
COMMON = "Microsoft.VSTS.Common."
POINT_FIELDS = [SCHEDULING + f for f in ("StoryPoints", "Effort", "Size")]  # Agile, Scrum, CMMI templates
DUE_DATE_FIELD = SCHEDULING + "DueDate"

AI_FOOTER = "_Automated AI review. Check it before acting on it._"  # ends every comment we post, so that it never counts as a person's review

PR_STATUS = {"active": "OPEN", "abandoned": "CLOSED", "completed": "MERGED"}
CATEGORY = {"proposed": "TODO", "inprogress": "DOING", "resolved": "DONE", "completed": "DONE", "removed": None}


@dataclass(frozen=True)
class StateConfig:
    done: list[str]
    doing: list[str]
    removed: list[str]
    override: bool  # explicit lists beat Azure's categories


def state_config(env: Mapping[str, str]) -> StateConfig:
    def names(key: str, default: str) -> list[str]:
        return [x.strip().lower() for x in (env.get(key) or default).split(",") if x.strip()]
    return StateConfig(
        done=names("DONE_STATES", "Done,Closed,Resolved,Completed"),
        doing=names("DOING_STATES", "Active,In Progress,Committed,Doing,Ready For Test,In Review"),
        removed=names("REMOVED_STATES", "Removed"),
        override=bool((env.get("DONE_STATES") or "").strip() or (env.get("DOING_STATES") or "").strip()),
    )


def classify_state(state: str | None, cfg: StateConfig, category: str | None = None) -> str | None:
    """TODO, DOING, DONE, or None for removed items."""
    name = (state or "").strip().lower()
    if not cfg.override and category and category.lower() in CATEGORY:
        return CATEGORY[category.lower()]
    if name in cfg.removed:
        return None
    if name in cfg.done:
        return "DONE"
    return "DOING" if name in cfg.doing else "TODO"


def parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    d = datetime.fromisoformat(value)
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def _name(identity: dict | None) -> str | None:
    return (identity or {}).get("displayName") or None


def person_row(identity: dict | None, seen_at: datetime) -> dict | None:
    """Name and sign-in address, which Teams needs for a mention. None for build and service accounts."""
    name, address = _name(identity), ((identity or {}).get("uniqueName") or "").lower()
    return {"unique_name": address, "name": name, "seen_at": seen_at} if name and "@" in address and "/" not in address and "\\" not in address else None


def _branch(ref: str | None) -> str:
    return (ref or "").removeprefix("refs/heads/")


def web(org: str, project: str) -> str:
    return f"https://dev.azure.com/{quote(org, safe='')}/{quote(project, safe='')}"


def map_pr(pr: dict, project: str, org: str, files_changed: int = 0, first_review: datetime | None = None) -> tuple[dict, list[dict]]:
    """The PR row and its label rows."""
    pr_id, repo = pr["pullRequestId"], pr["repository"]["name"]
    status = PR_STATUS.get(str(pr.get("status")).lower(), "OPEN")
    closed = None if status == "OPEN" else parse_date(pr.get("closedDate"))
    row = {
        "pr_id": pr_id, "repo": repo, "project": project, "title": pr.get("title") or "", "author": _name(pr.get("createdBy")),
        "source_branch": _branch(pr.get("sourceRefName")), "target_branch": _branch(pr.get("targetRefName")),
        "status": status, "is_draft": 1 if pr.get("isDraft") else 0,
        "created_at": parse_date(pr.get("creationDate")), "first_review_at": first_review,
        "merged_at": closed if status == "MERGED" else None, "closed_at": closed,
        "files_changed": files_changed, "url": f"{web(org, project)}/_git/{quote(repo, safe='')}/pullrequest/{pr_id}",
    }
    return row, [{"pr_id": pr_id, "label": label["name"]} for label in pr.get("labels") or [] if label.get("name")]


def map_comments(pr_id: int, threads: list[dict] | None) -> list[dict]:
    return [
        {"pr_id": pr_id, "thread_id": t["id"], "comment_id": c["id"], "author": _name(c.get("author")),
         "created_at": parse_date(c.get("publishedDate")), "body": c["content"]}
        for t in threads or [] if not t.get("isDeleted")
        for c in t.get("comments") or []
        if not c.get("isDeleted") and str(c.get("commentType")).lower() != "system" and (c.get("content") or "").strip()
        and not c["content"].rstrip().endswith(AI_FOOTER)
    ]


def review_votes(threads: list[dict] | None) -> list[dict]:
    """Votes (approve, reject, ...) are system threads typed VoteUpdate; the comment author is the voter."""
    rows = []
    for t in threads or []:
        kind = (t.get("properties") or {}).get("CodeReviewThreadType")
        if isinstance(kind, dict):
            kind = kind.get("$value")
        first = (t.get("comments") or [{}])[0]
        if not t.get("isDeleted") and kind == "VoteUpdate" and _name(first.get("author")):
            rows.append({"author": _name(first["author"]), "created_at": parse_date(first.get("publishedDate"))})
    return rows


def first_review_at(pr_author: str | None, events: list[dict]) -> datetime | None:
    me = (pr_author or "").lower()
    return min((e["created_at"] for e in events if (e["author"] or "").lower() != me and not BOT.search(e["author"] or "")), default=None)


def map_work_item(wi: dict, project: str, cfg: StateConfig, categories: dict[str, str] | None, org: str, due_date_field: str = DUE_DATE_FIELD) -> dict | None:
    """The ticket row, or None for a removed ticket."""
    f = wi.get("fields") or {}
    kind, state = f.get("System.WorkItemType"), f.get("System.State")
    category = classify_state(state, cfg, (categories or {}).get(f"{kind or ''}|{state or ''}".lower()))
    if category is None:
        return None
    closed = next((f[k] for k in (COMMON + "ClosedDate", COMMON + "ResolvedDate", COMMON + "StateChangeDate", "System.ChangedDate") if f.get(k)), None)
    return {
        "id": wi["id"], "project": project, "type": kind, "title": f.get("System.Title") or "", "assignee": _name(f.get("System.AssignedTo")),
        "state": state, "state_category": category, "created_at": parse_date(f.get("System.CreatedDate")),
        "activated_at": parse_date(f.get(COMMON + "ActivatedDate")), "closed_at": parse_date(closed) if category == "DONE" else None,
        "points": next((f[k] for k in POINT_FIELDS if f.get(k) is not None), None), "due_date": parse_date(f.get(due_date_field)),
        "iteration": f.get("System.IterationPath"), "changed_at": parse_date(f.get("System.ChangedDate")),
        "url": f"{web(org, project)}/_workitems/edit/{wi['id']}",
    }
