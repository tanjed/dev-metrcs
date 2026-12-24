"""MySQL access. Datetimes are timezone-aware UTC outside this file and stored as plain UTC."""
import ssl
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor


@dataclass(frozen=True)
class Table:
    key: tuple[str, ...]
    cols: tuple[str, ...]


def _table(key: str, cols: str) -> Table:
    return Table(tuple(key.split()), tuple(cols.split()))


TABLES = {
    "pr": _table("pr_id", "pr_id repo project title author source_branch target_branch status is_draft created_at first_review_at merged_at closed_at files_changed url synced_at"),
    "pr_comment": _table("pr_id thread_id comment_id", "pr_id thread_id comment_id author created_at body"),
    "pr_label": _table("pr_id label", "pr_id label"),
    "work_item": _table("id", "id project type title assignee state state_category created_at activated_at closed_at points due_date iteration changed_at url synced_at"),
    "person": _table("unique_name", "unique_name name seen_at"),
    "work_item_pr": _table("work_item_id pr_id", "work_item_id pr_id"),
}

# Columns added after the first release: CREATE TABLE IF NOT EXISTS will not add them to an existing table.
MIGRATIONS = [
    ("pr", "url", "ALTER TABLE pr ADD COLUMN url VARCHAR(600) NULL"),
    ("work_item", "due_date", "ALTER TABLE work_item ADD COLUMN due_date DATETIME(3) NULL"),
    ("work_item", "url", "ALTER TABLE work_item ADD COLUMN url VARCHAR(600) NULL"),
    ("comment_grade", "rejected", "ALTER TABLE comment_grade ADD COLUMN rejected TINYINT(1) NOT NULL DEFAULT 0"),
    ("comment_grade", "replies", "ALTER TABLE comment_grade ADD COLUMN replies INT NOT NULL DEFAULT 0"),
]


def upsert_sql(table: str, rows: int) -> str:
    t = TABLES[table]
    cols = ", ".join(f"`{c}`" for c in t.cols)
    values = ", ".join(["(" + ", ".join(["%s"] * len(t.cols)) + ")"] * rows)
    update = [c for c in t.cols if c not in t.key]
    if not update:  # key-only table: a duplicate is already the row
        return f"INSERT IGNORE INTO `{table}` ({cols}) VALUES {values}"
    return f"INSERT INTO `{table}` ({cols}) VALUES {values} AS new ON DUPLICATE KEY UPDATE " + ", ".join(f"`{c}` = new.`{c}`" for c in update)


def _to_db(value):
    return value.astimezone(UTC).replace(tzinfo=None) if isinstance(value, datetime) else value


def _from_db(row: dict) -> dict:
    return {k: v.replace(tzinfo=UTC) if isinstance(v, datetime) else v for k, v in row.items()}


class Db:
    def __init__(self, env: Mapping[str, str]):
        # caching_sha2_password needs TLS when the server's auth cache is cold. MySQL ships a self-signed certificate and
        # this link never leaves the compose network, so encrypt without verifying it.
        tls = ssl.create_default_context()
        tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
        self._options = dict(
            host=env.get("MYSQL_HOST") or "mysql", port=int(env.get("MYSQL_PORT") or 3306), user=env.get("MYSQL_USER"), password=env.get("MYSQL_PASSWORD"),
            database=env.get("MYSQL_DATABASE") or "lake", charset="utf8mb4", cursorclass=DictCursor, init_command="SET time_zone = '+00:00'", connect_timeout=10,
            ssl=None if env.get("MYSQL_SSL") == "0" else tls)

    @contextmanager
    def _transaction(self):
        connection = pymysql.connect(**self._options)
        try:
            with connection.cursor() as cursor:
                yield cursor
            connection.commit()  # on an error, closing without a commit rolls back
        finally:
            connection.close()

    def query(self, sql: str, args: Sequence = ()) -> list[dict]:
        with self._transaction() as c:
            c.execute(sql, [_to_db(a) for a in args])
            return [_from_db(r) for r in c.fetchall()]

    def init(self) -> None:
        with self._transaction() as c:
            for statement in (Path(__file__).parent / "schema.sql").read_text().split(";"):
                if statement.strip():
                    c.execute(statement)
            for table, column, ddl in MIGRATIONS:
                c.execute("SELECT 1 FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s", (table, column))
                if not c.fetchone():
                    c.execute(ddl)

    @staticmethod
    def _upsert(c, table: str, rows: list[dict]) -> None:
        cols = TABLES[table].cols
        for i in range(0, len(rows), 500):
            chunk = rows[i:i + 500]
            c.execute(upsert_sql(table, len(chunk)), [_to_db(r.get(k)) for r in chunk for k in cols])

    def upsert(self, table: str, rows: list[dict]) -> None:
        if rows:
            with self._transaction() as c:
                self._upsert(c, table, rows)

    def replace_pr_links(self, pr_ids: list[int], links: list[dict]) -> None:
        """Links are replaced, not added: a ticket unlinked in Azure must disappear here too."""
        if pr_ids:
            with self._transaction() as c:
                c.execute("DELETE FROM work_item_pr WHERE pr_id IN %s", (pr_ids,))
                self._upsert(c, "work_item_pr", links)

    def doing_work_item_ids(self) -> list[int]:
        return [r["id"] for r in self.query("SELECT id FROM work_item WHERE state_category = 'DOING'")]

    def load_check_data(self, run_at: datetime) -> dict[str, list[dict]]:
        """Only rows refreshed by the sync that ran at `run_at`; anything older may be out of date."""
        return {
            "prs": self.query("SELECT * FROM pr WHERE status = 'OPEN' AND synced_at = %s", (run_at,)),
            "links": self.query("SELECT l.* FROM work_item_pr l JOIN pr ON pr.pr_id = l.pr_id WHERE pr.status = 'OPEN' AND pr.synced_at = %s", (run_at,)),
            "tickets": self.query("SELECT * FROM work_item WHERE synced_at = %s", (run_at,)),
        }

    def get_job_day(self, job: str) -> str | None:
        """Last local day (YYYY-MM-DD) the daily job finished; a string both ways, so no timezone can shift it."""
        rows = self.query("SELECT CAST(last_day AS CHAR) AS d FROM job_run WHERE job = %s", (job,))
        return rows[0]["d"] if rows else None

    def set_job_day(self, job: str, day: str) -> None:
        self.query("REPLACE INTO job_run (job, last_day) VALUES (%s, %s)", (job, day))
