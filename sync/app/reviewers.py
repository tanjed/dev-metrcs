"""Who is freest to review a PR. No I/O here."""
from collections.abc import Collection, Mapping, Sequence
from datetime import UTC, datetime

from .gaps import BOT

NEVER = datetime.min.replace(tzinfo=UTC)


def eligible(names: Collection[str], author: str | None, away: Collection[str]) -> list[str]:
    skip = {n.lower() for n in away} | {(author or "").lower()}
    return sorted(n for n in set(names) if n and n.lower() not in skip and not BOT.search(n))


def choose(names: Collection[str], *, author: str | None, in_hand: Mapping[str, Sequence[float | None]], last_asked: Mapping[str, datetime],
           away: Collection[str], count: int) -> list[str]:
    """No ticket in hand first, then fewest points, fewest tickets, asked longest ago.

    in_hand: the points of each ticket in progress. A ticket without points counts as an average one, so that skipping the estimate does not make anyone look free.
    """
    known = [float(p) for points in in_hand.values() for p in points if p is not None]
    average = sum(known) / len(known) if known else 1.0

    def load(name: str):
        points = in_hand.get(name, ())
        return bool(points), sum(average if p is None else float(p) for p in points), len(points), last_asked.get(name, NEVER), name
    return sorted(eligible(names, author, away), key=load)[:count]
