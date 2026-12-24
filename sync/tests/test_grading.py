from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from app.grading import Grader, build_grader, load_rubric, scrub

NOW = datetime(2026, 12, 24, 5, tzinfo=UTC)
CONFIG = Path(__file__).parents[2] / "config"
RUBRIC = load_rubric(CONFIG / "review_rubric.yaml")


def test_scrub_removes_code_links_addresses_and_names():
    text = "Hi Ann Bee, see https://x.y/z?a=1 or a.b@c.com 10.0.0.1 @<1A2B-3C> @karim\n```sql\nSELECT secret\n``` why?"
    assert scrub(text, ["Ann Bee"]) == "Hi [NAME], see [URL] or [EMAIL] [IP] [MENTION] [MENTION] [CODE_BLOCK] why?"
    assert len(scrub("x" * 9000, [])) == 2000


def test_rubric_is_read_from_the_shared_file():
    assert RUBRIC.weights == {"L0": 0, "L1": 0.5, "L2": 1, "L3": 3, "L4": 8} and "security" in RUBRIC.tags


def comment(id, author="Karim", pr=5, body="This leaks a connection", pr_author="Rahim"):
    return {"pr_id": pr, "thread_id": 1, "comment_id": id, "author": author, "body": body, "pr_author": pr_author, "files_changed": 3, "status": "OPEN", "replies": 0}


class Store:
    def __init__(self, *rows): self.rows, self.grades = list(rows), []
    def ungraded_comments(self, since, limit): return self.rows[:limit]
    threads = []
    def thread_comments(self, pr_id): return self.threads
    def known_names(self): return ["Karim Khan", "Tanjed Ahmed"]
    def add_grades(self, rows): self.grades += rows


def grader(store, answer, seen=None):
    def call(messages, info):
        if seen is not None: seen.append((str(messages), info.instructions))
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {"grades": answer})])
    agent = build_grader(FunctionModel(call), (CONFIG / "grade_prompt.md").read_text(), RUBRIC)
    return Grader(store=store, run=lambda text, *, usage: (agent.run_sync(text, usage=usage).output, "m"), rubric=RUBRIC, now=lambda: NOW, log=lambda m: None)


def grade(id, tier="L4", tags=("correctness",)): return {"id": id, "tier": tier, "tags": list(tags), "rationale": "Points at a leak."}


def test_grades_are_stored_with_their_weight():
    store = Store(comment(1), comment(2, body="LGTM"))
    assert grader(store, [grade("c1"), grade("c2", "L0", [])]).run() == 2
    assert [(g["comment_id"], g["tier"], g["weight"]) for g in store.grades] == [(1, "L4", 8), (2, "L0", 0)]
    assert store.grades[0]["tags"] == "correctness" and store.grades[0]["graded_at"] == NOW


def test_people_and_numbers_are_not_sent():
    seen = []
    grader(Store(comment(8123, body="Rahim should ask Karim")), [grade("c1")], seen).run()
    messages, instructions = seen[0]
    assert "Karim" not in messages and "Rahim" not in messages and "8123" not in messages
    assert "L4" in instructions and "race condition" in instructions


def test_unknown_or_missing_ids_and_bots():
    store = Store(comment(1), comment(2), comment(3, author="Build Pipeline"))
    assert grader(store, [grade("c1"), grade("c9"), grade("c1", "L1")]).run() == 1
    assert [g["comment_id"] for g in store.grades] == [1]


def test_unknown_tags_are_left_out():
    store = Store(comment(1))
    grader(store, [grade("c1", tags=["correctness", "made-up"])]).run()
    assert store.grades[0]["tags"] == "correctness"


def test_one_failing_pr_does_not_stop_the_others():
    store = Store(comment(1, pr=5), comment(2, pr=6))
    g = grader(store, [grade("c1")])
    real, calls = g._grade, []
    def flaky(rows):
        calls.append(rows)
        if len(calls) == 1: raise ConnectionError("overloaded")
        return real(rows)
    g._grade = flaky
    assert g.run() == 1 and store.grades[0]["pr_id"] == 6


def test_scrub_removes_parts_of_names_and_inline_or_indented_code():
    names = ["Rahim Uddin", "Karim Khan", "Md Ali"]
    assert scrub('Rahim, ask Karim Khan why `password = "x"` is here, Md\n    return SECRET\nalignment', names) == "[NAME], ask [NAME] why [CODE] is here, Md [CODE_BLOCK] alignment"


def test_people_mentioned_but_not_in_the_thread_are_removed_too():
    seen = []
    grader(Store(comment(1, body="ask Tanjed")), [grade("c1")], seen).run()
    assert "Tanjed" not in seen[0][0]


def test_an_outage_stops_the_run_and_asks_for_another_one_soon():
    from pydantic_ai.exceptions import ModelHTTPError
    calls = []
    def down(text, *, usage): calls.append(1); raise ModelHTTPError(429, "m")
    g = Grader(store=Store(comment(1, pr=5), comment(2, pr=6)), run=down, rubric=RUBRIC, now=lambda: NOW, log=lambda m: None)
    assert g.run() == 0 and g.interrupted and len(calls) == 1
    ok = grader(Store(comment(1)), [grade("c1")]); ok.run()
    assert not ok.interrupted


def thread(*said): return [{"thread_id": 1, "comment_id": i, "author": a, "body": b} for i, (a, b) in enumerate(said, 1)]


def rejecting(store, seen=None): return grader(store, [{**grade("c1", "L3"), "rejected": True}], seen)


def test_a_comment_rejected_with_a_reason_keeps_its_tier_but_has_no_weight():
    s, seen = Store({**comment(1), "replies": 1}), []
    s.threads = thread(("Karim", "Remove this check"), ("Rahim", "Not valid, Tanjed: the API can return null here"))
    rejecting(s, seen).run()
    assert (s.grades[0]["tier"], s.grades[0]["weight"], s.grades[0]["rejected"], s.grades[0]["replies"]) == ("L3", 0, 1, 1)
    assert "PR_AUTHOR" in seen[0][0] and "the API can return null here" in seen[0][0] and "Rahim" not in seen[0][0] and "Tanjed" not in seen[0][0]


def test_only_somebody_else_can_reject_a_comment():
    for said in ([("Karim", "Remove this")], [("Karim", "Remove this"), ("Karim", "Never mind, wrong")], [("Rahim", "It is needed"), ("Karim", "Remove this")], [("Karim", "Remove this"), ("SonarQube Bot", "invalid")]):
        s = Store(comment(len(said) if said[0][0] == "Rahim" else 1)); s.threads = thread(*said)
        rejecting(s).run()
        assert (s.grades[0]["weight"], s.grades[0]["rejected"]) == (3, 0)


def test_the_rubric_asks_for_a_reason():
    tiers = {l[2:4]: l for l in RUBRIC.text.splitlines() if l.startswith("- L")}
    assert "does not say why" in tiers["L2"] and "reason" in tiers["L3"]
