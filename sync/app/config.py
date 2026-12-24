import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from .mapping import DUE_DATE_FIELD, StateConfig, state_config

DEFAULT_TICKET_TYPES = ["User Story", "Bug", "Task", "Product Backlog Item", "Issue"]


@dataclass(frozen=True)
class Config:
    org: str
    pat: str = field(repr=False)
    projects: list[str]
    repos: list[str] | None  # lower case; None = every repository
    ticket_types: list[str]
    lookback_days: int
    concurrency: int
    due_date_field: str
    states: StateConfig


@dataclass(frozen=True)
class CheckConfig:
    time: str  # HH:MM
    tz: str
    webhook_url: str = field(repr=False)
    max_pr_age_days: int


def _csv(value: str | None) -> list[str]:
    return [x.strip() for x in (value or "").split(",") if x.strip()]


def _get(env: Mapping[str, str], key: str, default: str) -> str:
    return (env.get(key) or "").strip() or default  # compose passes unset settings as empty strings


def _need(env: Mapping[str, str], key: str) -> str:
    value = _get(env, key, "")
    if not value:
        raise ValueError(f"{key} is not set")
    return value


def load_config(env: Mapping[str, str]) -> Config:
    org, pat = _need(env, "AZURE_DEVOPS_ORG"), _need(env, "AZURE_DEVOPS_PAT")
    projects = _csv(_need(env, "AZURE_DEVOPS_PROJECTS"))
    if not projects:
        raise ValueError("AZURE_DEVOPS_PROJECTS is empty")
    return Config(
        org=org, pat=pat, projects=projects,
        repos=[r.lower() for r in _csv(env.get("AZURE_DEVOPS_REPOS"))] or None,
        ticket_types=_csv(env.get("TICKET_TYPES")) or DEFAULT_TICKET_TYPES,
        lookback_days=int(_get(env, "LOOKBACK_DAYS", "45")),
        concurrency=int(_get(env, "SYNC_CONCURRENCY", "4")),
        due_date_field=_get(env, "DUE_DATE_FIELD", DUE_DATE_FIELD),
        states=state_config(env),
    )


def load_check_config(env: Mapping[str, str]) -> CheckConfig:
    time, tz = _get(env, "CHECK_TIME", "08:00"), _get(env, "CHECK_TZ", "Asia/Dhaka")
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time):
        raise ValueError(f'CHECK_TIME must look like 08:00, got "{time}"')
    try:
        ZoneInfo(tz)
    except (KeyError, ValueError, OSError):
        raise ValueError(f'CHECK_TZ is not a known timezone: "{tz}"') from None
    return CheckConfig(time, tz, _get(env, "TEAMS_CHECK_WEBHOOK_URL", ""), int(_get(env, "CHECK_PR_MAX_AGE_DAYS", "45")))
