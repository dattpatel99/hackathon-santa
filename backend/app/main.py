import asyncio
import json

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from bots import BOTS, resolve
from . import dinners, runner, store
from .agent import run_events
from .settings import settings
from .tools import REGISTRY

app = FastAPI(title="Dinner Elf Backend", version="0.4.0")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
                   allow_methods=["*"], allow_headers=["*"])


class NewMessage(BaseModel):
    content: str


class NewSession(BaseModel):
    bot_id: str


def _state(did: str) -> dict:
    return {**dinners.state(did), "running": runner.is_running(did)}


@app.get("/health")
def health():
    return {"ok": True, "mock_llm": settings.mock_llm, "xai_key_configured": bool(settings.xai_api_key), "model": settings.xai_model}


@app.get("/bots")
def list_bots():
    return [{"id": b.id, "name": b.name, "description": b.description, "model": b.model or settings.xai_model,
             "tools": b.tools, "prompt_source": b.prompt_source} for b in BOTS.values()]


@app.get("/tools")
def list_tools():
    return [{"name": t.name, "description": t.description, "parameters": t.parameters} for t in REGISTRY.values()]


# ======================= dinners (the Sleigh the Menu UI) =======================
@app.post("/dinners", status_code=201)
def create_dinner():
    return _state(dinners.create())


@app.get("/dinners/{did}")
def get_dinner(did: str):
    if not dinners.exists(did):
        raise HTTPException(404, "dinner not found")
    return _state(did)


@app.post("/dinners/{did}/messages", status_code=202)
async def dinner_message(did: str, body: NewMessage, wait: bool = False):
    """Send a chat message to Chef Santa at any time. Returns 202 immediately; watch /events. If the team is mid-run the message is
    queued for the orchestrator (queued=true) and Chef Santa answers right away. ?wait=true blocks until all background work is done (tests)."""
    if not dinners.exists(did):
        raise HTTPException(404, "dinner not found")
    msg = dinners.add_chat(did, "user", "You", body.content)
    res = await runner.submit(did, body.content, wait=wait)
    return {"dinner_id": did, "message": msg, "running": not wait, "queued": res["queued"]}


@app.get("/dinners/{did}/events")
async def dinner_events(did: str, request: Request, after: int | None = None, follow: bool = True):
    """SSE. Default: only NEW events (from now). ?after=<id> resumes (after=0 replays all).
    The Last-Event-ID header (sent by EventSource on auto-reconnect) takes precedence. ?follow=false returns the backlog and closes."""
    if not dinners.exists(did):
        raise HTTPException(404, "dinner not found")
    h = request.headers.get("last-event-id")
    if h and h.isdigit():
        after = int(h)
    elif after is None:
        after = dinners.last_event_id(did)

    async def gen():
        cur, idle = after, 0.0
        yield "retry: 2000\n\n"
        while True:
            evs = dinners.events_after(did, cur)
            for e in evs:
                cur = e["id"]
                yield f"id: {e['id']}\nevent: {e['type']}\ndata: {json.dumps(e['data'])}\n\n"
            if not follow:
                return
            if await request.is_disconnected():
                return
            if evs:
                idle = 0.0
            else:
                await asyncio.sleep(0.1)
                idle += 0.1
                if idle >= 15:
                    idle = 0.0
                    yield ": ping\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ======================= legacy generic bot sessions =======================
@app.post("/sessions", status_code=201)
def create_session(body: NewSession):
    bid = resolve(body.bot_id)
    if not bid:
        raise HTTPException(404, f"unknown bot_id {body.bot_id}")
    return store.create_session(bid)


@app.get("/sessions/{sid}")
def get_session(sid: str):
    s = store.get_session(sid)
    if not s:
        raise HTTPException(404, "session not found")
    return {**s, "messages": store.history(sid)}


@app.post("/sessions/{sid}/messages")
async def post_message(sid: str, body: NewMessage, stream: bool = False):
    s = store.get_session(sid)
    if not s:
        raise HTTPException(404, "session not found")
    items = store.history(sid)
    user = {"role": "user", "content": body.content}
    items.append(user)
    store.add_message(sid, user)

    if stream:
        async def gen():
            async for ev in run_events(s["bot_id"], items, {}):
                if ev["type"] == "item":
                    store.add_message(sid, ev["item"])
                else:
                    yield f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    final, tool_events, err = None, [], None
    async for ev in run_events(s["bot_id"], items, {}):
        if ev["type"] == "item":
            store.add_message(sid, ev["item"])
        elif ev["type"] == "text":
            final = ev["text"]
        elif ev["type"] in ("tool_call", "tool_result"):
            tool_events.append(ev)
        elif ev["type"] == "error":
            err = ev["error"]
    if err:
        raise HTTPException(502, err)
    return {"session_id": sid, "reply": final, "tool_events": tool_events}
