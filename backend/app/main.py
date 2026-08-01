"""CoLearn API entrypoint. Run: uvicorn app.main:app --port 8020 --reload
(port 8020: 8000 and 8010 are taken by other local projects)."""
import asyncio
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, matches, rooms, sessions
from app.core.config import get_settings
from app.core.db import create_all, get_engine

FACILITATOR_TICK_SECS = 30


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_all()

    async def tick_loop() -> None:
        while True:
            await asyncio.sleep(FACILITATOR_TICK_SECS)
            try:
                await rooms.facilitator_tick()
            except Exception:
                pass  # facilitator hiccups must never kill the loop

    task = asyncio.create_task(tick_loop())
    yield
    task.cancel()


app = FastAPI(title="CoLearn API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3100"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

API = "/api/v1"
app.include_router(auth.router, prefix=API)
app.include_router(sessions.router, prefix=API)
app.include_router(matches.router, prefix=API)
app.include_router(rooms.router, prefix=API)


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
