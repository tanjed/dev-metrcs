"""Anthropic first; Gemini when Anthropic is not set up, at a limit, or down."""
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta

import httpx
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.models import Model
from pydantic_ai.usage import RunUsage

REST = timedelta(minutes=15)  # how long a model that is down is left alone


def is_outage(e: Exception) -> bool:
    """Overload, limits, a refused key or no credit: the request itself is fine, so another model or a later try can answer it."""
    if not isinstance(e, ModelAPIError):
        return False
    return getattr(e, "status_code", None) not in (400, 413, 422) or any(w in str(e).lower() for w in ("credit", "usage limit", "api key"))


def make_model(name: str, env: Mapping[str, str], *, http_client: httpx.AsyncClient | None = None, first_wait: float = 5) -> Model | str:
    provider, _, model = name.partition(":")
    if provider != "google":
        return name
    from google.genai.types import HttpRetryOptions
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider
    # The free plan allows few requests a minute, so a short wait must not end a review half way.
    retry = HttpRetryOptions(attempts=5, initial_delay=first_wait, max_delay=60)
    return GoogleModel(model, provider=GoogleProvider(api_key=env["GEMINI_API_KEY"], http_client=http_client, retry_options=retry))


class Chain:
    """Call it like one model; returns the answer and the name of the model that gave it."""

    def __init__(self, runs: Sequence[tuple[str, Callable]], *, now: Callable[[], datetime] = lambda: datetime.now(UTC), log: Callable[[str], None] = print):
        self._runs, self._now, self._log = runs, now, log
        self._down: dict[str, tuple[datetime, Exception]] = {}

    def __call__(self, *args, usage: RunUsage):
        error = None
        for name, run in self._runs:
            since, error = self._down.get(name, (None, error))
            if since and self._now() - since < REST:
                continue
            own = RunUsage()
            try:
                answer = run(*args, usage=own)
            except Exception as e:
                if not is_outage(e):
                    raise
                self._log(f"{name} is not available: {str(e)[:300]}")
                self._down[name], error = (self._now(), e), e
                continue
            finally:
                usage.incr(own)
            self._down.pop(name, None)
            return answer, name
        raise error
