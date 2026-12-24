import os
import threading
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .azure import Azure
from .config import load_check_config, load_config
from .daily import Daily, SingleFlight
from .db import Db
from .sync import SyncResult, run_sync
from .teams import post_message


def log(message: str) -> None:
    print(message, flush=True)


def create_app(sync: Callable[[], SyncResult], daily: Daily) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        stop = threading.Event()

        def loop() -> None:
            while not stop.is_set():
                daily.tick()
                stop.wait(60)
        threading.Thread(target=loop, daemon=True, name="daily-check").start()
        yield
        stop.set()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.post("/sync")
    def sync_now():
        try:
            result = sync()
        except Exception as e:
            log(f"ERROR sync: {e}")
            return JSONResponse({"ok": False, "errors": [str(e)]}, 500)
        return {"ok": result.ok, **asdict(result)}

    @app.post("/check")
    def check(dry_run: bool = False, due_only: bool = False):
        """dry_run returns the messages without posting; due_only runs only if today's check is still due."""
        result = daily.tick() if due_only else daily.run(dry_run=dry_run)
        return JSONResponse(result, 200 if result["ok"] else 500)

    return app


def build() -> FastAPI:
    env, db = os.environ, Db(os.environ)

    def sync() -> SyncResult:
        cfg = load_config(env)  # raises a clear message if AZURE_DEVOPS_* is not set yet
        azure = Azure(cfg.org, cfg.pat, cfg.due_date_field, log=log)
        try:
            return run_sync(azure, db, cfg, log=log)
        finally:
            azure.close()
    shared = SingleFlight(sync)
    return create_app(shared, Daily(sync=shared, db=db, post=post_message, cfg=load_check_config(env), log=log))
