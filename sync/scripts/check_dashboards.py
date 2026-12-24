"""Runs every dashboard query against the real MySQL with known rows in a transaction that is rolled back. From the repository root:
docker compose run --rm --no-deps -v "$PWD/sync/scripts:/app/scripts:ro" -v "$PWD/grafana/dashboards:/dashboards:ro" azure-sync python scripts/check_dashboards.py
"""
import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.db import Db

db, now, ID = Db(os.environ), datetime.now(UTC).replace(tzinfo=None), 9_100_000
start, end = now - timedelta(days=30), now + timedelta(hours=1)


def expand(sql: str) -> str:
    sql = re.sub(r"\$__timeFilter\(([^)]+)\)", rf"\1 BETWEEN '{start}' AND '{end}'", sql)
    sql = re.sub(r"\$__timeGroupAlias\(([^,]+),[^)]*\)", r"\1 AS time", sql)
    sql = re.sub(r"\$__timeGroup\(([^,]+),[^)]*\)", r"\1", sql)
    return sql.replace("$__timeFrom()", f"'{start}'").replace("$__timeTo()", f"'{end}'")


class Undo(Exception):
    pass


results = {}
try:
    with db._transaction() as c:
        def add(table, **row): c.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join(['%s'] * len(row))})", list(row.values()))
        day = now - timedelta(days=2)
        for i, (author, first) in enumerate([("Zz Ann", None), ("Zz Bo", day)], 1):
            add("pr", pr_id=ID + i, repo="r", project="p", title="t", author=author, status="OPEN", is_draft=0, created_at=day, first_review_at=first, synced_at=now, url="u")
        for i, (who, points, state, kind) in enumerate([("Zz Ann", 5, "DONE", "Task"), ("Zz Ann", None, "DONE", "Task"), ("Zz Ann", 3, "DONE", "Bug"), ("Zz Bo", 2, "DOING", "Task")], 1):
            add("work_item", id=ID + i, project="p", type=kind, title="t", assignee=who, state=state, state_category=state, points=points, activated_at=day, changed_at=day,
                closed_at=day if state == "DONE" else None, synced_at=now, url="u")
        for i, (who, pr, tier, weight) in enumerate([("Zz Bo", 1, "L4", 5), ("Zz Bo", 1, "L0", 0), ("Zz Bo", 1, "L3", 3), ("Zz Bo", 2, "L4", 5), ("Zz Ann", 2, "L4", 5)], 1):  # the 4th is on Bo's own PR
            add("pr_comment", pr_id=ID + pr, thread_id=i, comment_id=1, author=who, created_at=day, body="b")
            add("comment_grade", pr_id=ID + pr, thread_id=i, comment_id=1, tier=tier, weight=weight, tags="", rationale="", model="m", graded_at=now)
        for i in range(10, 30):  # twenty small comments on one PR count for 3 points, not 20
            add("pr_comment", pr_id=ID + 1, thread_id=i, comment_id=1, author="Zz Bo", created_at=day, body="b")
            add("comment_grade", pr_id=ID + 1, thread_id=i, comment_id=1, tier="L2", weight=1, tags="", rationale="", model="m", graded_at=now)
        add("review_job", pr_id=ID + 1, state="POSTED", created_at=day, finished_at=day)
        add("review_finding", pr_id=ID + 1, n=1, path="a.py", line=3, severity="major", title="t", body="b", thread_id=1)
        add("review_request", pr_id=ID + 1, name="Zz Bo", asked_at=day)
        for file in sorted(Path("/dashboards").glob("*.json")):
            for panel in json.loads(file.read_text())["panels"]:
                for target in panel.get("targets", []):
                    c.execute(expand(target["rawSql"]))
                    results[file.stem, panel["title"]] = c.fetchall()
        raise Undo
except Undo:
    pass

people = {r["Developer"]: r for r in results["effort", "Effort per developer"]}
ann, bo = people["Zz Ann"], people["Zz Bo"]
assert (ann["Points done"], ann["Tickets done"], ann["Done without points"]) == (8, 3, 1), ann
assert (ann["PRs reviewed"], ann["Graded"], ann["Strong comments %"], ann["Review effort"]) == (1, 1, None, 5), "too few grades for a percentage"
assert (bo["Points in hand"], bo["Tickets in hand"], bo["Tickets done"]) == (2, 1, 0), bo
assert (bo["PRs reviewed"], bo["Review comments"], bo["Strong comments"], bo["Strong comments %"], bo["Review effort"]) == (1, 23, 2, 9, 11), "own PR does not count"
assert list(people) == sorted(people, key=str), "listed by name"
[points] = [r for r in results["effort", "Points finished"] if r["Developer"] == "Zz Ann"]
assert (points["Bugs"], points["Tasks and stories"]) == (3, 5)
[queue] = [r for r in results["effort", "Review queue"] if r["PR"] == ID + 1]
assert (queue["Asked to review"], queue["Reviewed by a person"], queue["AI review"], queue["AI findings"]) == ("Zz Bo", "no", "POSTED", 1) and 47 < queue["Hours waiting"] < 49
assert [r["Place"] for r in results["effort", "AI review findings"] if r["PR"] == ID + 1] == ["a.py:3"]
assert not db.query("SELECT 1 FROM pr WHERE pr_id >= %s", (ID,)), "rolled back"
print(f"dashboards OK: {len(results)} queries")
