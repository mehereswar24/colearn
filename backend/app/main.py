"""CoLearn API entrypoint. Run: uvicorn app.main:app --port 8020 --reload
(port 8020: 8000 and 8010 are taken by other local projects)."""
import asyncio
import json
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import admin, artifacts, auth, forums, matches, rooms, sessions
from app.core.config import get_settings
from app.core.db import create_all, get_engine, get_sessionmaker
from app.core.ws import hub

FACILITATOR_TICK_SECS = 30
LIVE_MATCH_TICK_SECS = 60
HOURLY_SECS = 3600
DAILY_SECS = 86400
WEEKLY_SECS = 7 * 86400


async def _notify_live_matches(events) -> None:
    for ev in events:
        for uid in json.loads(ev.user_ids):
            await hub.send_to_user(uid, {
                "t": "match", "kind": "live", "match_id": ev.id,
                "topics": json.loads(ev.topic_overlap)})


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_all()
    # First interval elapses before each job's first run (no burst at startup;
    # dev uses the manual scripts/run_*.py equivalents).
    start = time.monotonic()
    last_run = {"hourly": start, "daily": start, "weekly": start, "live": start}

    async def scheduler() -> None:
        while True:
            await asyncio.sleep(FACILITATOR_TICK_SECS)
            now = time.monotonic()
            try:
                await rooms.facilitator_tick()
            except Exception:
                pass
            if now - last_run["live"] >= LIVE_MATCH_TICK_SECS:
                last_run["live"] = now
                await _run_db_job("live")
            if now - last_run["hourly"] >= HOURLY_SECS:
                last_run["hourly"] = now
                await _run_db_job("hourly")
            if now - last_run["daily"] >= DAILY_SECS:
                last_run["daily"] = now
                await _run_db_job("daily")
            if now - last_run["weekly"] >= WEEKLY_SECS:
                last_run["weekly"] = now
                await _run_db_job("weekly")

    async def _run_db_job(kind: str) -> None:
        from app.workers.cluster_worker import run_clustering
        from app.workers.housekeeping import (archive_stale_rooms,
                                              purge_deleted_users, send_digests)
        from app.workers.live_matcher import run_live_matcher
        from app.workers.matcher import expire_matches, run_matcher
        db = get_sessionmaker()()
        try:
            if kind == "live":
                events = await asyncio.to_thread(run_live_matcher, db)
                if events:
                    await _notify_live_matches(events)
            elif kind == "hourly":
                from app.workers.snapshot import sweep_pending
                await asyncio.to_thread(sweep_pending, db)
                await asyncio.to_thread(expire_matches, db)
                await asyncio.to_thread(run_matcher, db)
                await asyncio.to_thread(archive_stale_rooms, db)
            elif kind == "daily":
                await asyncio.to_thread(purge_deleted_users, db)
                await asyncio.to_thread(send_digests, db, "daily")
            elif kind == "weekly":
                await asyncio.to_thread(run_clustering, db)
                await asyncio.to_thread(send_digests, db, "weekly")
        except Exception:
            pass  # a failed job run must never kill the scheduler
        finally:
            db.close()

    task = asyncio.create_task(scheduler())
    yield
    task.cancel()


app = FastAPI(title="CoLearn API", version="0.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3100"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

API = "/api/v1"
app.include_router(auth.router, prefix=API)
app.include_router(auth.me_router, prefix=API)
app.include_router(sessions.router, prefix=API)
app.include_router(matches.router, prefix=API)
app.include_router(rooms.router, prefix=API)
app.include_router(artifacts.router, prefix=API)
app.include_router(forums.router, prefix=API)
app.include_router(admin.router, prefix=API)


@app.get("/healthz")
async def healthz() -> dict:
    s = get_settings()
    checks = {"db": False, "ollama": False}
    try:
        with get_engine().connect() as conn:
            conn.exec_driver_sql("SELECT 1")
        checks["db"] = True
    except Exception:
        pass
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            r = await client.get(f"{s.ollama_url}/api/version")
            checks["ollama"] = r.status_code == 200
    except Exception:
        pass
    return {"ok": all(checks.values()), "checks": checks,
            "llm_provider": s.llm_provider}
