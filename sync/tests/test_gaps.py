from datetime import UTC, datetime

from app.gaps import find_gaps

NOW = datetime(2026, 12, 30, tzinfo=UTC)


def day(n, month=12): return datetime(2026, month, n, tzinfo=UTC)
def pr(id, **o): return {"pr_id": id, "title": f"t{id}", "author": "Alice", "is_draft": 0, "created_at": day(id), "url": f"https://dev.azure.com/o/P/_git/r/pullrequest/{id}", **o}
def ticket(id, **o): return {"id": id, "title": f"w{id}", "assignee": "Bob", "state_category": "DOING", "points": 3, "due_date": day(20), "url": "w", "changed_at": day(20), **o}
def link(wi, pr_id): return {"work_item_id": wi, "pr_id": pr_id}


def find(prs=(), links=(), tickets=(), unreadable=(), old_doing=()):
    return find_gaps(prs=list(prs), links=list(links), tickets=list(tickets), unreadable=list(unreadable), old_doing=list(old_doing), now=NOW, max_age_days=45)


def pr_ids(prs): return [p["pr_id"] for p in prs]
def missing(g): return [(m.ticket["id"], m.missing) for m in g.tickets_missing]


def test_each_ticket_appears_once_with_all_its_prs():
    g = find([pr(1), pr(2)], [link(10, 1), link(10, 2), link(11, 1)], [ticket(10, points=None, due_date=None), ticket(11, points=0)])
    assert g.prs_without_ticket == []
    assert missing(g) == [(10, ["points", "due date"])]
    assert pr_ids(g.tickets_missing[0].prs) == [1, 2]


def test_names_only_the_missing_detail():
    assert missing(find(tickets=[ticket(2, due_date=None), ticket(1, points=None)])) == [(1, ["points"]), (2, ["due date"])]


def test_prs_without_ticket_include_drafts_oldest_first():
    assert pr_ids(find([pr(5), pr(3, is_draft=1)]).prs_without_ticket) == [3, 5]


def test_link_to_an_epic_or_removed_item_is_not_a_ticket():
    assert pr_ids(find([pr(1)], [link(77, 1)]).prs_without_ticket) == [1]


def test_unreadable_ticket_is_unchecked_never_missing():
    g = find([pr(1)], [link(77, 1)], unreadable=[77])
    assert (g.prs_without_ticket, g.tickets_missing) == ([], [])
    assert [(u.ticket_id, u.url, pr_ids(u.prs)) for u in g.unchecked] == [(77, "https://dev.azure.com/o/P/_workitems/edit/77", [1])]
    assert find(unreadable=[77]).unchecked == []  # linked only to closed PRs


def test_bot_prs_are_ignored():
    g = find([pr(1, author="Azure-Pipelines"), pr(2, author="Project Collection Build Service (x)"), pr(3, author=None)])
    assert pr_ids(g.prs_without_ticket) == [3]


def test_without_a_pr_only_in_progress_tickets_are_checked():
    states = {1: "TODO", 2: "DONE", 3: "DONE", 4: "TODO", 5: "DOING"}
    g = find([pr(1)], [link(3, 1), link(4, 1)], [ticket(i, points=None, state_category=s) for i, s in states.items()])
    assert [i for i, _ in missing(g)] == [3, 4, 5]


def test_prs_past_the_age_limit_are_counted_not_listed():
    old, edge = pr(8, created_at=day(14, 11)), pr(9, created_at=day(15, 11))  # 46 and 45 days
    g = find([old, edge], [link(10, 8)], [ticket(10, points=None, state_category="TODO")])
    assert pr_ids(g.prs_without_ticket) == [9]
    assert g.old_prs == 1 and missing(g) == []


def test_forgotten_in_progress_tickets_are_counted_once_not_listed():
    old = {"points": None, "changed_at": day(1, 10)}
    g = find([pr(1)], [link(11, 1)], [ticket(10, **old), ticket(11, **old)], old_doing=[10, 11, 12])
    assert [i for i, _ in missing(g)] == [11]  # an open PR makes it current again
    assert g.old_tickets == 2  # 10 and 12


def test_people_whose_name_contains_bot_are_not_bots():
    from app.gaps import BOT
    assert not [n for n in ("Greg Abbott", "Ann Talbot", "Louis Botha") if BOT.search(n)]
    assert all(BOT.search(n) for n in ("Dependabot", "SonarQube Bot", "renovate[bot]", "MergeBot", "Build Pipeline", "Project Collection Build Service (x)"))
