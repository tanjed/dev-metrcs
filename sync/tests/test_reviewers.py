from datetime import UTC, datetime

from app.reviewers import choose


def at(d): return datetime(2026, 12, d, tzinfo=UTC)


def pick(names, in_hand=None, asked=None, away=(), author="Author", count=2):
    return choose(names, author=author, in_hand=in_hand or {}, last_asked=asked or {}, away=away, count=count)


def test_no_ticket_in_hand_comes_first_then_fewest_points():
    hand = {"Big": [8], "Small": [2], "Mid": [3, 2]}
    assert pick(["Big", "Small", "Mid", "Idle"], hand, count=4) == ["Idle", "Small", "Mid", "Big"]


def test_a_ticket_with_zero_points_is_still_a_ticket_in_hand():
    assert pick(["Zero", "Idle"], {"Zero": [0]}) == ["Idle", "Zero"]


def test_missing_points_count_as_an_average_ticket_not_as_free_time():
    # known tickets average 4, so one ticket without points is 4 and beats 5 but not 3
    assert pick(["Unknown", "Five", "Three"], {"Unknown": [None], "Five": [5], "Three": [3]}, count=3) == ["Three", "Unknown", "Five"]
    assert pick(["Two", "One"], {"Two": [None, None], "One": [None]}) == ["One", "Two"]


def test_equal_load_goes_to_whoever_was_asked_longest_ago():
    assert pick(["A", "B", "C"], asked={"A": at(3), "B": at(1)}, count=3) == ["C", "B", "A"]


def test_never_the_author_a_bot_or_somebody_away():
    assert pick(["author", "Dependabot", "Away Dev", "Dev"], away=["away dev"]) == ["Dev"]
    assert pick(["Author"]) == []
