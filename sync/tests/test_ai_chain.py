import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.usage import RunUsage

from app.ai_chain import Chain, is_outage

BUSY = ModelHTTPError(429, "claude")


class Rig:
    def __init__(self, **errors):
        self.errors, self.calls, self.at = errors, [], datetime(2026, 12, 25, tzinfo=UTC)
        self.chain = Chain([(n, self.runner(n)) for n in ("claude", "gemini")], now=lambda: self.at, log=lambda m: None)

    def runner(self, name):
        def run(text, *, usage):
            self.calls.append(name)
            usage.input_tokens += 5
            if self.errors.get(name): raise self.errors[name]
            return f"{name}:{text}"
        return run


def test_the_first_model_answers_when_it_can():
    r = Rig()
    assert r.chain("x", usage=RunUsage()) == ("claude:x", "claude") and r.calls == ["claude"]


def test_the_fallback_answers_during_an_outage_and_the_first_model_comes_back_later():
    r, usage = Rig(claude=BUSY), RunUsage()
    assert r.chain("x", usage=usage) == ("gemini:x", "gemini") and usage.input_tokens == 10
    r.chain("y", usage=RunUsage())
    assert r.calls == ["claude", "gemini", "gemini"], "a model that is down is not asked again at once"
    r.errors, r.at = {}, r.at + timedelta(minutes=16)
    assert r.chain("z", usage=RunUsage())[1] == "claude"


def test_an_error_that_is_not_an_outage_does_not_send_the_work_elsewhere():
    r = Rig(claude=ValueError("bad"))
    with pytest.raises(ValueError):
        r.chain("x", usage=RunUsage())
    assert r.calls == ["claude"]


def test_when_everything_is_down_the_caller_learns_that_it_is_an_outage():
    r = Rig(claude=BUSY, gemini=ModelHTTPError(503, "gemini"))
    for _ in range(2):
        with pytest.raises(Exception) as e:
            r.chain("x", usage=RunUsage())
        assert is_outage(e.value)
    assert r.calls == ["claude", "gemini"]


@pytest.mark.parametrize("message", ["Your credit balance is too low", "You have reached your specified API usage limits", "API key not valid. Please pass a valid API key."])
def test_limits_and_keys_reported_as_a_bad_request_are_outages(message):
    assert is_outage(ModelHTTPError(400, "m", {"error": {"message": message}})) and not is_outage(ModelHTTPError(400, "m", {"error": {"message": "prompt is too long"}}))


def test_request_that_reaches_gemini():
    from app.ai_chain import make_model
    from app.ai_review import build_agent, review
    from tests.test_ai_review import PR, FakeCheckout
    seen = []
    def answer(req):
        seen.append(req)
        if len(seen) == 1:
            return httpx.Response(429, json={"error": {"code": 429, "message": "slow down", "status": "RESOURCE_EXHAUSTED"}})
        result = {"summary": "ok", "findings": []}
        body = json.loads(req.content)
        tools = [f["name"] for t in body.get("tools", []) for f in t.get("functionDeclarations", t.get("function_declarations", []))]
        part = {"functionCall": {"name": "final_result", "args": result}} if "final_result" in tools else {"text": json.dumps(result)}
        return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 9, "candidatesTokenCount": 3, "totalTokenCount": 12}})
    model = make_model("google:gemini-3.8-flash", {"GEMINI_API_KEY": "secret-key"}, http_client=httpx.AsyncClient(transport=httpx.MockTransport(answer), timeout=60), first_wait=0.01)
    usage = RunUsage()
    assert review(build_agent(model, "CRITERIA", "xhigh"), PR, FakeCheckout(), max_tokens=100_000, usage=usage).summary == "ok"
    assert len(seen) == 2, "a short limit is waited out"
    text = seen[1].content.decode()
    assert "gemini-3.8-flash" in str(seen[1].url) and "secret-key" not in str(seen[1].url)
    assert "CRITERIA" in text and "read_file" in text and "HIGH" in text.upper() and "fallbacks" not in text and usage.input_tokens == 9
