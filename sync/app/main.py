import os
import threading
from collections.abc import Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from .azure import Azure
from .config import load_check_config, load_config, load_watch_config
from .daily import Daily, SingleFlight
from .db import Db
from .posting import Poster
from .store import Store
from .sync import SyncResult, run_sync
from .teams import post_message
from .watcher import Watcher


def log(message: str) -> None:
    print(message, flush=True)


def create_app(sync: Callable[[], SyncResult], daily: Daily, jobs: Sequence[tuple[Callable[[], object], float]] = ()) -> FastAPI:
    """jobs: more functions to repeat in the background, with the seconds between two runs. They must not raise."""
    @asynccontextmanager
    async def lifespan(_: FastAPI):
        stop = threading.Event()

        def loop(tick: Callable[[], object], seconds: float) -> None:
            while not stop.is_set():
                tick()
                stop.wait(seconds)
        for job in [(daily.tick, 60), *jobs]:  # a thread each: a sync takes minutes and must not hold up a PR message
            threading.Thread(target=loop, args=job, daemon=True).start()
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


def _azure(env: Mapping[str, str], pat: str | None = None) -> Azure:
    cfg = load_config(env)
    return Azure(cfg.org, pat or cfg.pat, cfg.due_date_field, log=log)


def build() -> FastAPI:
    env, db = os.environ, Db(os.environ)

    def sync() -> SyncResult:
        cfg = load_config(env)  # raises a clear message if AZURE_DEVOPS_* is not set yet
        azure = _azure(env)
        try:
            return run_sync(azure, db, cfg, log=log)
        finally:
            azure.close()
    shared = SingleFlight(sync)
    watch, store = load_watch_config(env), Store(db)
    jobs = [(Watcher(azure=lambda: _azure(env), store=store, sync=shared, post=post_message, cfg=lambda: load_config(env), watch=watch, log=log).tick, 5)]
    if watch.ai_post:
        jobs.append((Poster(azure=lambda: _azure(env, watch.write_pat), store=store, log=log).tick, 15))
    return create_app(shared, Daily(sync=shared, db=db, post=post_message, cfg=load_check_config(env), log=log), jobs)
