"""Tool registry. Each tool = Python function + JSON schema. Add a tool with @tool(...)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from bots import BOTS, resolve
from . import dinners
from .settings import settings


class ToolNotConfigured(Exception):
    pass


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    fn: Callable[..., Any]

    def spec(self) -> dict:  # Responses API function-tool shape
        return {"type": "function", "name": self.name, "description": self.description, "parameters": self.parameters}


REGISTRY: dict[str, Tool] = {}
SERVER_TOOLS = {"web_search": {"type": "web_search"}}  # xAI server-side tools


def tool(name: str, description: str, parameters: dict):
    def deco(fn):
        REGISTRY[name] = Tool(name, description, parameters, fn)
        return fn
    return deco


def _require(value: str | None, env: str):
    if not value:
        raise ToolNotConfigured(f"not configured: set {env} in the 1Password Environment x4hvze4kflto5e535y6q5wg7uu")
    if value.strip().lower().startswith("mock-"):
        raise ToolNotConfigured(f"placeholder key: {env} still holds a mock value; fill in the real key in the 1Password Environment x4hvze4kflto5e535y6q5wg7uu")
    return value


def _did(ctx: dict) -> str:
    if not ctx.get("dinner_id"):
        raise ValueError("no dinner context: this tool only works inside /dinners")
    return ctx["dinner_id"]


def tool_specs(names: list[str]) -> list[dict]:
    return [SERVER_TOOLS[n] if n in SERVER_TOOLS else REGISTRY[n].spec() for n in names if n in SERVER_TOOLS or n in REGISTRY]


async def run_tool(name: str, args: dict, ctx: dict) -> str:
    """Execute a tool; always returns a string (errors go back to the model, not raised)."""
    t = REGISTRY.get(name)
    if not t:
        return json.dumps({"error": f"unknown tool {name}"})
    try:
        out = t.fn(ctx=ctx, **args)
        if hasattr(out, "__await__"):
            out = await out
        return out if isinstance(out, str) else json.dumps(out)
    except ToolNotConfigured as e:
        return json.dumps({"error": str(e)})
    except Exception as e:  # noqa: BLE001
        return json.dumps({"error": f"{type(e).__name__}: {e}"})


# ---- dinner-driving tools -------------------------------------------------------
@tool("post_to_hq", "Post a short (1-2 sentence) update to the Dinner Elf HQ feed. Your bot name is added automatically.",
      {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
def post_to_hq(ctx: dict, text: str):
    dinners.post_hq(_did(ctx), ctx["bot_id"], text)
    ctx["hq_posted"] = True
    return {"ok": True}


@tool("set_course", "Set or update one course on the menu card. Only pass fields you know; others are kept. cost = USD for the whole table.",
      {"type": "object", "properties": {"course": {"type": "string", "enum": dinners.COURSES}, "dish": {"type": "string"},
                                        "minutes": {"type": "integer"}, "cost": {"type": "number"}}, "required": ["course"]})
def set_course(ctx: dict, course: str, dish: str | None = None, minutes: int | None = None, cost: float | None = None):
    m = dinners.set_course(_did(ctx), course, dish, minutes, cost)
    return {"ok": True, "total": m["total"], "remaining": m["remaining"]}


@tool("set_menu_meta", "Set menu title, serve time (e.g. '6:30 PM'), guest first names, and total budget in USD. Pass only what you know.",
      {"type": "object", "properties": {"title": {"type": "string"}, "serve_time": {"type": "string"},
                                        "guests": {"type": "array", "items": {"type": "string"}}, "budget": {"type": "number"}}})
def set_menu_meta(ctx: dict, title: str | None = None, serve_time: str | None = None, guests: list[str] | None = None, budget: float | None = None):
    m = dinners.set_meta(_did(ctx), title, serve_time, guests, budget)
    return {"ok": True, "total": m["total"], "remaining": m["remaining"]}


@tool("set_status", "Set the short status pill text, e.g. 'Waiting on the wish list' or 'Emailing Maya, Theo'.",
      {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
def set_status(ctx: dict, text: str):
    dinners.set_status(_did(ctx), text)
    return {"ok": True}


# ---- inter-bot ----------------------------------------------------------------
@tool("ask_bot", "Ask another Dinner Elf bot to do something or answer a question. bot ids: communicator, chef, shopper.",
      {"type": "object", "properties": {"bot_id": {"type": "string"}, "question": {"type": "string"}}, "required": ["bot_id", "question"]})
async def ask_bot(ctx: dict, bot_id: str, question: str):
    from .agent import run_bot_once  # lazy: avoid import cycle
    target = resolve(bot_id)
    if not target:
        return {"error": f"unknown bot {bot_id}"}
    if ctx.get("depth", 0) >= 2:
        return {"error": "max ask_bot depth reached"}
    if target == ctx.get("bot_id"):
        return {"error": "a bot cannot ask itself"}
    did = ctx.get("dinner_id")
    if did and ctx.get("bot_id") != "chef_santa":  # Chef Santa's handoffs show in chat; bot-to-bot ones go to HQ
        dinners.post_hq(did, ctx["bot_id"], f"Asking {BOTS[target].name}: {question[:200]}")
    res = await run_bot_once(target, question, ctx)
    if did and not res.get("error") and not res.get("posted_to_hq") and res.get("answer"):
        dinners.post_hq(did, target, res["answer"][:400])
    return res


# ---- connector tools --------------------------------------------------------------
@tool("send_email", "Send an email to a guest (SendGrid).",
      {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}}, "required": ["to", "subject", "body"]})
async def send_email(ctx: dict, to: str, subject: str, body: str):
    key = _require(settings.sendgrid_api_key, "SENDGRID_API_KEY")
    async with httpx.AsyncClient(timeout=20) as c:  # TODO: verified sender address
        r = await c.post("https://api.sendgrid.com/v3/mail/send", headers={"Authorization": f"Bearer {key}"},
                         json={"personalizations": [{"to": [{"email": to}]}], "from": {"email": "elf@example.com"},
                               "subject": subject, "content": [{"type": "text/plain", "value": body}]})
        return {"status": r.status_code}


@tool("search_products", "Search grocery products for an ingredient.",
      {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
def search_products(ctx: dict, query: str):
    _require(settings.search_products_api_key, "SEARCH_PRODUCTS_API_KEY")
    raise NotImplementedError("STUB: wire to a real product search API (Instacart Developer Platform suggested)")


@tool("add_to_cart", "Add an item to the shopping cart (never checks out).",
      {"type": "object", "properties": {"item": {"type": "string"}, "quantity": {"type": "number"}}, "required": ["item"]})
def add_to_cart(ctx: dict, item: str, quantity: float = 1):
    _require(settings.instacart_api_key, "INSTACART_API_KEY")
    raise NotImplementedError("STUB: wire to Instacart products_link in app/tools.py")
