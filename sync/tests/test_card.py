import json
import re
from datetime import UTC, datetime, timedelta

from app.card import build_failure_message, build_messages
from app.gaps import Gaps, MissingDetails, Unchecked

TZ = "Asia/Dhaka"
NOW = datetime(2026, 12, 24, 2, tzinfo=UTC)
TITLE = "Daily ticket check: Thu 24 Dec"
CLEAR = "All open PRs have tickets, and all tickets have points and due dates."


def pr(id, days=3, **o): return {"pr_id": id, "title": "Fix invoice rounding", "author": "Rahim", "is_draft": 0, "created_at": NOW - timedelta(days=days), "url": f"https://x/pr/{id}", **o}
def tk(id, **o): return {"id": id, "title": "Invoice totals", "assignee": "Rahim", "url": f"https://x/wi/{id}", **o}
def build(prs=(), tickets=(), unchecked=(), old_prs=0, old_tickets=0, now=NOW, **o):
    return build_messages(Gaps(list(prs), list(tickets), list(unchecked), old_prs, old_tickets), now=now, tz=TZ, max_age_days=45, **o)
def body(m): return m["attachments"][0]["content"]["body"]
def text(b): return "".join(i["text"] for i in b["inlines"]) if b["type"] == "RichTextBlock" else b["text"]
def lines(msgs): return [text(b) for m in msgs for b in body(m)]
def size(m): return len(json.dumps(m, ensure_ascii=False).encode())


def test_full_message():
    msgs = build([pr(4312), pr(4320, 1, title="new export screen", author="Karim", is_draft=1), pr(4321, 0)],
                 [MissingDetails(tk(881), ["points", "due date"], [pr(4298)]), MissingDetails(tk(902), ["due date"], [])],
                 [Unchecked(77, "https://x/wi/77", [pr(1), pr(2)])], old_prs=350, old_tickets=490)
    assert lines(msgs) == [
        TITLE,
        "3 PRs, 2 tickets need attention",
        "PRs without a ticket",
        "#4312  Fix invoice rounding  Rahim  open 3 days",
        "#4320  Draft: new export screen  Karim  open 1 day",
        "#4321  Fix invoice rounding  Rahim  opened today",
        "Tickets missing details",
        "#881  Invoice totals  Rahim  no points, no due date  (PR #4298)",
        "#902  Invoice totals  Rahim  no due date",
        "Could not check these tickets",
        "#77  (PR #1, #2)",
        "Not checked: 350 open PRs older than 45 days, 490 in-progress tickets unchanged for 45 days.",
    ]
    assert msgs[0]["type"] == "message"
    assert msgs[0]["attachments"][0]["contentType"] == "application/vnd.microsoft.card.adaptive"


def test_singular_and_empty_sections_omitted():
    got = lines(build([pr(1)], [MissingDetails(tk(2), ["points"], [])], old_prs=1))
    assert got[1] == "1 PR, 1 ticket need attention"
    assert got[-1] == "Not checked: 1 open PR older than 45 days."
    assert "Could not check these tickets" not in got


def test_all_clear():
    assert lines(build()) == [TITLE, CLEAR]


def test_partial_sync_warns_instead_of_all_clear():
    assert lines(build(failed_items=1)) == [TITLE, "Warning: 1 item could not be refreshed, so this list may be incomplete."]
    assert lines(build([pr(1)], failed_items=2))[2] == "Warning: 2 items could not be refreshed, so this list may be incomplete."


def test_unchecked_tickets_alone_are_not_all_clear():
    assert CLEAR not in lines(build(unchecked=[Unchecked(77, None, [pr(1)])]))


def test_date_uses_the_configured_timezone():
    assert lines(build(now=datetime(2026, 12, 23, 20, tzinfo=UTC)))[0] == TITLE


def test_links_and_fallbacks():
    [m] = build([pr(1), pr(2, url=None, author=None)], [MissingDetails(tk(3, assignee=None, title=None), ["points"], [])])
    rows = [b for b in body(m) if b["type"] == "RichTextBlock"]
    assert rows[0]["inlines"][0]["selectAction"] == {"type": "Action.OpenUrl", "url": "https://x/pr/1"}
    assert "selectAction" not in rows[1]["inlines"][0]
    assert "unknown author" in text(rows[1]) and "(no title)  unassigned" in text(rows[2])


def test_titles_are_literal_and_cut_to_80_characters():
    evil = "**x** [a](http://b)"
    [m] = build([pr(1, title=evil), pr(2, title="y" * 200)])
    assert any(evil in i["text"] for b in body(m) if b["type"] == "RichTextBlock" for i in b["inlines"])
    assert not any(evil in b["text"] for b in body(m) if b["type"] == "TextBlock")
    assert len(re.search("y+…", lines([m])[4]).group()) == 80


def test_long_lists_split_without_losing_or_repeating():
    msgs = build([pr(1000 + i, title="বাংলা " * 12) for i in range(400)])
    assert len(msgs) > 1 and all(size(m) <= 27000 for m in msgs)
    assert [int(m.group(1)) for line in lines(msgs) if (m := re.match(r"#(\d+)", line))] == list(range(1000, 1400))
    assert [text(body(m)[0]) for m in msgs] == [f"{TITLE} ({i + 1}/{len(msgs)})" for i in range(len(msgs))]


def test_failure_message():
    assert lines([build_failure_message(now=NOW, tz=TZ, reason="z" * 300)]) == [
        TITLE, "Today's ticket check could not run. It will retry every 30 minutes.", "z" * 200]


def test_every_number_links_to_azure():
    [m] = build(tickets=[MissingDetails(tk(3), ["points"], [pr(1), pr(2)])], unchecked=[Unchecked(77, "https://x/wi/77", [pr(4)])])
    links = {i["text"]: i["selectAction"]["url"] for b in body(m) if b["type"] == "RichTextBlock" for i in b["inlines"] if "selectAction" in i}
    assert links == {"#3": "https://x/wi/3", "#1": "https://x/pr/1", "#2": "https://x/pr/2", "#77": "https://x/wi/77", "#4": "https://x/pr/4"}


def test_unread_parts_are_named_and_never_all_clear():
    got = lines(build(unread=["PRs of P/bus", "tickets of Q"]))
    assert got == [TITLE, "Warning: could not read PRs of P/bus, tickets of Q. This list is incomplete."]


def request(people, **o):
    from app.card import build_review_request
    return build_review_request({**pr(5, title="Fix *rounding*"), "repo": "shop", "project": "Core", "files_changed": 0, **o}, people)["attachments"][0]["content"]


def test_review_request_mentions_people_by_address():
    card = request([("Ann B", "ann@acme.com"), ("Bo", None)])
    assert card["msteams"]["entities"] == [{"type": "mention", "text": "<at>Ann B</at>", "mentioned": {"id": "ann@acme.com", "name": "Ann B"}}]
    assert card["msteams"]["width"] == "Full"
    ask = [b for b in card["body"] if "<at>" in b.get("text", "")][0]["text"]
    assert ask == "<at>Ann B</at>, Bo: could you review this?"
    assert "Fix *rounding*" in [text(b) for b in card["body"]][1]
    assert card["actions"][0]["url"] == "https://x/pr/5"


def test_a_name_cannot_break_out_of_the_mention_or_add_markdown():
    card = request([("</at>[x](http://evil)<at>", "a@b.c"), ("[y](http://evil)", None)])
    ask = [b for b in card["body"] if "<at>" in b.get("text", "")][0]["text"]
    assert ask.count("<at>") == 1 and "](" not in ask


def test_nobody_free_still_asks_for_a_review():
    assert "Who can review this?" in [text(b) for b in request([])["body"]]


def test_ticket_comment_card():
    from app.card import build_ticket_comment
    card = build_ticket_comment(tk(7, type="Bug", project="Core"), "Karim", "a" * 3000 + "\n**b**", NOW)["attachments"][0]["content"]
    shown = [text(b) for b in card["body"]]
    assert shown[0] == "New comment on Bug" and "#7  Invoice totals  Core" in shown[1] and shown[2].startswith("Karim")
    assert len(shown[3]) <= 1000 and card["body"][3]["type"] == "RichTextBlock"
