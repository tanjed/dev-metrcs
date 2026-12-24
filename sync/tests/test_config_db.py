import re
from pathlib import Path

import pytest

from app.azure import existing_fields
from app.config import load_check_config, load_config
from app.db import MIGRATIONS, TABLES, upsert_sql

BASE = {"AZURE_DEVOPS_ORG": "o", "AZURE_DEVOPS_PAT": "p", "AZURE_DEVOPS_PROJECTS": "A"}


def test_upsert_is_idempotent_and_never_rewrites_key_columns():
    sql = upsert_sql("pr", 2)
    assert sql.startswith("INSERT INTO `pr` (`pr_id`, `repo`")
    assert "AS new ON DUPLICATE KEY UPDATE" in sql
    assert "`pr_id` = new" not in sql
    assert "`status` = new.`status`" in sql
    assert sql.count("%s") == 2 * len(TABLES["pr"].cols)


def test_key_only_tables_still_produce_a_valid_upsert():
    for table in ("work_item_pr", "pr_label"):
        sql = upsert_sql(table, 1)
        assert sql.startswith("INSERT IGNORE INTO") and "ON DUPLICATE" not in sql
    with pytest.raises(KeyError):
        upsert_sql("nope", 1)


def test_every_table_lists_its_keys_as_columns():
    for t in TABLES.values():
        assert set(t.key) <= set(t.cols)


SCHEMA = (Path(__file__).parents[1] / "app/schema.sql").read_text()


def test_added_columns_have_a_migration():
    assert sorted(f"{t}.{c}" for t, c, _ in MIGRATIONS) == ["comment_grade.rejected", "comment_grade.replies", "pr.url", "work_item.due_date", "work_item.url"]
    for table, column, ddl in MIGRATIONS:
        assert table not in TABLES or column in TABLES[table].cols
        created = SCHEMA.split(f"EXISTS {table} (")[1].split(");")[0]
        assert re.search(rf"^  {column} ", created, re.M)
        assert re.search(rf"ALTER TABLE {table} ADD COLUMN {column}\b", ddl)


def test_config_requires_org_pat_and_projects():
    with pytest.raises(ValueError, match="AZURE_DEVOPS_ORG"):
        load_config({})
    with pytest.raises(ValueError, match="AZURE_DEVOPS_PROJECTS"):
        load_config({**BASE, "AZURE_DEVOPS_PROJECTS": " , "})


def test_config_parses_lists_and_defaults():
    c = load_config({**BASE, "AZURE_DEVOPS_PROJECTS": "A, B", "AZURE_DEVOPS_REPOS": "Orders-API,legacy", "LOOKBACK_DAYS": "30"})
    assert (c.projects, c.repos, c.lookback_days) == (["A", "B"], ["orders-api", "legacy"], 30)
    d = load_config({**BASE, "LOOKBACK_DAYS": ""})
    assert (d.repos, d.lookback_days) == (None, 45)
    assert d.ticket_types == ["User Story", "Bug", "Task", "Product Backlog Item", "Issue"]
    assert load_config({**BASE, "TICKET_TYPES": "Bug, Task"}).ticket_types == ["Bug", "Task"]
    assert d.due_date_field == "Microsoft.VSTS.Scheduling.DueDate"
    assert load_config({**BASE, "DUE_DATE_FIELD": " Custom.Due "}).due_date_field == "Custom.Due"


def test_config_repr_hides_the_pat():
    assert "s3cret" not in repr(load_config({**BASE, "AZURE_DEVOPS_PAT": "s3cret"}))


def test_check_config_defaults_and_clear_errors():
    c = load_check_config({})
    assert (c.time, c.tz, c.webhook_url) == ("08:00", "Asia/Dhaka", "")
    with pytest.raises(ValueError, match="CHECK_TIME"):
        load_check_config({"CHECK_TIME": "25:00"})
    with pytest.raises(ValueError, match="CHECK_TZ"):
        load_check_config({"CHECK_TZ": "Mars/Base"})


def test_existing_fields_ignores_case():
    assert existing_fields(["A.b", "C.d"], ["a.B"]) == ["A.b"]
