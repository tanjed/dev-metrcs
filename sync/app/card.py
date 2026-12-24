"""Gaps -> Teams Adaptive Card messages. No I/O here.

Text from Azure goes into TextRuns, which Teams shows literally; TextBlocks would interpret markdown.
"""
import json
import re
from collections.abc import Sequence
from datetime import datetime
from zoneinfo import ZoneInfo

from .gaps import Gaps

TITLE_MAX = 80
COMMENT_MAX = 1000


def encode(message: dict) -> bytes:
    return json.dumps(message, ensure_ascii=False).encode()


def _message(body: list[dict], *, entities: Sequence[dict] = (), actions: Sequence[dict] = ()) -> dict:
    card = {"$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.5",
            "msteams": {"width": "Full", **({"entities": list(entities)} if entities else {})}, "body": body, **({"actions": list(actions)} if actions else {})}
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": card}]}


def _block(text: str, **o) -> dict:
    return {"type": "TextBlock", "text": text, "wrap": True, **o}


def _title(text: str) -> dict:
    return _block(text, size="Large", weight="Bolder")


def _heading(now: datetime, tz: str) -> str:
    local = now.astimezone(ZoneInfo(tz))
    return f"Daily ticket check: {local:%a} {local.day} {local:%b}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _short(title: str | None) -> str:
    text = " ".join((title or "").split()) or "(no title)"
    return text if len(text) <= TITLE_MAX else text[:TITLE_MAX - 1] + "…"


def _run(text: str) -> dict:
    return {"type": "TextRun", "text": text}


def _number(id: int, url: str | None) -> dict:
    link = {"color": "Accent", "selectAction": {"type": "Action.OpenUrl", "url": url}} if url else {}
    return {**_run(f"#{id}"), "weight": "Bolder", **link}


def _row(id: int, url: str | None, *parts: str, prs: Sequence[dict] = ()) -> dict:
    inlines = [_number(id, url), *(_run("  " + p) for p in parts)]
    for i, p in enumerate(prs):
        inlines += [_run(", " if i else "  (PR "), _number(p["pr_id"], p["url"])]
    if prs:
        inlines.append(_run(")"))
    return {"type": "RichTextBlock", "inlines": inlines}


def _age(created_at: datetime, now: datetime) -> str:
    days = (now - created_at).days
    return "opened today" if days < 1 else f"open {_plural(days, 'day')}"


def build_messages(gaps: Gaps, *, now: datetime, tz: str, max_age_days: int, unread: Sequence[str] = (), failed_items: int = 0, max_bytes: int = 27000) -> list[dict]:
    prs, tickets = gaps.prs_without_ticket, gaps.tickets_missing
    title = _heading(now, tz)
    intro = []
    if prs or tickets:
        intro.append(_block(f"{_plural(len(prs), 'PR')}, {_plural(len(tickets), 'ticket')} need attention"))
    if unread:
        intro.append(_block(f"Warning: could not read {', '.join(unread)}. This list is incomplete.", color="Warning"))
    if failed_items:
        intro.append(_block(f"Warning: {_plural(failed_items, 'item')} could not be refreshed, so this list may be incomplete.", color="Warning"))
    if not intro and not gaps.unchecked:
        intro.append(_block("All open PRs have tickets, and all tickets have points and due dates."))

    sections = [
        ("PRs without a ticket", [_row(p["pr_id"], p["url"], ("Draft: " if p["is_draft"] else "") + _short(p["title"]), p["author"] or "unknown author", _age(p["created_at"], now)) for p in prs]),
        ("Tickets missing details", [_row(m.ticket["id"], m.ticket["url"], _short(m.ticket["title"]), m.ticket["assignee"] or "unassigned",
                                          ", ".join("no " + x for x in m.missing), prs=m.prs) for m in tickets]),
        ("Could not check these tickets", [_row(u.ticket_id, u.url, prs=u.prs) for u in gaps.unchecked]),
    ]
    groups = []  # (heading blocks to repeat on a new page, block)
    for name, rows in sections:
        heading = [_block(name, weight="Bolder", separator=True)]
        groups += [(heading, row) for row in rows]
    skipped = []
    if gaps.old_prs:
        skipped.append(f"{_plural(gaps.old_prs, 'open PR')} older than {max_age_days} days")
    if gaps.old_tickets:
        skipped.append(f"{_plural(gaps.old_tickets, 'in-progress ticket')} unchanged for {max_age_days} days")
    if skipped:
        groups.append(([], _block(f"Not checked: {', '.join(skipped)}.", isSubtle=True, separator=True)))

    limit = max_bytes - 20  # room for the " (1/2)" added to the title below
    pages, page, current = [], [_title(title), *intro], None
    for heading, block in groups:
        add = [block] if heading is current else [*heading, block]
        if len(encode(_message(page + add))) > limit:
            pages.append(page)
            page = [_title(title), *heading, block]
        else:
            page += add
        current = heading
    pages.append(page)
    if len(pages) > 1:
        for i, p in enumerate(pages, 1):
            p[0] = _title(f"{title} ({i}/{len(pages)})")
    return [_message(p) for p in pages]


def build_failure_message(*, now: datetime, tz: str, reason: str) -> dict:
    return _message([_title(_heading(now, tz)), _block("Today's ticket check could not run. It will retry every 30 minutes.", color="Attention"),
                     {"type": "RichTextBlock", "inlines": [{"type": "TextRun", "text": reason[:200]}]}])


def _plain(name: str) -> str:
    """Mentions only work in a TextBlock, which reads markdown and <at> tags."""
    return re.sub(r"[<>\[\]()*_`~#|\\]", "", name).strip() or "someone"


def _open(url: str | None) -> list[dict]:
    return [{"type": "Action.OpenUrl", "title": "Open in Azure DevOps", "url": url}] if url else []


def build_review_request(pr: dict, people: Sequence[tuple[str, str | None]]) -> dict:
    """people: (name, sign-in address or None if unknown), freest first."""
    names, entities = [], []
    for name, address in people:
        name = _plain(name)
        if address:
            entities.append({"type": "mention", "text": f"<at>{name}</at>", "mentioned": {"id": address, "name": name}})
        names.append(f"<at>{name}</at>" if address else name)
    return _message([
        _title("PR ready for review"),
        _row(pr["pr_id"], pr["url"], _short(pr["title"])),
        {"type": "RichTextBlock", "inlines": [_run(f"{pr['author'] or 'unknown author'}  {pr['project']} / {pr['repo']}")]},
        _block(f"{', '.join(names)}: could you review this?" if names else "Who can review this?"),
    ], entities=entities, actions=_open(pr["url"]))


def build_ticket_comment(ticket: dict, author: str | None, text: str, at: datetime) -> dict:
    text = text if len(text) <= COMMENT_MAX else text[:COMMENT_MAX - 1] + "…"
    return _message([
        _title(f"New comment on {_plain(ticket['type'] or 'ticket')}"),
        _row(ticket["id"], ticket["url"], _short(ticket["title"]), ticket["project"]),
        {"type": "RichTextBlock", "inlines": [{**_run(author or "unknown author"), "weight": "Bolder"}]},
        {"type": "RichTextBlock", "inlines": [_run(text or "(no text)")]},
    ], actions=_open(ticket["url"]))
