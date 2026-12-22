#!/usr/bin/env python3
"""
Apache DevLake N-Day PR Performance & Review Quality Reporter.

Features:
- Schema-adaptive MySQL queries (handles DevLake column variations safely).
- Loads thresholds, bot regex, post-merge rework/hotfix proxy rules, and
  L0-L4 review rubric dynamically from config/review_rubric.yaml.
- Post-merge rework & hotfix PROXY tracking (direct AWS snapshot rollbacks
  are intentionally out of scope; explicit labels like 'post-rollback' are
  picked up when pull_request_labels exists).
- PII & code pseudonymizer before calling any cloud OpenAI-compatible LLM
  (Groq qwen/qwen3.8-27b, Ollama qwen3.5:9b, OpenRouter :free, etc.).
- Adaptive Card v1.5 generator with automatic <= 27 KB payload chunking.
- Optional dual Teams webhook support:
    TEAMS_WEBHOOK_URL       -> private leads channel (per-developer stats)
    TEAMS_TEAM_WEBHOOK_URL  -> team channel (aggregate + stale/oversized only)
- Archives JSON snapshot, pseudonymized review threads, card payloads, and
  Markdown report locally for rolling trends or Claude Code deep dives.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

try:
    import pymysql
except ImportError:
    pymysql = None  # Allows offline unit tests without pymysql installed

try:
    import requests
except ImportError:
    requests = None

try:
    from zoneinfo import ZoneInfo
except ImportError:
    ZoneInfo = None


MAX_CARD_BYTES = 27_000  # Teams Workflows Adaptive Card payload cap is 28 KB


# ---------------------------------------------------------------------------
# Config & utility helpers
# ---------------------------------------------------------------------------

def load_rubric(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict) or "review_quality_tiers" not in data:
        raise ValueError(f"Invalid rubric YAML at {path}")
    return data


def normalize_ref(ref: str | None) -> str:
    if not ref:
        return ""
    r = ref.strip()
    if r.startswith("refs/heads/"):
        return r[len("refs/heads/"):]
    return r


def match_any_glob(value: str, globs: list[str]) -> bool:
    val = normalize_ref(value).lower()
    return any(fnmatch.fnmatchcase(val, g.lower()) for g in globs)


def business_days_between(start_dt: datetime, end_dt: datetime) -> int:
    if not start_dt or not end_dt or end_dt <= start_dt:
        return 0
    cur = start_dt.date()
    end = end_dt.date()
    days = 0
    while cur < end:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            days += 1
    return days


def median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return float(s[mid])
    return (float(s[mid - 1]) + float(s[mid])) / 2.0


def fmt_hours(minutes: float | None) -> str:
    if minutes is None:
        return "—"
    return f"{minutes / 60.0:.1f}h"


def clean_cell(text: Any, max_len: int = 36) -> str:
    s = str(text if text is not None else "").replace("\r", " ").replace("\n", " ").replace("|", "/").strip()
    return s[:max_len]


def short_repo(repo_id: str) -> str:
    if not repo_id:
        return "repo"
    # DevLake domain IDs often look like 'azuredevops:AzuredevopsRepo:1:repo-uuid-or-name'
    parts = str(repo_id).split(":")
    return parts[-1] if parts else str(repo_id)


def scrub_comment_for_llm(text: str, max_chars: int = 800) -> str:
    """Strip fenced code blocks, emails, and URLs before sending text to cloud LLMs."""
    s = re.sub(r"```[\s\S]*?```", "[CODE_BLOCK]", text or "")
    s = re.sub(r"https?://\S+", "[URL]", s)
    s = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[EMAIL]", s)
    s = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "[IP]", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:max_chars]


class Pseudonymizer:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.forward: dict[str, str] = {}
        self.reverse: dict[str, str] = {}
        self.counters: dict[str, int] = defaultdict(int)

    def mask(self, real_value: str, prefix: str = "DEV") -> str:
        val = str(real_value or "unknown")
        if not self.enabled:
            return val
        key = f"{prefix}:{val}"
        if key not in self.forward:
            self.counters[prefix] += 1
            alias = f"{prefix}_{self.counters[prefix]:02d}"
            self.forward[key] = alias
            self.reverse[alias] = val
        return self.forward[key]

    def export_map(self) -> dict[str, str]:
        return dict(self.reverse)


# ---------------------------------------------------------------------------
# Schema-adaptive DevLake MySQL fetcher
# ---------------------------------------------------------------------------

def get_table_columns(cur, db_name: str, table: str) -> set[str]:
    cur.execute(
        """
        SELECT COLUMN_NAME
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
        """,
        (db_name, table),
    )
    return {row["COLUMN_NAME"] for row in cur.fetchall()}


def fetch_devlake_data(
    conn,
    db_name: str,
    window_start: datetime,
    lookback_start: datetime,
    repo_filters: list[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    meta: dict[str, Any] = {"warnings": [], "dora_metrics_available": False}
    with conn.cursor() as cur:
        pr_cols = get_table_columns(cur, db_name, "pull_requests")
        cmt_cols = get_table_columns(cur, db_name, "pull_request_comments")
        prc_cols = get_table_columns(cur, db_name, "pull_request_commits")
        commits_cols = get_table_columns(cur, db_name, "commits")
        acct_cols = get_table_columns(cur, db_name, "accounts")
        ppm_cols = get_table_columns(cur, db_name, "project_pr_metrics")
        lbl_cols = get_table_columns(cur, db_name, "pull_request_labels")
        repo_cols = get_table_columns(cur, db_name, "repos")

        if not pr_cols:
            raise RuntimeError("Table 'pull_requests' not found. Has DevLake synced at least once?")

        has_draft = "is_draft" in pr_cols
        has_head = "head_ref" in pr_cols
        has_base = "base_ref" in pr_cols
        has_url = "url" in pr_cols
        has_ppm = bool(ppm_cols and {"id", "pr_pickup_time"}.issubset(ppm_cols))
        meta["dora_metrics_available"] = has_ppm
        if not has_ppm:
            meta["warnings"].append("project_pr_metrics unavailable; pickup/review/cycle times omitted.")

        has_loc = bool(
            prc_cols
            and commits_cols
            and {"pull_request_id", "commit_sha"}.issubset(prc_cols)
            and {"sha", "additions", "deletions"}.issubset(commits_cols)
        )
        if not has_loc:
            meta["warnings"].append("commit LOC join unavailable; oversized line counts defaulted to 0.")

        # Select readable repo name if repos table is available
        repo_name_expr = "pr.base_repo_id"
        repo_join = ""
        if repo_cols and {"id", "name"}.issubset(repo_cols):
            repo_join = "LEFT JOIN repos rp ON pr.base_repo_id = rp.id"
            repo_name_expr = "COALESCE(NULLIF(rp.name, ''), pr.base_repo_id)"

        # Optional author name enrichment via accounts table
        author_expr = "COALESCE(NULLIF(pr.author_name, ''), pr.author_id)"
        pr_acct_join = ""
        if acct_cols and "id" in acct_cols and "author_id" in pr_cols:
            name_pick = "NULLIF(a_pr.full_name, '')" if "full_name" in acct_cols else "NULL"
            user_pick = "NULLIF(a_pr.user_name, '')" if "user_name" in acct_cols else "NULL"
            pr_acct_join = "LEFT JOIN accounts a_pr ON pr.author_id = a_pr.id"
            author_expr = f"COALESCE(NULLIF(pr.author_name, ''), {name_pick}, {user_pick}, pr.author_id)"

        # DORA PR metrics
        if has_ppm:
            ppm_join = "LEFT JOIN project_pr_metrics ppm ON pr.id = ppm.id"
            pickup_expr = "ppm.pr_pickup_time"
            review_expr = "ppm.pr_review_time" if "pr_review_time" in ppm_cols else "NULL"
            cycle_expr = "ppm.pr_cycle_time" if "pr_cycle_time" in ppm_cols else "NULL"
        else:
            ppm_join = ""
            pickup_expr = review_expr = cycle_expr = "NULL"

        # Raw LOC subquery
        if has_loc:
            loc_join = """
            LEFT JOIN (
                SELECT prc.pull_request_id,
                       SUM(COALESCE(c.additions, 0) + COALESCE(c.deletions, 0)) AS total_loc,
                       SUM(COALESCE(c.additions, 0)) AS additions,
                       SUM(COALESCE(c.deletions, 0)) AS deletions
                FROM pull_request_commits prc
                JOIN commits c ON prc.commit_sha = c.sha
                GROUP BY prc.pull_request_id
            ) loc ON pr.id = loc.pull_request_id
            """
            loc_select = "COALESCE(loc.total_loc, 0) AS total_loc, COALESCE(loc.additions, 0) AS additions, COALESCE(loc.deletions, 0) AS deletions"
        else:
            loc_join = ""
            loc_select = "0 AS total_loc, 0 AS additions, 0 AS deletions"

        pr_sql = f"""
            SELECT
                pr.id,
                pr.base_repo_id,
                {repo_name_expr} AS repo_name,
                pr.pull_request_key,
                pr.title,
                {"pr.url" if has_url else "'' AS url"},
                {author_expr} AS author,
                {"pr.author_id" if "author_id" in pr_cols else "'' AS author_id"},
                pr.status,
                {"COALESCE(pr.is_draft, 0)" if has_draft else "0"} AS is_draft,
                {"COALESCE(pr.head_ref, '')" if has_head else "''"} AS head_ref,
                {"COALESCE(pr.base_ref, '')" if has_base else "''"} AS base_ref,
                pr.created_date,
                pr.merged_date,
                pr.closed_date,
                {pickup_expr} AS pr_pickup_time,
                {review_expr} AS pr_review_time,
                {cycle_expr} AS pr_cycle_time,
                {loc_select}
            FROM pull_requests pr
            {repo_join}
            {pr_acct_join}
            {ppm_join}
            {loc_join}
            WHERE pr.status = 'OPEN'
               OR pr.merged_date >= %s
               OR pr.closed_date >= %s
            ORDER BY pr.created_date ASC
        """
        cur.execute(pr_sql, (lookback_start, lookback_start))
        prs = list(cur.fetchall())

        if repo_filters:
            lf = [r.lower() for r in repo_filters]
            prs = [
                p for p in prs
                if any(f in str(p.get("base_repo_id", "")).lower() or f in str(p.get("repo_name", "")).lower() for f in lf)
            ]

        # Attach PR labels if table exists (supports explicit 'post-rollback' & PR-Metrics labels)
        labels_by_pr: dict[str, list[str]] = defaultdict(list)
        if lbl_cols and {"pull_request_id", "name"}.issubset(lbl_cols):
            cur.execute("SELECT pull_request_id, name FROM pull_request_labels")
            for row in cur.fetchall():
                if row["name"]:
                    labels_by_pr[str(row["pull_request_id"])].append(str(row["name"]))
        for p in prs:
            p["labels"] = labels_by_pr.get(str(p["id"]), [])

        # Fetch PR comments in window
        comments: list[dict[str, Any]] = []
        if cmt_cols and {"id", "pull_request_id", "body", "created_date"}.issubset(cmt_cols):
            reviewer_id_col = "account_id" if "account_id" in cmt_cols else ("user_id" if "user_id" in cmt_cols else None)
            if reviewer_id_col and acct_cols and "id" in acct_cols:
                r_full = "NULLIF(a_c.full_name, '')" if "full_name" in acct_cols else "NULL"
                r_user = "NULLIF(a_c.user_name, '')" if "user_name" in acct_cols else "NULL"
                c_acct_join = f"LEFT JOIN accounts a_c ON pc.{reviewer_id_col} = a_c.id"
                reviewer_expr = f"COALESCE({r_full}, {r_user}, pc.{reviewer_id_col})"
            elif reviewer_id_col:
                c_acct_join = ""
                reviewer_expr = f"pc.{reviewer_id_col}"
            else:
                c_acct_join = ""
                reviewer_expr = "'unknown'"

            type_expr = "COALESCE(pc.type, '')" if "type" in cmt_cols else "''"
            cmt_sql = f"""
                SELECT
                    pc.id,
                    pc.pull_request_id,
                    {reviewer_expr} AS reviewer,
                    {f"pc.{reviewer_id_col}" if reviewer_id_col else "''"} AS reviewer_id,
                    {type_expr} AS comment_type,
                    pc.body,
                    pc.created_date,
                    pr.base_repo_id,
                    {repo_name_expr} AS repo_name,
                    pr.pull_request_key,
                    {"pr.url" if has_url else "'' AS url"},
                    {author_expr} AS pr_author,
                    {"pr.author_id" if "author_id" in pr_cols else "''"} AS pr_author_id
                FROM pull_request_comments pc
                JOIN pull_requests pr ON pc.pull_request_id = pr.id
                {repo_join}
                {pr_acct_join}
                {c_acct_join}
                WHERE pc.created_date >= %s
                  AND pc.body IS NOT NULL
                  AND TRIM(pc.body) <> ''
                ORDER BY pc.created_date ASC
            """
            cur.execute(cmt_sql, (lookback_start,))  # lookback so root-PR L0 comments are visible; window filter applied in analyze_snapshot
            comments = list(cur.fetchall())
            if repo_filters:
                lf = [r.lower() for r in repo_filters]
                comments = [
                    c for c in comments
                    if any(f in str(c.get("base_repo_id", "")).lower() or f in str(c.get("repo_name", "")).lower() for f in lf)
                ]
        else:
            meta["warnings"].append("pull_request_comments table/columns missing; review grading skipped.")

        if has_ppm:
            merged_in_window = [
                p for p in prs
                if str(p.get("status", "")).upper() == "MERGED"
                and p.get("merged_date") and p["merged_date"] >= window_start
            ]
            if merged_in_window and all(p.get("pr_pickup_time") is None for p in merged_in_window):
                meta["warnings"].append(
                    "All merged PRs in window have NULL pr_pickup_time. Verify DORA plugin is enabled on your DevLake Project."
                )

    return prs, comments, meta


# ---------------------------------------------------------------------------
# Core deterministic analysis (no LLM math!)
# ---------------------------------------------------------------------------

def analyze_snapshot(
    prs: list[dict[str, Any]],
    raw_comments: list[dict[str, Any]],
    grades: dict[str, dict[str, Any]],
    rubric: dict[str, Any],
    window_start: datetime,
    now: datetime,
) -> dict[str, Any]:
    thresholds = rubric["thresholds"]
    rework_cfg = rubric["post_merge_rework"]
    tiers_cfg = rubric["review_quality_tiers"]

    oversized_raw = int(thresholds.get("oversized_raw_lines", 1000))
    stale_bdays = int(thresholds.get("stale_pr_business_days", 4))
    min_cmt_score = int(thresholds.get("min_comments_for_score", 3))
    bot_re = re.compile(rubric.get("bot_author_regex", r"(?i)(bot|pipeline|dependabot)"))
    ignored_branches = list(rework_cfg.get("ignored_long_lived_branches", []))
    hotfix_globs = list(rework_cfg.get("hotfix_patterns", {}).get("branch_globs", []))
    hotfix_title_re = re.compile(
        rework_cfg.get("hotfix_patterns", {}).get("title_regex", r"(?i)hotfix")
    )
    explicit_labels = {lbl.lower() for lbl in rework_cfg.get("explicit_rollback_labels", [])}
    max_gap_days = int(rework_cfg.get("same_branch_max_gap_days", 30))
    excl_repeats_tp = bool(rework_cfg.get("exclude_repeats_from_throughput", True))
    excl_hotfix_tp = bool(rework_cfg.get("exclude_hotfixes_from_throughput", True))
    excl_repeats_loc = bool(rework_cfg.get("exclude_repeats_from_oversized_flag", True))

    # Index completed merges by (repo_id, normalized head_ref, normalized base_ref)
    branch_history: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for pr in prs:
        status = str(pr.get("status", "")).upper()
        head = normalize_ref(pr.get("head_ref"))
        base = normalize_ref(pr.get("base_ref"))
        if status == "MERGED" and head and not match_any_glob(head, ignored_branches):
            branch_history[(str(pr["base_repo_id"]), head, base)].append(pr)

    def new_dev() -> dict[str, Any]:
        return {
            "merged_feature_prs": 0,
            "open_active_prs": 0,
            "draft_prs": 0,
            "stale_open_prs": 0,
            "abandoned_prs": 0,
            "oversized_prs": 0,
            "same_branch_repeat_prs": 0,
            "branches_with_repeat_work": [],
            "hotfixes_executed": 0,
            "explicit_post_rollback_prs": 0,
            "pickup_mins": [],
            "review_mins": [],
            "cycle_mins": [],
            "reviews_given_prs": set(),
            "review_comments": 0,
            "review_tiers": defaultdict(int),
        }

    devs: dict[str, dict[str, Any]] = defaultdict(new_dev)
    flagged_prs: list[dict[str, Any]] = []
    rework_events: list[dict[str, Any]] = []
    pr_l0_reviewers: dict[str, list[str]] = defaultdict(list)

    # Filter human comments & attribute reviews
    human_comments: list[dict[str, Any]] = []
    for c in raw_comments:
        reviewer = str(c.get("reviewer") or c.get("reviewer_id") or "unknown").strip()
        if not reviewer or bot_re.search(reviewer):
            continue
        # Exclude self-comments on the author's own PR
        if (
            (c.get("reviewer_id") and c.get("pr_author_id") and str(c["reviewer_id"]) == str(c["pr_author_id"]))
            or (reviewer.lower() == str(c.get("pr_author") or "").lower())
        ):
            continue
        body = (c.get("body") or "").strip()
        if len(body) < 1:
            continue
        human_comments.append(c)
        grade = grades.get(str(c["id"]), {"tier": "UNCLASSIFIED", "reason": ""})
        tier = grade.get("tier", "UNCLASSIFIED")
        if tier not in tiers_cfg and tier != "UNCLASSIFIED":
            tier = "UNCLASSIFIED"
        if tier == "L0":
            pr_l0_reviewers[str(c["pull_request_id"])].append(reviewer)
        cmt_dt = c.get("created_date")
        if cmt_dt and cmt_dt < window_start:
            continue  # Keep lookback L0 note above, don't count prior-cycle comment in this window
        d = devs[reviewer]
        d["review_comments"] += 1
        d["reviews_given_prs"].add(str(c["pull_request_id"]))
        d["review_tiers"][tier] += 1

    review_evidence: list[dict[str, Any]] = []
    for c in human_comments:
        g = grades.get(str(c["id"]), {})
        tier = g.get("tier", "UNCLASSIFIED")
        cmt_dt = c.get("created_date")
        if cmt_dt and cmt_dt < window_start:
            continue
        if tier in ("L4", "L3", "L0"):
            review_evidence.append({
                "tier": tier,
                "reviewer": str(c.get("reviewer") or "unknown"),
                "repo": short_repo(c.get("repo_name") or c.get("base_repo_id") or ""),
                "pr_key": c.get("pull_request_key"),
                "comment_id": str(c.get("id")),
                "reason": g.get("reason", ""),
                "url": c.get("url") or "",
            })

    # Process PRs
    for pr in prs:
        author = str(pr.get("author") or "unknown").strip()
        if bot_re.search(author):
            continue

        status = str(pr.get("status", "")).upper()
        repo_label = short_repo(pr.get("repo_name") or pr.get("base_repo_id") or "")
        head = normalize_ref(pr.get("head_ref"))
        base = normalize_ref(pr.get("base_ref"))
        title = str(pr.get("title") or "")
        labels = [str(l).lower() for l in pr.get("labels", [])]
        has_explicit_rb = any(lbl in explicit_labels for lbl in labels)
        is_draft = bool(pr.get("is_draft"))
        is_hotfix = bool(
            (head and match_any_glob(head, hotfix_globs))
            or hotfix_title_re.search(title)
        )

        # Find prior merges on the same (repo, head_ref, base_ref)
        key = (str(pr["base_repo_id"]), head, base)
        created_dt = pr.get("created_date")
        prior_merges = []
        if head and not match_any_glob(head, ignored_branches) and created_dt:
            for p in branch_history.get(key, []):
                if p["id"] == pr["id"] or not p.get("merged_date"):
                    continue
                if p["merged_date"] < created_dt:
                    gap_days = (created_dt - p["merged_date"]).total_seconds() / 86400.0
                    if gap_days <= max_gap_days:
                        prior_merges.append(p)
        is_repeat = len(prior_merges) > 0

        if status == "OPEN":
            if is_draft:
                devs[author]["draft_prs"] += 1
            else:
                devs[author]["open_active_prs"] += 1
                age_bdays = business_days_between(created_dt, now)
                if age_bdays >= stale_bdays:
                    devs[author]["stale_open_prs"] += 1
                    flagged_prs.append({
                        "flag": "stale",
                        "repo": repo_label,
                        "pr_key": pr.get("pull_request_key"),
                        "author": author,
                        "detail": f"Open {age_bdays} business days",
                        "url": pr.get("url") or "",
                    })
            continue

        if status == "CLOSED":
            closed_dt = pr.get("closed_date")
            if closed_dt and closed_dt >= window_start:
                devs[author]["abandoned_prs"] += 1
            continue

        if status == "MERGED":
            merged_dt = pr.get("merged_date")
            if not merged_dt or merged_dt < window_start:
                continue

            if has_explicit_rb:
                devs[author]["explicit_post_rollback_prs"] += 1

            if is_hotfix:
                devs[author]["hotfixes_executed"] += 1

            if is_repeat:
                root_pr = prior_merges[0]
                root_author = str(root_pr.get("author") or author)
                devs[root_author]["same_branch_repeat_prs"] += 1
                branch_tag = f"{repo_label}:{head}"
                if branch_tag not in devs[root_author]["branches_with_repeat_work"]:
                    devs[root_author]["branches_with_repeat_work"].append(branch_tag)

            if is_repeat or is_hotfix or has_explicit_rb:
                root_pr = prior_merges[0] if prior_merges else None
                prev_pr = prior_merges[-1] if prior_merges else None
                gap_days = None
                if prev_pr and prev_pr.get("merged_date") and created_dt:
                    gap_days = round((created_dt - prev_pr["merged_date"]).total_seconds() / 86400.0, 1)
                signal = (
                    "explicit_post_rollback"
                    if has_explicit_rb
                    else ("same_branch+hotfix" if (is_repeat and is_hotfix)
                          else ("same_branch_repeat" if is_repeat else "unlinked_hotfix"))
                )
                l0_note = (
                    f"root PR had L0 comment(s)"
                    if root_pr and pr_l0_reviewers.get(str(root_pr["id"]))
                    else ""
                )
                rework_events.append({
                    "repo": repo_label,
                    "pr_key": pr.get("pull_request_key"),
                    "author": author,
                    "signal_type": signal,
                    "branch": head,
                    "root_pr_key": root_pr.get("pull_request_key") if root_pr else None,
                    "root_author": root_pr.get("author") if root_pr else None,
                    "rework_cycle_seq": len(prior_merges) if is_repeat else None,
                    "days_since_prev_merge": gap_days,
                    "confidence": "explicit" if has_explicit_rb else ("high" if is_repeat else "unlinked"),
                    "note": l0_note,
                    "url": pr.get("url") or "",
                })

            counted_as_feature = not (
                (is_repeat and excl_repeats_tp) or (is_hotfix and excl_hotfix_tp)
            )
            if counted_as_feature:
                devs[author]["merged_feature_prs"] += 1

            if pr.get("pr_pickup_time") is not None:
                devs[author]["pickup_mins"].append(float(pr["pr_pickup_time"]))
            if pr.get("pr_review_time") is not None:
                devs[author]["review_mins"].append(float(pr["pr_review_time"]))
            if pr.get("pr_cycle_time") is not None:
                devs[author]["cycle_mins"].append(float(pr["pr_cycle_time"]))

            total_loc = int(pr.get("total_loc") or 0)
            pr_metrics_labels = [l for l in labels if l.startswith("pr-metrics-")]
            if total_loc >= oversized_raw and not (is_repeat and excl_repeats_loc):
                devs[author]["oversized_prs"] += 1
                extra = f", labels: {', '.join(pr_metrics_labels)}" if pr_metrics_labels else ""
                flagged_prs.append({
                    "flag": "oversized",
                    "repo": repo_label,
                    "pr_key": pr.get("pull_request_key"),
                    "author": author,
                    "detail": f"{total_loc:,} raw LOC (+{int(pr.get('additions') or 0):,}/-{int(pr.get('deletions') or 0):,}{extra})",
                    "url": pr.get("url") or "",
                })

    # Finalize developer summary rows
    total_team_comments = sum(d["review_comments"] for d in devs.values())
    dev_summary: dict[str, dict[str, Any]] = {}
    for name in sorted(devs.keys()):
        d = devs[name]
        tier_counts = {t: int(d["review_tiers"].get(t, 0)) for t in list(tiers_cfg.keys()) + ["UNCLASSIFIED"]}
        graded_total = sum(tier_counts[t] for t in tiers_cfg.keys())
        weighted_idx = None
        if graded_total >= min_cmt_score:
            weighted_sum = sum(tier_counts[t] * float(tiers_cfg[t].get("weight", 0)) for t in tiers_cfg.keys())
            weighted_idx = round(weighted_sum / graded_total, 2)

        dev_summary[name] = {
            "merged_feature_prs": d["merged_feature_prs"],
            "open_active_prs": d["open_active_prs"],
            "draft_prs": d["draft_prs"],
            "stale_open_prs": d["stale_open_prs"],
            "abandoned_prs": d["abandoned_prs"],
            "oversized_prs": d["oversized_prs"],
            "same_branch_repeat_prs": d["same_branch_repeat_prs"],
            "branches_with_repeat_work": d["branches_with_repeat_work"],
            "hotfixes_executed": d["hotfixes_executed"],
            "explicit_post_rollback_prs": d["explicit_post_rollback_prs"],
            "median_pickup_mins": median(d["pickup_mins"]),
            "median_review_mins": median(d["review_mins"]),
            "median_cycle_mins": median(d["cycle_mins"]),
            "reviews_given_prs": len(d["reviews_given_prs"]),
            "review_comments": d["review_comments"],
            "review_load_share_pct": round((d["review_comments"] / total_team_comments) * 100.0, 1) if total_team_comments else 0.0,
            "review_tiers": tier_counts,
            "graded_comments": graded_total,
            "weighted_review_index": weighted_idx,
        }

    totals = {
        "developers": len(dev_summary),
        "merged_feature_prs": sum(d["merged_feature_prs"] for d in dev_summary.values()),
        "open_active_prs": sum(d["open_active_prs"] for d in dev_summary.values()),
        "draft_prs": sum(d["draft_prs"] for d in dev_summary.values()),
        "stale_open_prs": sum(d["stale_open_prs"] for d in dev_summary.values()),
        "abandoned_prs": sum(d["abandoned_prs"] for d in dev_summary.values()),
        "oversized_prs": sum(d["oversized_prs"] for d in dev_summary.values()),
        "same_branch_repeat_prs": sum(d["same_branch_repeat_prs"] for d in dev_summary.values()),
        "hotfixes_executed": sum(d["hotfixes_executed"] for d in dev_summary.values()),
        "review_comments": total_team_comments,
        "graded_comments": sum(d["graded_comments"] for d in dev_summary.values()),
        "team_median_pickup_mins": median([m for d in devs.values() for m in d["pickup_mins"]]),
    }

    return {
        "window_start": window_start.strftime("%Y-%m-%d %H:%M UTC"),
        "window_end": now.strftime("%Y-%m-%d %H:%M UTC"),
        "detail_cap": int(rubric.get("thresholds", {}).get("max_prs_in_detail_card", 20)),
        "totals": totals,
        "developers": dev_summary,
        "flagged_prs": flagged_prs,
        "rework_events": rework_events,
        "review_evidence": review_evidence,
    }


# ---------------------------------------------------------------------------
# OpenAI-compatible LLM classifier (Groq / Ollama / OpenRouter)
# ---------------------------------------------------------------------------

def build_rubric_prompt(rubric: dict[str, Any]) -> str:
    lines = ["Classify each PR review comment into EXACTLY ONE tier ID:"]
    for tid, cfg in rubric["review_quality_tiers"].items():
        lines.append(f"- {tid} ({cfg['label']}): {cfg['criteria']}")
    lines.append(
        'Return STRICT JSON ONLY: {"items": [{"id": "<comment_id>", "tier": "<tier_id>", "reason": "<max 12 words>"}]}'
    )
    lines.append("Comments:")
    return "\n".join(lines) + "\n"


def extract_json_object(raw_text: str) -> dict[str, Any]:
    s = (raw_text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", s)
        if m:
            return json.loads(m.group(0))
        raise


def classify_comments_llm(
    comments: list[dict[str, Any]],
    rubric: dict[str, Any],
    pseudonymizer: Pseudonymizer,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    max_chars = int(os.getenv("LLM_MAX_COMMENT_CHARS", "800"))
    # Known human names -> never send to the LLM, even inside free text / @mentions.
    known_names = sorted(
        {str(n).strip() for c in comments for n in (c.get("reviewer"), c.get("pr_author"))
         if n and len(str(n).strip()) >= 3},
        key=len, reverse=True,
    )
    name_re = re.compile("|".join(re.escape(n) for n in known_names), re.I) if known_names else None
    bot_re = re.compile(rubric.get("bot_author_regex", r"(?i)(bot|pipeline|dependabot)"))

    # Build scrubbed/pseudonymized thread export for optional Claude Code deep dive
    exported_threads: list[dict[str, Any]] = []
    to_grade: list[dict[str, Any]] = []
    for c in comments:
        reviewer = str(c.get("reviewer") or c.get("reviewer_id") or "unknown").strip()
        if not reviewer or bot_re.search(reviewer):
            continue
        if (
            (c.get("reviewer_id") and c.get("pr_author_id") and str(c["reviewer_id"]) == str(c["pr_author_id"]))
            or (reviewer.lower() == str(c.get("pr_author") or "").lower())
        ):
            continue
        scrubbed = scrub_comment_for_llm(c.get("body") or "", max_chars=max_chars)
        scrubbed = re.sub(r"@<[^>]+>|@[\w.\-]+", "[MENTION]", scrubbed)
        if name_re is not None:
            scrubbed = name_re.sub("[NAME]", scrubbed)
        if not scrubbed:
            continue
        item = {
            "id": str(c["id"]),
            "reviewer": pseudonymizer.mask(reviewer, "DEV"),
            "pr_author": pseudonymizer.mask(str(c.get("pr_author") or "unknown"), "DEV"),
            "repo": pseudonymizer.mask(short_repo(c.get("repo_name") or c.get("base_repo_id") or ""), "REPO"),
            "pr_key": c.get("pull_request_key"),
            "text": scrubbed,
        }
        exported_threads.append(item)
        to_grade.append(item)

    enabled = os.getenv("LLM_ENABLED", "true").lower() in ("1", "true", "yes")
    if not enabled or not to_grade:
        if not enabled:
            warnings.append("LLM_ENABLED=false; review comments marked UNCLASSIFIED (exported for interactive review).")
        return {}, exported_threads, warnings

    if requests is None:
        warnings.append("requests package not available; skipping LLM grading.")
        return {}, exported_threads, warnings

    base_url = os.environ.get("LLM_BASE_URL", "").rstrip("/")
    model = os.environ.get("LLM_MODEL", "")
    api_key = os.environ.get("LLM_API_KEY", "")
    if not base_url or not model:
        warnings.append("LLM_BASE_URL or LLM_MODEL missing; skipping LLM grading.")
        return {}, exported_threads, warnings

    batch_size = max(1, int(os.getenv("LLM_BATCH_SIZE", "8")))
    delay_sec = max(0.0, float(os.getenv("LLM_MIN_DELAY_SEC", "7")))
    reasoning_effort = os.getenv("LLM_REASONING_EFFORT", "").strip()
    valid_tiers = set(rubric["review_quality_tiers"].keys())
    prompt_prefix = build_rubric_prompt(rubric)

    grades: dict[str, dict[str, Any]] = {}
    for idx in range(0, len(to_grade), batch_size):
        batch = to_grade[idx : idx + batch_size]
        payload: dict[str, Any] = {
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": "You classify code review comments objectively against a fixed rubric. Return valid JSON only.",
                },
                {
                    "role": "user",
                    "content": prompt_prefix + json.dumps(batch, ensure_ascii=False),
                },
            ],
        }
        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort

        parsed = None
        for attempt in range(4):
            try:
                resp = requests.post(
                    f"{base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=90,
                )
                if resp.status_code == 429:
                    wait = int(resp.headers.get("Retry-After", str(10 * (attempt + 1))))
                    time.sleep(min(wait, 90))
                    continue
                if resp.status_code >= 500:
                    time.sleep(4 * (attempt + 1))
                    continue
                # Some local/older endpoints reject response_format or reasoning_effort
                if resp.status_code == 400 and attempt == 0:
                    payload.pop("reasoning_effort", None)
                    payload.pop("response_format", None)
                    continue
                resp.raise_for_status()
                content = resp.json()["choices"][0]["message"]["content"]
                parsed = extract_json_object(content)
                break
            except Exception as exc:
                if attempt == 3:
                    warnings.append(f"LLM batch {idx // batch_size + 1} failed: {exc}")
                else:
                    time.sleep(4 * (attempt + 1))

        if parsed and isinstance(parsed.get("items"), list):
            for entry in parsed["items"]:
                cid = str(entry.get("id", ""))
                tier = str(entry.get("tier", "UNCLASSIFIED")).strip()
                if tier not in valid_tiers:
                    tier = "UNCLASSIFIED"
                grades[cid] = {
                    "tier": tier,
                    "reason": str(entry.get("reason", ""))[:120],
                }

        if idx + batch_size < len(to_grade) and delay_sec > 0:
            time.sleep(delay_sec)

    return grades, exported_threads, warnings


# ---------------------------------------------------------------------------
# Adaptive Card v1.5 builder with automatic 27 KB chunking
# ---------------------------------------------------------------------------

def make_table_row(cells: list[str], bold: bool = False) -> dict[str, Any]:
    return {
        "type": "TableRow",
        "cells": [
            {
                "type": "TableCell",
                "items": [
                    {
                        "type": "TextBlock",
                        "text": clean_cell(c),
                        "wrap": True,
                        "weight": "Bolder" if bold else "Default",
                        "size": "Small",
                    }
                ],
            }
            for c in cells
        ],
    }


def wrap_adaptive_card(card_content: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "content": card_content,
            }
        ],
    }


def card_size_bytes(card_content: dict[str, Any]) -> int:
    return len(json.dumps(wrap_adaptive_card(card_content), ensure_ascii=False).encode("utf-8"))


def chunk_table_cards(
    title: str,
    subtitle: str,
    header: list[str],
    col_widths: list[int],
    data_rows: list[list[str]],
    actions: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    def build(rows_slice: list[list[str]], part_suffix: str) -> dict[str, Any]:
        card: dict[str, Any] = {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard",
            "version": "1.5",
            "body": [
                {"type": "TextBlock", "text": f"{title}{part_suffix}", "size": "Large", "weight": "Bolder", "wrap": True},
                {"type": "TextBlock", "text": subtitle, "isSubtle": True, "size": "Small", "wrap": True},
                {
                    "type": "Table",
                    "firstRowAsHeader": True,
                    "showGridLines": True,
                    "columns": [{"width": w} for w in col_widths],
                    "rows": [make_table_row(header, bold=True)] + [make_table_row(r) for r in rows_slice],
                },
            ],
        }
        if actions:
            card["actions"] = actions
        return card

    if not data_rows:
        return [build([["(no activity in window)"] + ["—"] * (len(header) - 1)], "")]

    chunks: list[list[list[str]]] = []
    cur: list[list[str]] = []
    for row in data_rows:
        candidate = cur + [row]
        if cur and card_size_bytes(build(candidate, " (part 9/9)")) > MAX_CARD_BYTES:
            chunks.append(cur)
            cur = [row]
        else:
            cur = candidate
    if cur:
        chunks.append(cur)

    total = len(chunks)
    return [
        build(ch, f" ({i}/{total})" if total > 1 else "")
        for i, ch in enumerate(chunks, start=1)
    ]


def chunk_text_cards(title: str, lines: list[str]) -> list[dict[str, Any]]:
    def build(block_lines: list[str], part_suffix: str) -> dict[str, Any]:
        return {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
            "type": "AdaptiveCard",
            "version": "1.5",
            "body": [
                {"type": "TextBlock", "text": f"{title}{part_suffix}", "size": "Medium", "weight": "Bolder", "wrap": True},
                {"type": "TextBlock", "text": "\n".join(block_lines), "wrap": True, "size": "Small"},
            ],
        }

    chunks: list[list[str]] = []
    cur: list[str] = []
    for line in lines:
        candidate = cur + [line]
        if cur and card_size_bytes(build(candidate, " (9/9)")) > MAX_CARD_BYTES:
            chunks.append(cur)
            cur = [line]
        else:
            cur = candidate
    if cur:
        chunks.append(cur)

    total = len(chunks)
    return [
        build(ch, f" ({i}/{total})" if total > 1 else "")
        for i, ch in enumerate(chunks, start=1)
    ]


def build_leads_cards(snapshot: dict[str, Any], n_days: int, grafana_url: str, warnings: list[str]) -> list[dict[str, Any]]:
    t = snapshot["totals"]
    win = f"{snapshot['window_start'][:10]} to {snapshot['window_end'][:10]}"
    subtitle = (
        f"Window: {win} · {t['merged_feature_prs']} feat merged, {t['open_active_prs']} open "
        f"({t['stale_open_prs']} stale), {t['oversized_prs']} 1k+L, "
        f"{t['same_branch_repeat_prs']} repeat-branch / {t['hotfixes_executed']} hotfix · "
        f"Median pick-up: {fmt_hours(t['team_median_pickup_mins'])}"
    )

    actions = []
    if grafana_url.startswith(("http://", "https://")):
        actions.append({"type": "Action.OpenUrl", "title": "Open Grafana Dashboards", "url": grafana_url})

    header = ["Dev", "Mrg", "Opn(St)", "1k+L", "Rewk/HF", "Pick-up", "Reviews (L0/L1-2/L3-4)"]
    col_widths = [2, 1, 1, 1, 1, 1, 2]
    data_rows = []
    for name, s in snapshot["developers"].items():
        rt = s["review_tiers"]
        l0 = rt.get("L0", 0)
        l12 = rt.get("L1", 0) + rt.get("L2", 0)
        l34 = rt.get("L3", 0) + rt.get("L4", 0)
        un = rt.get("UNCLASSIFIED", 0)
        if s["review_comments"]:
            rev_str = f"{s['review_comments']} ({l0}/{l12}/{l34})" + (f" [+{un} unc]" if un else "")
        else:
            rev_str = "0"
        data_rows.append([
            clean_cell(name, 20),
            str(s["merged_feature_prs"]),
            f"{s['open_active_prs']}({s['stale_open_prs']})",
            str(s["oversized_prs"]),
            f"{s['same_branch_repeat_prs']}/{s['hotfixes_executed']}",
            fmt_hours(s["median_pickup_mins"]),
            rev_str,
        ])

    cards = chunk_table_cards(
        f"Engineering PR Report ({n_days} Days)",
        subtitle,
        header,
        col_widths,
        data_rows,
        actions=actions,
    )

    detail_lines: list[str] = []
    if snapshot["flagged_prs"]:
        detail_lines.append("**Flagged PRs (1,000+ Raw LOC or Stale Open)**")
        for fp in snapshot["flagged_prs"][: snapshot.get("detail_cap", 20)]:
            detail_lines.append(f"- `{fp['repo']}#{fp['pr_key']}` ({fp['author']}): {fp['detail']}")
    if snapshot["rework_events"]:
        detail_lines.append("")
        detail_lines.append("**Post-Merge Rework & Hotfix Proxy (not confirmed AWS rollbacks)**")
        for ev in snapshot["rework_events"][: snapshot.get("detail_cap", 20)]:
            root_txt = f" -> root #{ev['root_pr_key']} ({ev['root_author']})" if ev.get("root_pr_key") else ""
            seq_txt = f" [cycle #{ev['rework_cycle_seq']}]" if ev.get("rework_cycle_seq") else ""
            note_txt = f" — {ev['note']}" if ev.get("note") else ""
            detail_lines.append(f"- `{ev['repo']}#{ev['pr_key']}` [{ev['signal_type']}]{seq_txt}{root_txt}{note_txt}")
    l4_ev = [e for e in snapshot["review_evidence"] if e["tier"] == "L4"][:5]
    if l4_ev:
        detail_lines.append("")
        detail_lines.append("**Notable L4 Critical Review Catches**")
        for e in l4_ev:
            detail_lines.append(f"- `{e['repo']}#{e['pr_key']}` by {e['reviewer']}: {e['reason']}")
    if warnings:
        detail_lines.append("")
        detail_lines.append("**Data Notes**")
        for w in warnings[:5]:
            detail_lines.append(f"- {w}")

    if detail_lines:
        cards.extend(chunk_text_cards(f"Flagged PRs & Proxy Details ({win})", detail_lines))

    return cards


def build_team_card(snapshot: dict[str, Any], n_days: int, grafana_url: str) -> dict[str, Any]:
    """Privacy-preserving team summary (omits individual developer review breakdowns)."""
    t = snapshot["totals"]
    win = f"{snapshot['window_start'][:10]} to {snapshot['window_end'][:10]}"
    stale_items = [fp for fp in snapshot["flagged_prs"] if fp["flag"] == "stale"][:10]
    lines = [
        f"- **Feature PRs Merged:** {t['merged_feature_prs']}",
        f"- **Open Active PRs:** {t['open_active_prs']} ({t['stale_open_prs']} stale)",
        f"- **Draft PRs:** {t['draft_prs']}",
        f"- **Oversized PRs (1k+ raw LOC):** {t['oversized_prs']}",
        f"- **Post-Merge Proxy:** {t['same_branch_repeat_prs']} repeat-branch · {t['hotfixes_executed']} hotfixes",
        f"- **Median Pick-up Time:** {fmt_hours(t['team_median_pickup_mins'])}",
        f"- **Human Review Comments:** {t['review_comments']}",
    ]
    if stale_items:
        lines.append("")
        lines.append("**Stale Open PRs Needing Attention**")
        for fp in stale_items:
            lines.append(f"- `{fp['repo']}#{fp['pr_key']}` — {fp['detail']}")

    card: dict[str, Any] = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.5",
        "body": [
            {"type": "TextBlock", "text": f"Team PR Health Snapshot ({n_days} Days)", "size": "Large", "weight": "Bolder", "wrap": True},
            {"type": "TextBlock", "text": f"Window: {win}", "isSubtle": True, "size": "Small", "wrap": True},
            {"type": "TextBlock", "text": "\n".join(lines), "wrap": True, "size": "Small"},
        ],
    }
    if grafana_url.startswith(("http://", "https://")):
        card["actions"] = [{"type": "Action.OpenUrl", "title": "Open Grafana Dashboards", "url": grafana_url}]
    return card


def render_markdown_report(snapshot: dict[str, Any], n_days: int, warnings: list[str]) -> str:
    t = snapshot["totals"]
    lines = [
        f"# Engineering PR Performance Report ({n_days}-Day Window)",
        "",
        f"**Window:** `{snapshot['window_start']}` to `{snapshot['window_end']}`  ",
        "**Note:** Post-merge same-branch repeat PRs and hotfix counts are *proxy signals* (AWS snapshot rollbacks happen outside Git unless explicitly labeled `post-rollback`).",
        "",
        "## 1. Team Snapshot",
        f"- **Feature PRs Merged:** {t['merged_feature_prs']}",
        f"- **Active Open / Draft / Stale PRs:** {t['open_active_prs']} / {t['draft_prs']} / {t['stale_open_prs']}",
        f"- **Abandoned PRs:** {t['abandoned_prs']}",
        f"- **Oversized PRs (1,000+ raw LOC):** {t['oversized_prs']}",
        f"- **Same-Branch Rework / Hotfixes (Proxy):** {t['same_branch_repeat_prs']} / {t['hotfixes_executed']}",
        f"- **Team Median Pick-up Time:** {fmt_hours(t['team_median_pickup_mins'])}",
        f"- **Human Review Comments Graded:** {t['graded_comments']} / {t['review_comments']}",
        "",
        "## 2. Developer Metrics Matrix",
        "| Developer | Merged (Feat) | Open (Draft/Stale) | Aband. | 1k+ Raw LOC | Repeat Branch | Hotfixes Exec. | Pick-up (P50) | Reviews (PRs / Cmts / Share) | Mix (L0/L1-2/L3-4/Unc) | Quality Idx |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for name, s in snapshot["developers"].items():
        rt = s["review_tiers"]
        mix = f"{rt.get('L0',0)}/{rt.get('L1',0)+rt.get('L2',0)}/{rt.get('L3',0)+rt.get('L4',0)}/{rt.get('UNCLASSIFIED',0)}"
        qidx = f"{s['weighted_review_index']:.2f}" if s["weighted_review_index"] is not None else "N/A"
        lines.append(
            f"| {name} | {s['merged_feature_prs']} | {s['open_active_prs']} ({s['draft_prs']}/{s['stale_open_prs']}) | "
            f"{s['abandoned_prs']} | {s['oversized_prs']} | {s['same_branch_repeat_prs']} | {s['hotfixes_executed']} | "
            f"{fmt_hours(s['median_pickup_mins'])} | {s['reviews_given_prs']} / {s['review_comments']} / {s['review_load_share_pct']}% | {mix} | {qidx} |"
        )

    lines.extend(["", "## 3. Flagged PR Register (1,000+ Raw LOC & Stale Open)"])
    if snapshot["flagged_prs"]:
        lines.append("| Type | Repo / PR | Author | Detail |")
        lines.append("| :--- | :--- | :--- | :--- |")
        for fp in snapshot["flagged_prs"]:
            lines.append(f"| `{fp['flag']}` | `{fp['repo']}#{fp['pr_key']}` | {fp['author']} | {fp['detail']} |")
    else:
        lines.append("_None flagged in this window._")

    lines.extend(["", "## 4. Post-Merge Rework & Hotfix Proxy Register"])
    if snapshot["rework_events"]:
        lines.append("| PR | Signal | Branch | Linked Root | Cycle # | Gap (days) | Confidence / Note |")
        lines.append("| :--- | :--- | :--- | :--- | :---: | :---: | :--- |")
        for ev in snapshot["rework_events"]:
            root = f"#{ev['root_pr_key']} ({ev['root_author']})" if ev.get("root_pr_key") else "Unlinked"
            gap = str(ev["days_since_prev_merge"]) if ev.get("days_since_prev_merge") is not None else "—"
            seq = str(ev["rework_cycle_seq"]) if ev.get("rework_cycle_seq") is not None else "—"
            note = f" — {ev['note']}" if ev.get("note") else ""
            lines.append(
                f"| `{ev['repo']}#{ev['pr_key']}` ({ev['author']}) | `{ev['signal_type']}` | `{ev['branch']}` | {root} | {seq} | {gap} | {ev['confidence']}{note} |"
            )
    else:
        lines.append("_No repeat-branch or hotfix events in this window._")

    lines.extend(["", "## 5. Review Quality Evidence (L4 / L3 / L0)"])
    if snapshot["review_evidence"]:
        for e in snapshot["review_evidence"][:40]:
            lines.append(f"- **[{e['tier']}]** `{e['repo']}#{e['pr_key']}` (`comment:{e['comment_id']}`) by {e['reviewer']} — {e['reason']}")
    else:
        lines.append("_No L4/L3/L0 evidence entries generated._")

    if warnings:
        lines.extend(["", "## 6. Data Caveats & Warnings"])
        for w in warnings:
            lines.append(f"- {w}")

    return "\n".join(lines) + "\n"


def post_teams_card(webhook_url: str, card_content: dict[str, Any]) -> None:
    if requests is None:
        raise RuntimeError("requests package is required to post to Teams.")
    raw = json.dumps(wrap_adaptive_card(card_content), ensure_ascii=False).encode("utf-8")
    if len(raw) > MAX_CARD_BYTES:
        raise ValueError(f"Adaptive Card payload exceeds {MAX_CARD_BYTES} bytes: {len(raw)}")
    for attempt in range(4):
        resp = requests.post(
            webhook_url,
            data=raw,
            headers={"Content-Type": "application/json"},
            timeout=30,
        )
        if resp.status_code in (200, 202):
            return
        if resp.status_code == 429:
            time.sleep(int(resp.headers.get("Retry-After", str(5 * (attempt + 1)))))
            continue
        if resp.status_code >= 500 and attempt < 3:
            time.sleep(4 * (attempt + 1))
            continue
        resp.raise_for_status()
    raise RuntimeError("Teams webhook failed after 4 attempts.")


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Generate N-day DevLake PR report and post to Teams.")
    parser.add_argument("--dry-run", action="store_true", help="Write local files without posting to Teams.")
    args = parser.parse_args()

    n_days = int(os.getenv("REPORT_EVERY_N_DAYS", "15"))
    root = Path(os.getenv("BASE_DIR") or Path(__file__).resolve().parents[1])
    rubric_path = Path(os.getenv("RUBRIC_PATH", root / "config" / "review_rubric.yaml"))
    reports_dir = Path(os.getenv("REPORTS_DIR", root / "reports"))
    state_dir = Path(os.getenv("STATE_DIR", root / "state"))
    grafana_url = os.getenv("GRAFANA_URL", "").strip()
    repo_filters = [r.strip() for r in os.getenv("REPO_FILTER", "").split(",") if r.strip()]
    tz_name = os.getenv("TIMEZONE", "Asia/Dhaka")

    rubric = load_rubric(rubric_path)
    lookback_days = int(rubric["post_merge_rework"].get("history_lookback_days", 45))

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    window_start = now_utc - timedelta(days=n_days)
    lookback_start = now_utc - timedelta(days=max(lookback_days, n_days))

    if ZoneInfo is not None:
        try:
            stamp = datetime.now(ZoneInfo(tz_name)).strftime("%Y-%m-%d")
        except Exception:
            stamp = now_utc.strftime("%Y-%m-%d")
    else:
        stamp = now_utc.strftime("%Y-%m-%d")

    if pymysql is None:
        raise RuntimeError("pymysql is required to connect to DevLake MySQL.")

    db_name = os.getenv("MYSQL_DB", "lake")
    conn = pymysql.connect(
        host=os.getenv("MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        user=os.getenv("MYSQL_USER", "merico"),
        password=os.getenv("MYSQL_PASS", ""),
        database=db_name,
        cursorclass=pymysql.cursors.DictCursor,
    )
    try:
        prs, raw_comments, fetch_meta = fetch_devlake_data(
            conn, db_name, window_start, lookback_start, repo_filters
        )
    finally:
        conn.close()

    pseudonymize = os.getenv("LLM_PSEUDONYMIZE", "true").lower() in ("1", "true", "yes")
    pseudo = Pseudonymizer(enabled=pseudonymize)
    grades, exported_threads, llm_warnings = classify_comments_llm(raw_comments, rubric, pseudo)
    all_warnings = list(fetch_meta.get("warnings", [])) + llm_warnings

    snapshot = analyze_snapshot(prs, raw_comments, grades, rubric, window_start, now_utc)
    leads_cards = build_leads_cards(snapshot, n_days, grafana_url, all_warnings)
    team_webhook = os.getenv("TEAMS_TEAM_WEBHOOK_URL", "").strip()
    team_card = build_team_card(snapshot, n_days, grafana_url) if team_webhook else None
    markdown = render_markdown_report(snapshot, n_days, all_warnings)

    reports_dir.mkdir(parents=True, exist_ok=True)
    (reports_dir / f"report_{stamp}.json").write_text(
        json.dumps(snapshot, default=str, indent=2), encoding="utf-8"
    )
    (reports_dir / f"report_{stamp}.md").write_text(markdown, encoding="utf-8")
    (reports_dir / f"review_threads_{stamp}.json").write_text(
        json.dumps(exported_threads, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (reports_dir / f"cards_{stamp}.json").write_text(
        json.dumps({"leads_cards": leads_cards, "team_card": team_card}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if pseudonymize and pseudo.export_map():
        pii_path = reports_dir / f"pii_map_{stamp}.json"
        pii_path.write_text(json.dumps(pseudo.export_map(), indent=2), encoding="utf-8")
        try:
            os.chmod(pii_path, 0o600)
        except OSError:
            pass

    print(f"Saved report_{stamp}.json, report_{stamp}.md, and {len(leads_cards)} Teams card(s) to {reports_dir}")

    if args.dry_run:
        print("[DRY RUN] Skipping Teams webhook POST.")
        return 0

    leads_webhook = os.environ.get("TEAMS_WEBHOOK_URL", "").strip()
    if not leads_webhook:
        raise RuntimeError("TEAMS_WEBHOOK_URL is not set.")

    # Track posted cards per report stamp so a retry after a partial failure doesn't duplicate.
    state_dir.mkdir(parents=True, exist_ok=True)
    posted_path = state_dir / f"posted_{stamp}.json"
    try:
        posted = set(json.loads(posted_path.read_text()))
    except (OSError, ValueError):
        posted = set()

    def _post(tag: str, url: str, card: dict[str, Any]) -> None:
        if tag in posted:
            return
        post_teams_card(url, card)
        posted.add(tag)
        posted_path.write_text(json.dumps(sorted(posted)))
        time.sleep(1.5)  # stay comfortably under Teams 4 req/sec limit

    for i, card in enumerate(leads_cards):
        _post(f"leads_{i}", leads_webhook, card)
    if team_webhook and team_card is not None:
        _post("team", team_webhook, team_card)

    print(f"Posted {len(leads_cards)} leads card(s)" + (" + 1 team card." if team_card else "."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
