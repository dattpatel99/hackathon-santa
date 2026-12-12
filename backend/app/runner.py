"""Per-dinner background runs.

A dinner has at most one *orchestration* running (Chef Santa + the bots it calls). The user can still message at any
time: a message that arrives mid-run
  1. gets a quick Chef Santa reply right away (a short model call with the current dinner state as context), and
  2. is put in the dinner's inbox, which the orchestrator drains between tool rounds (agent.run_events calls ctx["drain"])
     and again when it thinks it is finished, so a message is never dropped. Whatever is still in the inbox when a run ends
     starts a follow-up turn.
SQLite writes are serialized by a threading lock in store.py (and every write is one short synchronous call on the event
loop); the per-dinner asyncio.Lock here guards the running flag / inbox hand-off.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

from bots import BOTS
from . import dinners, mock
from .agent import client, run_events
from .settings import settings

MID_RUN_PREFIX = "[The host wrote this while you were working]"
FALLBACK_REPLY = "Got it. I've passed that to the team and they'll work it in as soon as the current step finishes."
QUICK_INSTRUCTIONS = (
    "You are Chef Santa, the host's warm, brief assistant for a holiday dinner. Your team (Communicator, Chef, Shopper) is working in the "
    "background right now. Reply to the host's latest message in 1-2 short sentences. Answer status questions from the dinner state below. "
    "If the host asks for a change (for example 'make it vegetarian'), acknowledge it and say you've passed it to the team; never say it "
    "is already done. No lists, no markdown."
)


@dataclass
class Pending:
    text: str
    mid_run: bool = False
    reply: str | None = None
    ready: asyncio.Event = field(default_factory=asyncio.Event)

    def as_text(self) -> str:
        if not self.mid_run:
            return self.text
        out = f"{MID_RUN_PREFIX} {self.text}"
        if self.reply:
            out += f"\n[You already answered them in chat with: {self.reply}] Don't repeat that; act on the request."
        return out


@dataclass
class DinnerRun:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    inbox: list[Pending] = field(default_factory=list)
    running: bool = False
    tasks: set = field(default_factory=set)  # strong refs: worker + quick-reply tasks


_runs: dict[str, DinnerRun] = {}


def _run(did: str) -> DinnerRun:
    return _runs.setdefault(did, DinnerRun())


def is_running(did: str) -> bool:
    st = _runs.get(did)
    return bool(st and st.running)


def _spawn(st: DinnerRun, coro) -> asyncio.Task:
    t = asyncio.create_task(coro)
    st.tasks.add(t)
    t.add_done_callback(st.tasks.discard)
    return t


async def submit(did: str, text: str, wait: bool = False) -> dict:
    """Record nothing itself (the caller echoes the user message); starts a run, or queues the text into the running one.
    Returns {"queued": bool}. wait=True blocks until all background work for this dinner is finished (tests)."""
    st = _run(did)
    async with st.lock:
        if st.running:
            p = Pending(text, mid_run=True)
            st.inbox.append(p)
            _spawn(st, _quick_reply(did, p))
            queued = True
        else:
            st.running = True
            _spawn(st, _worker(did, st, text))
            queued = False
    if wait:
        while st.tasks:
            await asyncio.gather(*list(st.tasks), return_exceptions=True)
    return {"queued": queued}


async def _take(st: DinnerRun) -> list[Pending]:
    async with st.lock:
        taken, st.inbox[:] = list(st.inbox), []
    for p in taken:  # wait (briefly) for the quick reply so the orchestrator knows what was already said
        try:
            await asyncio.wait_for(p.ready.wait(), 20)
        except asyncio.TimeoutError:
            pass
    return taken


async def _worker(did: str, st: DinnerRun, first: str):
    dinners.emit(did, "run.state", {"running": True})
    batch = [Pending(first)]
    try:
        while batch:
            try:
                await _turn(did, st, batch)
            except Exception as e:  # noqa: BLE001
                dinners.emit(did, "error", {"error": f"{type(e).__name__}: {e}"})
            async with st.lock:
                left, st.inbox[:] = list(st.inbox), []
                if not left:  # atomic with respect to submit(): a later message starts a fresh worker
                    st.running = False
                    dinners.prune_tokens(did)
                    dinners.emit(did, "run.state", {"running": False})
                    dinners.emit(did, "done", {})
            for p in left:
                await p.ready.wait()
            batch = left
    finally:
        if st.running:  # only reachable on cancellation
            st.running = False
            dinners.emit(did, "done", {})


async def _turn(did: str, st: DinnerRun, batch: list[Pending]):
    if settings.mock_llm:
        if batch[0].mid_run:  # leftovers from a finished run: acknowledge them in HQ
            await mock.handle_notes(did, batch)
        else:
            await mock.run(did, batch[0].text, drain=lambda: _take(st))
            await mock.handle_notes(did, await _take(st))  # anything that arrived during the last step
        return
    items = dinners.load_items(did)
    for p in batch:
        user = {"role": "user", "content": p.as_text()}
        items.append(user)
        dinners.add_item(did, user)

    async def drain() -> list[dict]:
        return [{"role": "user", "content": p.as_text()} for p in await _take(st)]

    ctx = {"dinner_id": did, "depth": 0, "drain": drain}
    async for ev in run_events("chef_santa", items, ctx):
        if ev["type"] == "token":
            dinners.emit(did, "chat.token", {"text": ev["text"]})
        elif ev["type"] == "text":
            dinners.add_chat(did, "assistant", "Chef Santa", ev["text"])
        elif ev["type"] == "item":
            dinners.add_item(did, ev["item"])
        elif ev["type"] == "error":
            dinners.emit(did, "error", {"error": ev["error"]})


# ---- quick reply while the team is busy ---------------------------------------------
async def _quick_reply(did: str, p: Pending):
    try:
        try:
            reply = mock.quick_reply(did, p.text) if settings.mock_llm else await _model_quick_reply(did, p.text)
        except Exception as e:  # noqa: BLE001
            dinners.emit(did, "error", {"error": f"Quick reply failed ({type(e).__name__}: {e}); sent a holding reply instead."})
            reply = FALLBACK_REPLY
        p.reply = reply
        dinners.add_chat(did, "assistant", "Chef Santa", reply, quick=True)
    finally:
        p.ready.set()  # never leave the orchestrator waiting


async def _model_quick_reply(did: str, text: str) -> str:
    bot = BOTS["chef_santa"]
    resp = await client().responses.create(
        model=bot.model or settings.xai_model, instructions=QUICK_INSTRUCTIONS + "\n\n" + dinners.summary(did),
        input=[{"role": "user", "content": text}], store=False, max_output_tokens=300)
    out = (getattr(resp, "output_text", None) or "").strip()
    if not out:
        raise RuntimeError("empty reply from the model")
    return out
