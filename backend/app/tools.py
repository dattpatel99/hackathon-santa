"""Tool registry. Each tool = Python function + JSON schema. Add a tool with @tool(...)."""
from __future__ import annotations

import base64
import json
import re
import time
from dataclasses import dataclass
from html import unescape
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


@tool("set_cart_item", "Add or update one grocery line in the shared cart (matched by course + item name). price = estimated USD for this whole line (quantity included). url must be the exact product page URL found by web search; never invent URLs. Never checks out.",
      {"type": "object", "properties": {"course": {"type": "string", "enum": dinners.CART_COURSES, "description": "which dish the ingredient is for, or other"},
                                        "item": {"type": "string"}, "quantity": {"type": "string", "description": "e.g. '2 cans (15 oz)'"},
                                        "price": {"type": "number"}, "store": {"type": "string", "description": "retailer, e.g. Target"},
                                        "url": {"type": "string"}, "note": {"type": "string"}},
       "required": ["course", "item", "quantity", "price", "url"]})
def set_cart_item(ctx: dict, course: str, item: str, quantity, price: float, store: str | None = None, url: str | None = None, note: str | None = None):
    c = dinners.set_cart_item(_did(ctx), course, item, quantity, price, store, url, note)
    m = dinners.menu(ctx["dinner_id"])
    return {"ok": True, "cart_total": c["total"], "remaining": m["remaining"]}


@tool("clear_cart", "Remove all cart lines (or only the lines for one course).",
      {"type": "object", "properties": {"course": {"type": "string"}}})
def clear_cart(ctx: dict, course: str | None = None):
    c = dinners.clear_cart(_did(ctx), course)
    return {"ok": True, "cart_total": c["total"]}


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
def _client() -> httpx.AsyncClient:  # one place to patch in tests
    return httpx.AsyncClient(timeout=20)


def _real(value: str | None) -> bool:
    return bool(value) and not value.strip().lower().startswith("mock-")


_gmail_cache: dict = {"token": None, "exp": 0.0}
GMAIL_BASE = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
ENV_NAME = "the 1Password Environment x4hvze4kflto5e535y6q5wg7uu"


class GmailError(Exception):
    """A Gmail/Google failure with everything the bot (and the HQ feed) needs to understand it."""

    def __init__(self, hq: str, status: int | None = None, google_message: str | None = None, google_status: str | None = None):
        super().__init__(hq)
        self.hq, self.status, self.google_message, self.google_status = hq, status, google_message, google_status

    def as_result(self) -> dict:
        out = {"error": self.hq}
        if self.status is not None:
            out["http_status"] = self.status
        if self.google_message:
            out["google_message"] = self.google_message
        if self.google_status:
            out["google_status"] = self.google_status
        return out


def _google_error(r: httpx.Response) -> tuple[str | None, str | None]:
    """(message, status) from Google's {"error": {"code", "message", "status"}} or OAuth's {"error", "error_description"} body."""
    try:
        e = r.json().get("error")
    except Exception:  # noqa: BLE001
        return (r.text[:300] or None), None
    if isinstance(e, dict):
        return e.get("message"), e.get("status")
    if isinstance(e, str):
        return (r.json().get("error_description") or e), e
    return (r.text[:300] or None), None


def _has_refresh_setup() -> bool:
    s = settings
    return _real(s.gmail_refresh_token) and _real(s.google_client_id) and _real(s.google_client_secret)


async def _gmail_token(force_refresh: bool = False) -> str:
    """Access token: refresh-token flow if GMAIL_REFRESH_TOKEN + GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET are all real,
    else GMAIL_ACCESS_TOKEN. Placeholder (mock-...) values count as not configured."""
    s = settings
    if _has_refresh_setup():
        if not force_refresh and _gmail_cache["token"] and _gmail_cache["exp"] > time.time() + 60:
            return _gmail_cache["token"]
        async with _client() as c:
            r = await c.post("https://oauth2.googleapis.com/token", data={
                "grant_type": "refresh_token", "refresh_token": s.gmail_refresh_token,
                "client_id": s.google_client_id, "client_secret": s.google_client_secret})
        if r.status_code != 200:
            msg, gstatus = _google_error(r)
            raise GmailError(f"Gmail refresh token rejected (HTTP {r.status_code}{', ' + gstatus if gstatus else ''}): re-run scripts/get_gmail_refresh_token.py and update GMAIL_REFRESH_TOKEN",
                             r.status_code, msg, gstatus)
        d = r.json()
        _gmail_cache.update(token=d["access_token"], exp=time.time() + int(d.get("expires_in", 3600)))
        return d["access_token"]
    if _real(s.gmail_access_token):
        return s.gmail_access_token
    if any(v and v.strip().lower().startswith("mock-") for v in (s.gmail_refresh_token, s.google_client_id, s.google_client_secret, s.gmail_access_token)):
        raise ToolNotConfigured(f"placeholder key: Gmail credentials still hold mock values; fill in GMAIL_REFRESH_TOKEN + GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET (or GMAIL_ACCESS_TOKEN) in {ENV_NAME}")
    raise ToolNotConfigured(f"not configured: set GMAIL_REFRESH_TOKEN + GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET (or GMAIL_ACCESS_TOKEN) in {ENV_NAME}")


def _gmail_http_error(r: httpx.Response) -> GmailError:
    msg, gstatus = _google_error(r)
    code = r.status_code
    if code == 401:
        if _has_refresh_setup():
            hq = "Gmail rejected the refreshed access token (HTTP 401). Check GOOGLE_CLIENT_ID/SECRET and GMAIL_REFRESH_TOKEN."
        else:
            hq = "Gmail access expired (HTTP 401). Add GMAIL_REFRESH_TOKEN to the 1Password Environment (python scripts/get_gmail_refresh_token.py) and restart the backend."
    elif code == 403:
        hq = "Gmail refused access (HTTP 403). Enable the Gmail API in Google Cloud and make sure the token has the gmail.readonly scope."
    elif code == 429:
        hq = "Gmail is rate limiting us (HTTP 429). Try again in a minute."
    else:
        hq = f"Gmail request failed (HTTP {code})."
    return GmailError(hq, code, msg, gstatus)


def _decode_b64url(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", html)
    return re.sub(r"[ \t]+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def _find_part(payload: dict, mime: str) -> str:
    data = (payload.get("body") or {}).get("data")
    if data and (payload.get("mimeType") or "").lower().startswith(mime):
        return _decode_b64url(data)
    for part in payload.get("parts") or []:
        t = _find_part(part, mime)
        if t:
            return t
    return ""


def _body_text(payload: dict) -> str:
    """Message body: first text/plain part (base64url), else the text/html part with tags stripped, else empty."""
    return _find_part(payload, "text/plain") or _html_to_text(_find_part(payload, "text/html"))


async def _gmail_get(c: httpx.AsyncClient, url: str, params: dict | None = None) -> httpx.Response:
    """GET with the Bearer token. On a 401 with the refresh flow configured, refresh once and retry."""
    token = await _gmail_token()
    r = await c.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
    if r.status_code == 401 and _has_refresh_setup():
        token = await _gmail_token(force_refresh=True)
        r = await c.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
    return r


def _tell_hq(ctx: dict, text: str):
    if ctx.get("dinner_id"):
        dinners.post_hq(ctx["dinner_id"], ctx.get("bot_id") or "communicator", text)
        ctx["hq_posted"] = True


@tool("read_guest_replies", "Read-only: search the host's Gmail for guest replies (e.g. 'newer_than:7d subject:dinner') and return sender, subject, date and plain-text body of the newest matches. On failure it returns {error, http_status, google_message}: tell the host in HQ, do not guess at replies.",
      {"type": "object", "properties": {"query": {"type": "string", "description": "Gmail search query"}, "max_results": {"type": "integer"}}, "required": ["query"]})
async def read_guest_replies(ctx: dict, query: str, max_results: int = 5):
    out, failed = [], []
    try:
        async with _client() as c:  # scope needed: gmail.readonly
            r = await _gmail_get(c, GMAIL_BASE, {"q": query, "maxResults": max(1, min(int(max_results), 10))})
            if r.status_code != 200:
                raise _gmail_http_error(r)
            for m in r.json().get("messages", []):
                g = await _gmail_get(c, f"{GMAIL_BASE}/{m['id']}", {"format": "full"})
                if g.status_code != 200:
                    failed.append({"id": m["id"], "http_status": g.status_code, "google_message": _google_error(g)[0]})
                    continue
                msg = g.json()
                h = {x["name"].lower(): x["value"] for x in msg.get("payload", {}).get("headers", [])}
                out.append({"id": msg["id"], "thread_id": msg.get("threadId"), "from": h.get("from"), "subject": h.get("subject"),
                            "date": h.get("date"), "body": (_body_text(msg.get("payload", {})) or msg.get("snippet", ""))[:2000]})
    except GmailError as e:
        _tell_hq(ctx, e.hq)
        return e.as_result()
    except ToolNotConfigured as e:
        _tell_hq(ctx, f"Gmail is not set up: {str(e)[:160]}")
        raise
    except httpx.HTTPError as e:
        _tell_hq(ctx, f"Could not reach Gmail ({type(e).__name__}). Check the network and try again.")
        return {"error": f"Gmail network error: {type(e).__name__}: {e}"}
    if not out and not failed:
        return {"messages": [], "note": f"No Gmail messages matched {query!r}."}
    if failed:
        _tell_hq(ctx, f"Gmail: {len(failed)} message(s) could not be read (HTTP {failed[0]['http_status']}).")
        return {"messages": out, "failed": failed}
    return {"messages": out}


@tool("send_email", "Send an email to a guest (SendGrid). The from-address is SENDGRID_FROM_EMAIL.",
      {"type": "object", "properties": {"to": {"type": "string"}, "subject": {"type": "string"}, "body": {"type": "string"}}, "required": ["to", "subject", "body"]})
async def send_email(ctx: dict, to: str, subject: str, body: str):
    key = _require(settings.sendgrid_api_key, "SENDGRID_API_KEY")
    sender = _require(settings.sendgrid_from_email, "SENDGRID_FROM_EMAIL")
    async with _client() as c:
        r = await c.post("https://api.sendgrid.com/v3/mail/send", headers={"Authorization": f"Bearer {key}"},
                         json={"personalizations": [{"to": [{"email": to}]}], "from": {"email": sender},
                               "subject": subject, "content": [{"type": "text/plain", "value": body}]})
        if r.status_code >= 300:
            msg = r.text[:300]
            if ctx.get("dinner_id"):
                _tell_hq(ctx, f"Email to {to} failed (SendGrid HTTP {r.status_code}). Check SENDGRID_API_KEY and that SENDGRID_FROM_EMAIL is a verified sender.")
            return {"error": f"SendGrid HTTP {r.status_code}: {msg}", "status": r.status_code}
        return {"status": r.status_code}
