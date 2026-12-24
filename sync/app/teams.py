import time
from collections.abc import Callable

import httpx

from .card import encode

TRIES = 3


def post_message(url: str, message: dict, *, transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep) -> None:
    """Post to a Teams Workflows webhook. The URL is a secret: keep it out of errors and logs."""
    problem = ""
    with httpx.Client(transport=transport, timeout=30) as http:
        for attempt in range(1, TRIES + 1):
            try:
                r = http.post(url, content=encode(message), headers={"Content-Type": "application/json"})
                if r.is_success:
                    return
                problem = f"HTTP {r.status_code}"
            except (httpx.HTTPError, httpx.InvalidURL) as e:
                problem = f"network error {type(e).__name__}"  # str(e) may contain the URL
            if attempt < TRIES:
                sleep(2**attempt)
    raise RuntimeError(f"Teams did not accept the message after {TRIES} tries ({problem})")
