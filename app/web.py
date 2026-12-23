"""Local web entry point; analysis workers are independent of HTTP serving."""

from dataclasses import asdict
from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.environment import run_diagnostics
from app.glossary_routes import router as glossary_router
from app.web_media import router as media_router
from app.web_jobs import router as jobs_router
from app.access import authorize, router as session_router

@asynccontextmanager
async def lifespan(application: FastAPI):
    from app.worker_lifecycle import managed_worker

    if os.environ.get("STUDIO_EXTERNAL_WORKER") == "1":
        yield
    else:
        with managed_worker():
            yield


app = FastAPI(title="AI Game Highlight Studio", lifespan=lifespan)
app.include_router(session_router)
app.include_router(glossary_router)
app.include_router(media_router, dependencies=[Depends(authorize)])
app.include_router(jobs_router, dependencies=[Depends(authorize)])
app.mount("/assets", StaticFiles(directory=Path(__file__).with_name("web_assets")), name="assets")


@app.get("/api/diagnostics", dependencies=[Depends(authorize)])
def diagnostics() -> dict:
    # A sync route runs the blocking executable checks outside the event loop.
    checks = run_diagnostics()
    return {"healthy": all(check.available for check in checks),
            "checks": [asdict(check) for check in checks]}


@app.get("/", response_class=HTMLResponse)
def home() -> str:
    return Path(__file__).with_name("web_assets").joinpath("studio.html").read_text(encoding="utf-8")


def launch() -> None:
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)


if __name__ == "__main__":
    launch()
