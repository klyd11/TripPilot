"""FastAPI app: page + API. Starting a run returns a run_id at once; the page polls for events."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import approvals, config, tools
from .service import EXAMPLE, Busy, Service

WEB = config.ROOT / "web"
app = FastAPI(title="TripPilot for GITEX")
_svc: Service | None = None


def svc():
    """The deployed TripPilotAgent on AgentCore by default. TRIPPILOT_AGENT=local runs the old in-process
    agent instead (backup only)."""
    global _svc
    if _svc is None:
        import os
        if os.getenv("TRIPPILOT_AGENT", "agentcore").lower() == "local":
            _svc = Service()
        else:
            from .remote import AgentCoreService
            _svc = AgentCoreService()
    return _svc


class Chat(BaseModel):
    message: str
    lang: str = "en"


class Scan(BaseModel):
    image_b64: str = Field(max_length=5_000_000)
    media_type: str = "image/jpeg"
    lang: str = "en"


class Approve(BaseModel):
    pending_id: str | None = None
    lang: str = "en"


class Lang(BaseModel):
    lang: str = "en"


def _guard(fn):
    try:
        return fn()
    except Busy as e:
        raise HTTPException(409, str(e))
    except (ValueError, approvals.ApprovalError, tools.ToolError) as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        if type(e).__name__ == "RemoteError":
            raise HTTPException(400, str(e))
        raise


@app.get("/api/state")
def state():
    return svc().snapshot()


@app.get("/api/example")
def example(lang: str = "en"):
    return {"text": EXAMPLE.get(lang, EXAMPLE["en"])}


@app.post("/api/chat")
def chat(b: Chat):
    return _guard(lambda: svc().chat(b.message, b.lang))


@app.post("/api/scan")
def scan(b: Scan):
    return _guard(lambda: svc().scan(b.image_b64, b.media_type, b.lang))


@app.get("/api/runs/{run_id}")
def run(run_id: str, after: int = 0):
    return svc().run_status(run_id, after)


@app.post("/api/approve")
def approve(b: Approve):
    return _guard(lambda: svc().approve(b.pending_id, b.lang))


@app.post("/api/reject")
def reject(b: Lang):
    return _guard(lambda: svc().reject(b.lang))


@app.post("/api/simulate-cancellation")
def simulate(b: Lang):
    return _guard(lambda: svc().simulate_cancellation(b.lang))


@app.post("/api/reset")
def reset():
    return _guard(lambda: svc().reset())


@app.get("/api/health")
def health():
    return {"ok": True}


app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/{page}")
def page(page: str):
    if page not in ("ar", "signs", "notice", "story"):
        raise HTTPException(404, "Not found")
    return FileResponse(WEB / f"{page}.html")
