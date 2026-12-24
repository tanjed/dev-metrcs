"""The only part that faces the internet: takes Azure DevOps service hooks and stores which PR or ticket changed.

It keeps ids only. The worker reads the PR or ticket from Azure itself, so a forged or odd payload cannot put text in a message.
"""
import base64
import binascii
import json
import os
import secrets
from collections.abc import Callable
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .db import Db
from .store import Store

MAX_BODY = 3 * 1024 * 1024  # Azure sends at most 2 MB
KINDS = {"git.pullrequest.created": ("pr", "pullRequestId"), "git.pullrequest.updated": ("pr", "pullRequestId"), "workitem.commented": ("comment", "id")}


def parse_event(body: object) -> dict | None:
    if not isinstance(body, dict) or not isinstance(body.get("resource"), dict) or body.get("eventType") not in KINDS:
        return None
    kind, key = KINDS[body["eventType"]]
    event_id, ref = body.get("id"), body["resource"].get(key)
    if not isinstance(event_id, str) or not 0 < len(event_id) <= 100 or type(ref) is not int or not 0 < ref < 2**63:
        return None
    return {"event_id": event_id, "kind": kind, "ref_id": ref}


def _password(header: str | None) -> bytes:
    scheme, _, value = (header or "").partition(" ")
    try:
        return base64.b64decode(value, validate=True).partition(b":")[2] if scheme.lower() == "basic" else b""
    except (binascii.Error, ValueError):
        return b""


async def _read(request: Request) -> bytes | None:
    """The body, or None if it is too large; never holds more than the limit in memory."""
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY:
            return None
    return bytes(body)


def create_hooks(secret: str, store: Callable[[dict], None]) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/hooks/azure")
    async def azure(request: Request):
        # Azure stops a subscription after answers like 404 or 500, and retries after 503.
        if not secret:
            return JSONResponse({"ok": False, "error": "HOOK_SECRET is not set"}, 503)
        if not secrets.compare_digest(_password(request.headers.get("authorization")), secret.encode()):
            return JSONResponse({"ok": False}, 401)
        body = await _read(request)
        if body is None:
            return JSONResponse({"ok": False}, 413)
        try:
            event = parse_event(json.loads(body))
        except (ValueError, RecursionError):
            event = None
        if event is None:
            print("ignored a request that is not a known event", flush=True)
            return {"ok": True, "ignored": True}
        try:
            await run_in_threadpool(store, event)
        except Exception as e:
            print(f"ERROR storing {event['kind']} event: {type(e).__name__}", flush=True)
            return JSONResponse({"ok": False}, 503)
        return {"ok": True}

    return app


def build() -> FastAPI:
    store = Store(Db(os.environ))
    ready = False

    def save(event: dict) -> None:
        nonlocal ready
        if not ready:
            store.init()
            ready = True
        store.add_events([event], datetime.now(UTC))
    return create_hooks((os.environ.get("HOOK_SECRET") or "").strip(), save)
