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
from pydantic import BaseModel
from pydantic_ai import Agent
from pydantic_ai.models import Model
from pydantic_ai.usage import UsageLimits

from .ai_review import model_settings
from .gaps import BOT

MAX_TEXT, PER_REQUEST, PER_RUN = 2000, 40, 400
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


class Grades(BaseModel):
    grades: list[Grade]


def scrub(text: str, names: Sequence[str]) -> str:
    for name in sorted(filter(None, names), key=len, reverse=True):
        text = re.sub(rf"(?<![\w@]){re.escape(name)}(?!\w)", "[NAME]", text, flags=re.I)
    for pattern, label in ((r"```.*?(```|\Z)", "[CODE_BLOCK]"), (r"https?://\S+", "[URL]"), (r"[\w.+-]+@[\w-]+\.[\w.-]+", "[EMAIL]"), (r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[IP]"),
                           (r"@<[^>]*>|@[\w.-]+", "[MENTION]")):
        text = re.sub(pattern, label, text, flags=re.S)
    return " ".join(text.split())[:MAX_TEXT]


def build_grader(model: Model | str, prompt: str, rubric: Rubric, effort: str = "low") -> Agent[None, Grades]:
    return Agent(model, output_type=Grades, instructions=f"{prompt}\n\nRubric:\n{rubric.text}", model_settings=model_settings(model, effort, 16_000), retries=2)


class Grader:
    def __init__(self, *, store, agent: Agent[None, Grades], rubric: Rubric, model: str, now: Callable[[], datetime] = lambda: datetime.now(UTC), log: Callable[[str], None] = print):
        self._store, self._agent, self._rubric, self._model, self._now, self._log = store, agent, rubric, model, now, log

    def run(self) -> int:
        """Grade comments that have no grade yet; what fails is tried again on the next run."""
        by_pr, done = defaultdict(list), 0
        for row in self._store.ungraded_comments(self._now() - LOOKBACK, PER_RUN):
            if not BOT.search(row["author"] or ""):
                by_pr[row["pr_id"]].append(row)
        for pr_id, rows in by_pr.items():
            for i in range(0, len(rows), PER_REQUEST):
                try:
                    grades = self._grade(rows[i:i + PER_REQUEST])
                    self._store.add_grades(grades)
                    done += len(grades)
                except Exception as e:
                    self._log(f"ERROR grading comments of PR {pr_id}: {type(e).__name__}: {str(e)[:200]}")
        return done

    def _grade(self, rows: list[dict]) -> list[dict]:
        names = sorted({n for r in rows for n in (r["author"], r["pr_author"]) if n})
        alias = {n: f"REVIEWER_{i}" for i, n in enumerate(names, 1)}
        by_id = {f"c{i}": r for i, r in enumerate(rows, 1)}
        request = {"files_changed": rows[0]["files_changed"], "status": rows[0]["status"],
                   "comments": [{"id": i, "reviewer": alias.get(r["author"], "REVIEWER"), "text": scrub(r["body"], names)} for i, r in by_id.items()]}
        answer = self._agent.run_sync(json.dumps(request, ensure_ascii=False), usage_limits=UsageLimits(request_limit=4)).output
        first = {}
        for g in answer.grades:
            if g.id in by_id:
                first.setdefault(g.id, g)
        return [{**{k: by_id[i][k] for k in ("pr_id", "thread_id", "comment_id")}, "tier": g.tier, "weight": self._rubric.weights[g.tier],
                 "tags": ",".join([t for t in g.tags if t in self._rubric.tags][:2]), "rationale": g.rationale[:500], "model": self._model, "graded_at": self._now()} for i, g in first.items()]
