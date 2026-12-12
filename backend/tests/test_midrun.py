"""Bug 1: the user can keep chatting while the team works (no 409; quick Chef Santa reply; message reaches the orchestrator)."""
import asyncio
import json
import threading
import time
from types import SimpleNamespace as NS

from fastapi.testclient import TestClient

import app.agent as agent
from app import dinners
from app.main import app
from app.runner import MID_RUN_PREFIX
from app.settings import settings


def wait_until(fn, secs=10):
    end = time.time() + secs
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError("timed out")


def test_mock_mid_run_message_gets_reply_and_is_not_dropped(monkeypatch):
    monkeypatch.setattr(settings, "mock_llm", True)
    monkeypatch.setattr(settings, "mock_delay", 0.05)
    with TestClient(app) as c:  # one event loop for the whole test so background tasks survive between requests
        did = c.post("/dinners").json()["id"]
        r1 = c.post(f"/dinners/{did}/messages", json={"content": "akshaj@example.com, datt@example.com. 6:30 PM"})
        assert r1.status_code == 202 and r1.json()["queued"] is False
        wait_until(lambda: c.get(f"/dinners/{did}").json()["running"])
        r2 = c.post(f"/dinners/{did}/messages", json={"content": "How is it going?"})
        assert r2.status_code == 202 and r2.json()["queued"] is True  # not 409
        r3 = c.post(f"/dinners/{did}/messages", json={"content": "make it vegetarian please"})
        assert r3.status_code == 202 and r3.json()["queued"] is True
        s = wait_until(lambda: (lambda s: s if sum(1 for m in s["chat"] if m["role"] == "assistant") >= 2 and s["running"] else None)(c.get(f"/dinners/{did}").json()))
        # replies arrived while the run was still going
        texts = [m["text"] for m in s["chat"]]
        assert any(t.startswith("Still cooking") for t in texts) and any("passed that to the team" in t for t in texts)
        assert s["status"] != "Menu set for 2 guests"
        final = wait_until(lambda: (lambda s: s if not s["running"] else None)(c.get(f"/dinners/{did}").json()))
        assert final["status"] == "Menu set for 2 guests"
        hq = " ".join(h["text"] for h in final["hq"])
        assert "make it vegetarian please" in hq  # reached the team, not dropped
        evs = c.get(f"/dinners/{did}/events?after=0&follow=false").text
        assert '"quick": true' in evs and "event: run.state" in evs and evs.rstrip().endswith("data: {}")


class FakeStream:
    def __init__(self, events):
        self.events = events

    def __aiter__(self):
        async def g():
            for e in self.events:
                yield e
        return g()


def fcall(name, args, cid):
    return NS(type="response.output_item.done", item=NS(type="function_call", name=name, arguments=json.dumps(args), call_id=cid))


def test_real_mode_mid_run_message_is_injected_between_tool_rounds(monkeypatch):
    gate = threading.Event()
    inputs = []

    class Fake:
        def __init__(self):
            self.responses = self

        async def create(self, **kw):
            if "warm, brief assistant" in kw["instructions"]:  # quick reply: non-streaming, no tools
                assert not kw.get("stream") and "Dinner state" in kw["instructions"]
                return NS(output_text="Still working on it. I'll add the vegetarian request.")
            inputs.append([dict(i) for i in kw["input"]])
            if len(inputs) == 1:
                while not gate.is_set():
                    await asyncio.sleep(0.01)
                return FakeStream([fcall("set_status", {"text": "Cooking"}, "c1")])
            return FakeStream([NS(type="response.output_text.delta", delta="Updated for vegetarians.")])

    monkeypatch.setattr(agent, "client", lambda: Fake())
    monkeypatch.setattr(settings, "mock_llm", False)
    import app.runner as runner
    monkeypatch.setattr(runner, "client", lambda: Fake())
    with TestClient(app) as c:
        did = c.post("/dinners").json()["id"]
        assert c.post(f"/dinners/{did}/messages", json={"content": "Ann, Bo"}).status_code == 202
        wait_until(lambda: c.get(f"/dinners/{did}").json()["running"])
        r = c.post(f"/dinners/{did}/messages", json={"content": "make it vegetarian"})
        assert r.status_code == 202 and r.json()["queued"] is True
        wait_until(lambda: any("vegetarian request" in m["text"] for m in c.get(f"/dinners/{did}").json()["chat"]))  # quick reply while blocked
        assert c.get(f"/dinners/{did}").json()["running"] is True
        gate.set()
        wait_until(lambda: not c.get(f"/dinners/{did}").json()["running"])
        s = c.get(f"/dinners/{did}").json()
    assert s["status"] == "Cooking" and s["chat"][-1]["text"] == "Updated for vegetarians."
    last = inputs[1][-1]  # the second orchestrator round saw the mid-run message plus what Chef Santa already said
    assert last["role"] == "user" and last["content"].startswith(MID_RUN_PREFIX) and "make it vegetarian" in last["content"]
    assert "Still working on it" in last["content"]
    assert any(i.get("content", "").startswith(MID_RUN_PREFIX) for i in dinners.load_items(did) if isinstance(i.get("content"), str))


def test_message_arriving_during_the_final_round_is_not_dropped(monkeypatch):
    rounds = []

    class Fake:
        def __init__(self):
            self.responses = self

        async def create(self, **kw):
            rounds.append(len(kw["input"]))
            return FakeStream([NS(type="response.output_text.delta", delta="ok" if len(rounds) == 1 else "handled the late message")])

    monkeypatch.setattr(agent, "client", lambda: Fake())
    late = [[{"role": "user", "content": MID_RUN_PREFIX + " one more thing"}], []]  # drained when round 1 ends with no tool calls

    async def drain():
        return late.pop(0) if late else []

    async def go():
        evs = [e async for e in agent.run_events("chef_santa", [{"role": "user", "content": "hi"}], {"drain": drain})]
        return [e["text"] for e in evs if e["type"] == "text"]

    assert asyncio.run(go()) == ["ok", "handled the late message"]
    assert rounds == [1, 3]  # round 2 saw: user, assistant "ok", and the late message


def test_sub_bots_do_not_drain_the_host_inbox(monkeypatch):
    seen = {}

    async def fake_run_events(bot_id, items, ctx):
        seen.update(ctx)
        yield {"type": "text", "text": "hi"}

    monkeypatch.setattr(agent, "run_events", fake_run_events)
    asyncio.run(agent.run_bot_once("chef", "q", {"dinner_id": "x", "drain": lambda: None}))
    assert seen["drain"] is None
