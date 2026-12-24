import re
from collections.abc import Collection, Mapping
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
    max_age_days: int


@dataclass(frozen=True)
class CommentFilter:
    """Every filter that is set must match; tickets listed by number always match. Nothing set = every ticket."""
    types: frozenset[str]
    projects: frozenset[str]
    tags: frozenset[str]
    tickets: frozenset[int]

    def matches(self, *, id: int, type: str | None, project: str | None, tags: Collection[str] | None) -> bool:
        """tags=None: not known yet, so do not judge by them."""
        if id in self.tickets:
            return True
        if not (self.types or self.projects or self.tags):
            return not self.tickets
        return ((not self.types or (type or "").lower() in self.types) and (not self.projects or (project or "").lower() in self.projects)
                and (not self.tags or tags is None or not self.tags.isdisjoint(t.lower() for t in tags)))


@dataclass(frozen=True)
class WatchConfig:
    pr_webhook_url: str = field(repr=False)
    comment_webhook_url: str = field(repr=False)
    comment_filter: CommentFilter
    reviewers: int
    away: list[str]
    ai_review: bool
    write_pat: str = field(repr=False)  # empty = AI findings stay in our database

    @property
    def prs_on(self) -> bool:
        return bool(self.pr_webhook_url) or self.ai_review

    @property
    def comments_on(self) -> bool:
        return bool(self.comment_webhook_url)

    @property
    def ai_post(self) -> bool:
        return bool(self.write_pat)


def _csv(value: str | None) -> list[str]:
    return [x.strip() for x in (value or "").split(",") if x.strip()]


def _get(env: Mapping[str, str], key: str, default: str) -> str:
    return (env.get(key) or "").strip() or default  # compose passes unset settings as empty strings


def _number(key: str, value: str, low: int = 1) -> int:
    if not value.isascii() or not value.isdigit() or int(value) < low:
        raise ValueError(f'{key} must be a whole number from {low} up, got "{value}"')
    return int(value)


def _switch(env: Mapping[str, str], key: str) -> bool:
    value = _get(env, key, "0").lower()
    if value not in ("0", "1", "true", "false", "yes", "no", "on", "off"):
        raise ValueError(f'{key} must be 1 or 0, got "{value}"')
    return value in ("1", "true", "yes", "on")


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
    return CheckConfig(time, tz, _get(env, "TEAMS_CHECK_WEBHOOK_URL", ""), int(_get(env, "CHECK_MAX_AGE_DAYS", "45")))


def load_watch_config(env: Mapping[str, str]) -> WatchConfig:
    def names(key: str) -> frozenset[str]:
        return frozenset(x.lower() for x in _csv(env.get(key)))
    review, post = _switch(env, "AI_REVIEW"), _switch(env, "AI_REVIEW_POST")
    return WatchConfig(
        pr_webhook_url=_get(env, "TEAMS_PR_WEBHOOK_URL", ""), comment_webhook_url=_get(env, "TEAMS_COMMENT_WEBHOOK_URL", ""),
        comment_filter=CommentFilter(names("COMMENT_TYPES"), names("COMMENT_PROJECTS"), names("COMMENT_TAGS"), frozenset(_number("COMMENT_TICKETS", x.lstrip("#")) for x in _csv(env.get("COMMENT_TICKETS")))),
        reviewers=_number("REVIEWERS_PER_PR", _get(env, "REVIEWERS_PER_PR", "2")), away=_csv(env.get("REVIEWERS_AWAY")),
        ai_review=review, write_pat=_need(env, "AZURE_DEVOPS_WRITE_PAT") if review and post else "",
    )


@dataclass(frozen=True)
class AiConfig:
    review: bool
    grading: bool
    models: tuple[str, ...]  # in the order they are tried
    grading_models: tuple[str, ...]
    effort: str
    max_per_day: int
    max_tokens: int  # per review


def _models(env: Mapping[str, str], key: str, default: str) -> tuple[str, ...]:
    """The models to try, in order: Anthropic, then Gemini. One without a key is left out."""
    found = []
    for name, model, provider, secret in ((key, _get(env, key, default), "anthropic", "ANTHROPIC_API_KEY"),
                                          ("AI_FALLBACK_MODEL", _get(env, "AI_FALLBACK_MODEL", "google:gemini-3.8-flash"), "google", "GEMINI_API_KEY")):
        if not model.startswith(f"{provider}:") or model == f"{provider}:":
            raise ValueError(f'{name} must look like {provider}:<model>, got "{model}"')
        if _get(env, secret, ""):
            found.append(model)
    return tuple(found)


def load_ai_config(env: Mapping[str, str]) -> AiConfig:
    main = _get(env, "AI_MODEL", "anthropic:claude-opus-5-6")
    cfg = AiConfig(_switch(env, "AI_REVIEW"), _switch(env, "AI_GRADING"), _models(env, "AI_MODEL", main), _models(env, "AI_GRADING_MODEL", main), _get(env, "AI_EFFORT", "high"),
                   _number("AI_REVIEW_MAX_PER_DAY", _get(env, "AI_REVIEW_MAX_PER_DAY", "30")),
                   _number("AI_REVIEW_MAX_TOKENS", _get(env, "AI_REVIEW_MAX_TOKENS", "3000000")))
    if (cfg.review or cfg.grading) and not cfg.models:
        raise ValueError("AI_REVIEW and AI_GRADING need ANTHROPIC_API_KEY or GEMINI_API_KEY")
    return cfg
