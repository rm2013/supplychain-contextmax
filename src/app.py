from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from src.env_loader import load_env_file
from src.routes import actions, feedback, investigations, jobs, system
from src.storage import reconcile_interrupted_jobs

logger = logging.getLogger("supplychain.api")

load_env_file()

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = ROOT_DIR / "templates"
STATIC_DIR = ROOT_DIR / "static"

@asynccontextmanager
async def lifespan(_: FastAPI):
    # Background jobs live in-process; anything still "running" was interrupted by a restart.
    reconcile_interrupted_jobs()
    yield


app = FastAPI(
    title="SubQ Savant Operations Co-Pilot & HITL Console",
    description="Detached Single-Pass Contextmax Job -> Bounded LangGraph Verification -> Conditional HITL.",
    version="2.0.0",
    lifespan=lifespan,
)

app.include_router(jobs.router)
app.include_router(investigations.router)
app.include_router(actions.router)
app.include_router(system.router)
app.include_router(feedback.router)


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Attach a request ID to every response and log latency for observability."""
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    started = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "%s %s -> %s (%.2fms) [%s]",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
        request_id,
    )
    return response

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def get_console_ui():
    index_path = TEMPLATES_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse(content="<h1>Console template not found</h1>", status_code=500)
    return HTMLResponse(content=index_path.read_text(encoding="utf-8"))
