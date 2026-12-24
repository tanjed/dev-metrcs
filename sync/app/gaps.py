"""Which open PRs have no ticket, and which tickets have no points or due date. No I/O here."""
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

# = bot_author_regex in config/review_rubric.yaml
# "bot" only as a word or as ...Bot, so that people called Abbott or Talbot stay people. The same text works in MySQL.
BOT_PATTERN = "(^|[^a-z])bot([^a-z]|$)|(?-i:[a-z]Bot)([^a-z]|$)|pipeline|dependabot|renovate|microsoft.visualstudio|project collection build service"
BOT = re.compile(BOT_PATTERN, re.I)


@dataclass(frozen=True)
class MissingDetails:
    ticket: dict
    missing: list[str]  # "points", "due date"
    prs: list[dict]


@dataclass(frozen=True)
class Unchecked:
    ticket_id: int
    url: str | None
    prs: list[dict]


@dataclass(frozen=True)
class Gaps:
    prs_without_ticket: list[dict]
    tickets_missing: list[MissingDetails]
    unchecked: list[Unchecked]
    old_prs: int  # open PRs past the age limit, left out of everything above
    old_tickets: int  # in-progress tickets unchanged for longer than the limit, and without a recent open PR; also left out


def _ticket_url(ticket_id: int, pr: dict) -> str | None:
    """We have no row for this ticket, so build its link from the PR's; Azure redirects to the right project."""
    return f"{pr['url'].split('/_git/')[0]}/_workitems/edit/{ticket_id}" if pr["url"] else None


def find_gaps(*, prs: list[dict], links: list[dict], tickets: list[dict], unreadable: list[int], old_doing: list[int], now: datetime, max_age_days: int) -> Gaps:
    people = sorted((p for p in prs if not BOT.search(p["author"] or "")), key=lambda p: p["created_at"])
    recent = {p["pr_id"]: p for p in people if now - p["created_at"] <= timedelta(days=max_age_days)}
    known = {t["id"] for t in tickets} | set(unreadable)

    prs_of = defaultdict(list)  # ticket id -> its open PRs
    covered = set()  # PRs with a real ticket, or one we could not read
    for link in links:
        if pr := recent.get(link["pr_id"]):
            prs_of[link["work_item_id"]].append(pr)
            if link["work_item_id"] in known:
                covered.add(link["pr_id"])

    details, forgotten = [], {i for i in old_doing if i not in prs_of}
    for t in sorted(tickets, key=lambda t: t["id"]):
        linked = prs_of.get(t["id"], [])
        if not linked and t["state_category"] == "DOING" and now - t["changed_at"] > timedelta(days=max_age_days):
            forgotten.add(t["id"])
            continue
        missing = [name for name, column in (("points", "points"), ("due date", "due_date")) if t[column] is None]
        if missing and (linked or t["state_category"] == "DOING"):
            details.append(MissingDetails(t, missing, linked))

    return Gaps(
        prs_without_ticket=[p for i, p in recent.items() if i not in covered],
        tickets_missing=details,
        unchecked=[Unchecked(i, _ticket_url(i, prs_of[i][0]), prs_of[i]) for i in unreadable if i in prs_of],
        old_prs=len(people) - len(recent),
        old_tickets=len(forgotten),
    )
