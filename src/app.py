from __future__ import annotations

import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from src.env_loader import load_env_file
from src.job_manager import shutdown_jobs
from src.logging_config import configure_logging
from src.metrics import METRICS
from src.routes import actions, feedback, investigations, jobs, system
from src.security import check_auth, check_body_size, check_rate_limit
from src.storage import reconcile_interrupted_jobs

load_env_file()
configure_logging()

logger = logging.getLogger("supplychain.api")

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = ROOT_DIR / "templates"
STATIC_DIR = ROOT_DIR / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Background jobs live in-process; reconcile only leases that actually expired.
    reconcile_interrupted_jobs()
    try:
        yield
    finally:
        shutdown_jobs()


app = FastAPI(
    title="SubQ Savant Operations Co-Pilot & HITL Console",
    description="Detached Single-Pass Contextmax Job -> Bounded LangGraph Verification -> Conditional HITL.",
    version="2.1.0",
    lifespan=lifespan,
)

app.include_router(jobs.router)
app.include_router(investigations.router)
app.include_router(actions.router)
app.include_router(system.router)
app.include_router(feedback.router)


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    """Return a JSON 500 that still carries the request ID for log correlation."""
    request_id = getattr(request.state, "request_id", None) or uuid.uuid4().hex[:12]
    logger.exception("Unhandled error [%s]", request_id, exc_info=exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error.", "request_id": request_id},
        headers={"X-Request-ID": request_id},
    )


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Enforce auth/limits, attach a request ID, and record latency + metrics."""
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    started = time.perf_counter()

    try:
        blocked = check_auth(request) or check_body_size(request) or check_rate_limit(request)
        response = blocked if blocked is not None else await call_next(request)
    except Exception:
        logger.exception(
            "Unhandled error while serving %s %s [%s]",
            request.method,
            request.url.path,
            request_id,
        )
        raise

    duration_ms = round((time.perf_counter() - started) * 1000, 2)
    response.headers["X-Request-ID"] = request_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("X-Frame-Options", "DENY")

    route = request.scope.get("route")
    route_path = getattr(route, "path", None) or "unmatched"
    METRICS.record(request.method, route_path, response.status_code, duration_ms)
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
