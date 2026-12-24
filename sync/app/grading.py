"""AI grading of human review comments. Only scrubbed text leaves: no names, numbers, links or code."""
import json
import re
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.usage import RunUsage, UsageLimits

from .ai_chain import is_outage
from .ai_review import model_settings
from .gaps import BOT

MAX_TEXT, PER_REQUEST, PER_RUN = 2000, 20, 400
MAX_REPLIES, MAX_REPLY = 5, 600
LOOKBACK = timedelta(days=45)


@dataclass(frozen=True)
class Rubric:
    weights: dict[str, float]
    tags: list[str]
    text: str


def load_rubric(path: Path) -> Rubric:
    raw = yaml.safe_load(Path(path).read_text())
    tiers = raw["review_quality_tiers"]
    lines = [f"- {k}: {t['label']}. {t['criteria']}" for k, t in tiers.items()]
    return Rubric({k: t["weight"] for k, t in tiers.items()}, raw["tags"], "\n".join([*lines, f"Tags: {', '.join(raw['tags'])}"]))


class Grade(BaseModel):
    id: str
    tier: Literal["L0", "L1", "L2", "L3", "L4"]
    tags: list[str]
    rationale: str
    rejected: bool = Field(default=False, description="True only if somebody else's reply says that this comment is wrong or does not apply, and gives a proper reason")


class Grades(BaseModel):
    grades: list[Grade]


def scrub(text: str, names: Sequence[str]) -> str:
    """Known names (also a first or last name alone), code, links and addresses become placeholders."""
    text = re.sub(r"```.*?(```|\Z)", "[CODE_BLOCK]", text, flags=re.S)
    text = re.sub(r"(?:^(?: {4}|\t).*(?:\n|\Z))+", "[CODE_BLOCK]\n", text, flags=re.M)
    text = re.sub(r"`[^`\n]+`", "[CODE]", text)
    full = {n for n in names if n}
    parts = {p for n in full for p in re.split(r"[\s.,()]+", n) if len(p) >= 3}
    for name in sorted(full | parts, key=len, reverse=True):
        text = re.sub(rf"(?<![\w@]){re.escape(name)}(?!\w)", "[NAME]", text, flags=re.I)
    for pattern, label in ((r"https?://\S+", "[URL]"), (r"[\w.+-]+@[\w-]+\.[\w.-]+", "[EMAIL]"), (r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[IP]"),
                           (r"@<[^>]*>|@[\w.-]+", "[MENTION]")):
        text = re.sub(pattern, label, text, flags=re.S)
    return " ".join(text.split())[:MAX_TEXT]


def build_grader(model: Model | str, prompt: str, rubric: Rubric, effort: str = "low") -> Agent[None, Grades]:
    return Agent(model, output_type=Grades, instructions=f"{prompt}\n\nRubric:\n{rubric.text}", model_settings=model_settings(model, effort, 8_000), retries=2)


def grade(agent: Agent[None, Grades], request: str, *, usage: RunUsage) -> Grades:
    return agent.run_sync(request, usage_limits=UsageLimits(request_limit=4), usage=usage).output


class Grader:
    def __init__(self, *, store, run: Callable[..., tuple[Grades, str]], rubric: Rubric, now: Callable[[], datetime] = lambda: datetime.now(UTC), log: Callable[[str], None] = print):
        self._store, self._run, self._rubric, self._now, self._log = store, run, rubric, now, log
        self.interrupted = False  # the last run stopped early because no AI was available

    def run(self) -> int:
        """Grade comments that have no grade yet; what fails is tried again on the next run."""
        by_pr, done, self.interrupted = defaultdict(list), 0, False
        for row in self._store.ungraded_comments(self._now() - LOOKBACK, PER_RUN):
            by_pr[row["pr_id"]].append(row)
        for pr_id, rows in by_pr.items():
            for i in range(0, len(rows), PER_REQUEST):
                try:
                    grades = self._grade(rows[i:i + PER_REQUEST])
                    self._store.add_grades(grades)
                    done += len(grades)
                except Exception as e:
                    if is_outage(e):
                        self._log(f"no AI is available, grading goes on later: {str(e)[:200]}")
                        self.interrupted = True
                        return done
                    self._log(f"ERROR grading comments of PR {pr_id}: {type(e).__name__}: {str(e)[:200]}")
        return done

    def _grade(self, rows: list[dict]) -> list[dict]:
        alias = {n: f"REVIEWER_{i}" for i, n in enumerate(sorted({r["author"] for r in rows if r["author"]}), 1)}
        names = {n for r in rows for n in (r["author"], r["pr_author"]) if n} | set(self._store.known_names())
        by_id = {f"c{i}": r for i, r in enumerate(rows, 1)}
        replies = self._replies(rows, names, alias)
        request = {"files_changed": rows[0]["files_changed"], "status": rows[0]["status"],
                   "comments": [{"id": i, "reviewer": alias.get(r["author"], "REVIEWER"), "text": scrub(r["body"], names), "replies": replies[i]} for i, r in by_id.items()]}
        answer, model = self._run(json.dumps(request, ensure_ascii=False), usage=RunUsage())
        first = {}
        for g in answer.grades:
            if g.id in by_id:
                first.setdefault(g.id, g)
        return [{**{k: by_id[i][k] for k in ("pr_id", "thread_id", "comment_id")}, "tier": g.tier, "weight": 0 if g.rejected and replies[i] else self._rubric.weights[g.tier],
                 "rejected": int(g.rejected and bool(replies[i])), "replies": by_id[i]["replies"],
                 "tags": ",".join([t for t in g.tags if t in self._rubric.tags][:2]), "rationale": g.rationale[:500], "model": model, "graded_at": self._now()} for i, g in first.items()]

    def _replies(self, rows: list[dict], names: Sequence[str], alias: dict[str, str]) -> dict[str, list[dict]]:
        """What others answered after each comment."""
        said, found = self._store.thread_comments(rows[0]["pr_id"]), {}
        for i, r in enumerate(rows, 1):
            later = [c for c in said if c["thread_id"] == r["thread_id"] and c["comment_id"] > r["comment_id"] and c["author"] != r["author"] and not BOT.search(c["author"] or "")]
            found[f"c{i}"] = [{"by": "PR_AUTHOR" if c["author"] == r["pr_author"] else alias.get(c["author"], "OTHER"), "text": scrub(c["body"] or "", names)[:MAX_REPLY]} for c in later[:MAX_REPLIES]]
        return found
