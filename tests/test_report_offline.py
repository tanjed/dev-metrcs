#!/usr/bin/env python3
"""Offline smoke test suite — no MySQL, Teams webhook, or LLM API key required."""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import report_and_post as rp


def run_tests():
    rubric = rp.load_rubric(ROOT / "config" / "review_rubric.yaml")
    now = datetime(2026, 12, 22, 10, 0, 0)
    window_start = now - timedelta(days=15)

    prs = [
        # Root feature PR merged 20 days ago (prior cycle lookback)
        {
            "id": "pr-100",
            "base_repo_id": "azure:repo:1:orders-api",
            "repo_name": "orders-api",
            "pull_request_key": 100,
            "title": "feat: checkout v2",
            "url": "https://dev.azure.com/org/proj/_git/orders-api/pullrequest/100",
            "author": "Dev B",
            "author_id": "b",
            "status": "MERGED",
            "is_draft": 0,
            "head_ref": "refs/heads/feature/checkout-v2",
            "base_ref": "refs/heads/main",
            "created_date": now - timedelta(days=22),
            "merged_date": now - timedelta(days=20),
            "closed_date": now - timedelta(days=20),
            "pr_pickup_time": 120.0,
            "pr_review_time": 60.0,
            "pr_cycle_time": 300.0,
            "total_loc": 420,
            "additions": 350,
            "deletions": 70,
            "labels": [],
        },
        # Same-branch repeat PR inside current 15-day window (cycle #1, huge raw LOC should NOT double-flag)
        {
            "id": "pr-104",
            "base_repo_id": "azure:repo:1:orders-api",
            "repo_name": "orders-api",
            "pull_request_key": 104,
            "title": "hotfix: checkout v2 timeout",
            "url": "https://dev.azure.com/org/proj/_git/orders-api/pullrequest/104",
            "author": "Dev B",
            "author_id": "b",
            "status": "MERGED",
            "is_draft": 0,
            "head_ref": "feature/checkout-v2",
            "base_ref": "main",
            "created_date": now - timedelta(days=10),
            "merged_date": now - timedelta(days=9),
            "closed_date": now - timedelta(days=9),
            "pr_pickup_time": 45.0,
            "pr_review_time": 30.0,
            "pr_cycle_time": 180.0,
            "total_loc": 1150,
            "additions": 600,
            "deletions": 550,
            "labels": [],
        },
        # Normal oversized feature PR inside window
        {
            "id": "pr-110",
            "base_repo_id": "azure:repo:1:orders-api",
            "repo_name": "orders-api",
            "pull_request_key": 110,
            "title": "feat: add invoice export",
            "url": "",
            "author": "Dev A",
            "author_id": "a",
            "status": "MERGED",
            "is_draft": 0,
            "head_ref": "feature/invoice-export",
            "base_ref": "main",
            "created_date": now - timedelta(days=6),
            "merged_date": now - timedelta(days=4),
            "closed_date": now - timedelta(days=4),
            "pr_pickup_time": 90.0,
            "pr_review_time": 120.0,
            "pr_cycle_time": 400.0,
            "total_loc": 1450,
            "additions": 1300,
            "deletions": 150,
            "labels": ["pr-metrics-XL"],
        },
        # Unlinked standalone hotfix by Dev A
        {
            "id": "pr-112",
            "base_repo_id": "azure:repo:1:auth-svc",
            "repo_name": "auth-svc",
            "pull_request_key": 112,
            "title": "Fix token TTL drift",
            "url": "",
            "author": "Dev A",
            "author_id": "a",
            "status": "MERGED",
            "is_draft": 0,
            "head_ref": "hotfix/token-ttl",
            "base_ref": "main",
            "created_date": now - timedelta(days=3),
            "merged_date": now - timedelta(days=3),
            "closed_date": now - timedelta(days=3),
            "pr_pickup_time": 20.0,
            "pr_review_time": 15.0,
            "pr_cycle_time": 60.0,
            "total_loc": 40,
            "additions": 25,
            "deletions": 15,
            "labels": [],
        },
        # Stale open PR by Dev B (8 calendar days, ~6 business days)
        {
            "id": "pr-115",
            "base_repo_id": "azure:repo:1:orders-api",
            "repo_name": "orders-api",
            "pull_request_key": 115,
            "title": "feat: refunds endpoint",
            "url": "",
            "author": "Dev B",
            "author_id": "b",
            "status": "OPEN",
            "is_draft": 0,
            "head_ref": "feature/refunds",
            "base_ref": "main",
            "created_date": now - timedelta(days=8),
            "merged_date": None,
            "closed_date": None,
            "pr_pickup_time": None,
            "pr_review_time": None,
            "pr_cycle_time": None,
            "total_loc": 0,
            "additions": 0,
            "deletions": 0,
            "labels": [],
        },
        # Bot PR (must be excluded)
        {
            "id": "pr-116",
            "base_repo_id": "azure:repo:1:orders-api",
            "repo_name": "orders-api",
            "pull_request_key": 116,
            "title": "chore(deps): bump lodash",
            "url": "",
            "author": "dependabot[bot]",
            "author_id": "bot-1",
            "status": "MERGED",
            "is_draft": 0,
            "head_ref": "dependabot/lodash",
            "base_ref": "main",
            "created_date": now - timedelta(days=2),
            "merged_date": now - timedelta(days=2),
            "closed_date": now - timedelta(days=2),
            "pr_pickup_time": None,
            "pr_review_time": None,
            "pr_cycle_time": None,
            "total_loc": 100,
            "additions": 50,
            "deletions": 50,
            "labels": [],
        },
    ]

    comments = [
        {
            "id": "c-1",
            "pull_request_id": "pr-100",
            "reviewer": "Dev A",
            "reviewer_id": "a",
            "body": "LGTM",
            "created_date": now - timedelta(days=21),
            "base_repo_id": "azure:repo:1:orders-api",
            "repo_name": "orders-api",
            "pull_request_key": 100,
            "url": "",
            "pr_author": "Dev B",
            "pr_author_id": "b",
        },
        {
            "id": "c-2",
            "pull_request_id": "pr-110",
            "reviewer": "Dev B",
            "reviewer_id": "b",
            "body": "Race condition in batch writer. Contact ops@example.com or see https://internal.local/123 ```go\ngo func(){}()\n```",
            "created_date": now - timedelta(days=5),
            "base_repo_id": "azure:repo:1:orders-api",
            "repo_name": "orders-api",
            "pull_request_key": 110,
            "url": "",
            "pr_author": "Dev A",
            "pr_author_id": "a",
        },
        # Self-comment (must be excluded)
        {
            "id": "c-3",
            "pull_request_id": "pr-110",
            "reviewer": "Dev A",
            "reviewer_id": "a",
            "body": "Updating tests now",
            "created_date": now - timedelta(days=5),
            "base_repo_id": "azure:repo:1:orders-api",
            "repo_name": "orders-api",
            "pull_request_key": 110,
            "url": "",
            "pr_author": "Dev A",
            "pr_author_id": "a",
        },
    ]

    grades = {
        "c-1": {"tier": "L0", "reason": "Contentless LGTM approval"},
        "c-2": {"tier": "L4", "reason": "Caught race condition in batch writer"},
    }

    # Test pseudonymization & scrubbing
    scrubbed = rp.scrub_comment_for_llm(comments[1]["body"])
    assert "ops@example.com" not in scrubbed, scrubbed
    assert "internal.local" not in scrubbed, scrubbed
    assert "go func" not in scrubbed, scrubbed
    assert "[CODE_BLOCK]" in scrubbed and "[EMAIL]" in scrubbed and "[URL]" in scrubbed

    pseudo = rp.Pseudonymizer(enabled=True)
    assert pseudo.mask("Dev A", "DEV") == "DEV_01"
    assert pseudo.mask("Dev B", "DEV") == "DEV_02"
    assert pseudo.mask("Dev A", "DEV") == "DEV_01"

    snap = rp.analyze_snapshot(prs, comments, grades, rubric, window_start, now)

    assert "dependabot[bot]" not in snap["developers"], "Bot PR must be filtered out"
    dev_a = snap["developers"]["Dev A"]
    dev_b = snap["developers"]["Dev B"]

    assert dev_a["merged_feature_prs"] == 1
    assert dev_a["hotfixes_executed"] == 1
    assert dev_a["oversized_prs"] == 1
    assert dev_a["review_comments"] == 0  # c-1 was 21 days ago (outside 15-day window)
    assert dev_a["review_tiers"]["L0"] == 0

    assert dev_b["merged_feature_prs"] == 0  # pr-104 is repeat+hotfix
    assert dev_b["same_branch_repeat_prs"] == 1
    assert dev_b["hotfixes_executed"] == 1
    assert dev_b["stale_open_prs"] == 1
    assert dev_b["oversized_prs"] == 0  # pr-104 repeat excluded from duplicate LOC flag
    assert dev_b["review_comments"] == 1
    assert dev_b["review_tiers"]["L4"] == 1

    assert len(snap["rework_events"]) == 2
    repeat_ev = [e for e in snap["rework_events"] if e["pr_key"] == 104][0]
    assert repeat_ev["signal_type"] == "same_branch+hotfix"
    assert repeat_ev["root_pr_key"] == 100
    assert repeat_ev["rework_cycle_seq"] == 1
    assert "L0" in repeat_ev["note"]

    # Test Adaptive Card builder & size cap
    cards = rp.build_leads_cards(snap, 15, "https://grafana.example.com", ["sample warning"])
    assert len(cards) >= 2
    for c in cards:
        assert rp.card_size_bytes(c) <= rp.MAX_CARD_BYTES

    team_card = rp.build_team_card(snap, 15, "https://grafana.example.com")
    assert rp.card_size_bytes(team_card) <= rp.MAX_CARD_BYTES
    assert "Dev B" not in json.dumps(team_card), "Team card must omit individual dev review breakdowns"

    # Test automatic chunking for large teams (e.g., 55 devs)
    big_rows = [[f"Developer Very Long Name #{i}", "8", "3(1)", "1", "0/2", "3.4h", "14 (1/6/7)"] for i in range(55)]
    chunked = rp.chunk_table_cards("Big Team Report", "Subtitle", ["Dev", "Mrg", "Opn", "1k+L", "Rewk", "Pick", "Rev"], [2,1,1,1,1,1,2], big_rows)
    assert all(rp.card_size_bytes(c) <= rp.MAX_CARD_BYTES for c in chunked)

    # Test Markdown renderer
    md = rp.render_markdown_report(snap, 15, [])
    assert "Engineering PR Performance Report" in md
    assert "same_branch+hotfix" in md

    print("ALL OFFLINE TESTS PASSED!")


if __name__ == "__main__":
    run_tests()
