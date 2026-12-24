import json
import traceback

import httpx
import pytest

from app.teams import post_message

URL = "https://hook.example/secret-sig"


def server(*answers):
    calls = []

    def handler(req):
        calls.append(req)
        a = answers[len(calls) - 1]
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a)
    return calls, {"transport": httpx.MockTransport(handler), "sleep": lambda s: None}


def test_retries_until_accepted_and_sends_bengali_unescaped():
    calls, o = server(500, httpx.ConnectError("reset"), 202)
    post_message(URL, {"a": "বাংলা"}, **o)
    assert len(calls) == 3 and str(calls[0].url) == URL and calls[0].method == "POST"
    assert calls[0].headers["content-type"] == "application/json"
    assert json.loads(calls[0].content) == {"a": "বাংলা"} and "বাংলা".encode() in calls[0].content


@pytest.mark.parametrize("answers", [(500, 500, 503), tuple(httpx.ConnectError("failed " + URL) for _ in range(3))])
def test_gives_up_after_three_tries_without_leaking_the_url(answers):
    calls, o = server(*answers)
    with pytest.raises(RuntimeError) as e:
        post_message(URL, {}, **o)
    assert len(calls) == 3
    assert "secret" not in "".join(traceback.format_exception(e.value))
