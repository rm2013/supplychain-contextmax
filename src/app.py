from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from src.routes import feedback, investigations, jobs
from src.savant_runner import _load_env_file

_load_env_file()

ROOT_DIR = Path(__file__).resolve().parent.parent
TEMPLATES_DIR = ROOT_DIR / "templates"
STATIC_DIR = ROOT_DIR / "static"

app = FastAPI(
    title="SubQ Savant Operations Co-Pilot & HITL Console",
    description="Detached Single-Pass Contextmax Job -> Bounded LangGraph Verification -> Conditional HITL.",
    version="2.0.0",
)

app.include_router(jobs.router)
app.include_router(investigations.router)
app.include_router(feedback.router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def get_console_ui():
    index_path = TEMPLATES_DIR / "index.html"
    if not index_path.exists():
        return HTMLResponse(content="<h1>Console template not found</h1>", status_code=500)
    return HTMLResponse(content=index_path.read_text(encoding="utf-8"))
