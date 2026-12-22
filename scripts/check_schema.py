#!/usr/bin/env python3
"""Post-sync diagnostic for Apache DevLake MySQL schema and Azure DevOps data."""

import os
import sys
import pymysql


def load_env(path: str):
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def main():
    root = os.environ.get("BASE_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_file = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "config", "pipeline.env")
    load_env(env_file)
    load_env(os.path.join(root, ".env"))  # MYSQL_USER / MYSQL_PASSWORD
    os.environ.setdefault("MYSQL_PASS", os.environ.get("MYSQL_PASSWORD", ""))

    conn = pymysql.connect(
        host=os.environ.get("MYSQL_HOST", "127.0.0.1"),
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ.get("MYSQL_USER", "merico"),
        password=os.environ.get("MYSQL_PASS", "merico"),
        database=os.environ.get("MYSQL_DB", "lake"),
        cursorclass=pymysql.cursors.DictCursor,
    )
    tables = [
        "pull_requests",
        "pull_request_comments",
        "pull_request_commits",
        "pull_request_labels",
        "commits",
        "accounts",
        "project_pr_metrics",
        "repos",
    ]
    try:
        with conn.cursor() as cur:
            for t in tables:
                cur.execute(
                    """
                    SELECT COLUMN_NAME, DATA_TYPE
                    FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
                    ORDER BY ORDINAL_POSITION
                    """,
                    (os.environ.get("MYSQL_DB", "lake"), t),
                )
                cols = cur.fetchall()
                if not cols:
                    print(f"[MISSING] Table '{t}' not found.")
                    continue
                cur.execute(f"SELECT COUNT(*) AS cnt FROM `{t}`")
                cnt = cur.fetchone()["cnt"]
                col_names = ", ".join(c["COLUMN_NAME"] for c in cols)
                print(f"[OK] {t}: {cnt} rows")
                print(f"     cols: {col_names}")

            print("\n--- Quick Azure DevOps Sanity Checks ---")
            try:
                cur.execute("SELECT status, COUNT(*) AS cnt FROM pull_requests GROUP BY status")
                print("PR statuses:", cur.fetchall())
            except Exception as exc:
                print("PR status query error:", exc)

            try:
                cur.execute(
                    "SELECT COUNT(*) AS total, SUM(CASE WHEN pr_pickup_time IS NOT NULL THEN 1 ELSE 0 END) AS with_pickup FROM project_pr_metrics"
                )
                row = cur.fetchone()
                print("project_pr_metrics:", row)
                if not row or row["total"] == 0:
                    print(
                        "  [WARNING] project_pr_metrics is empty! Enable the DORA plugin on your "
                        "DevLake Project so pickup/review/cycle times populate (avoids DevLake Issue #9225)."
                    )
            except Exception as exc:
                print("project_pr_metrics check error:", exc)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
