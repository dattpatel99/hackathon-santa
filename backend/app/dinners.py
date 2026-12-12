"""Dinner resource: state + persisted event log (SQLite). Every mutation emits an event row;
the SSE endpoint just tails the events table, so reload == GET state + resume from last_event_id."""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime, timezone

from bots import BOTS
from .store import _db, _lock

COURSES = ["starter", "main", "side", "dessert"]  # lowercase keys, same as the frontend data-course attributes
DEFAULT_STATUS = "Waiting on the wish list"
SEED_CHAT = "Tell me what you're wishing for. Drop the emails or names here, plus a time if you have one, and I'll sleigh the menu."
SEED_HQ = [  # same intro lines the frontend showed before a plan started
    ("communicator", "Once the guest list lands, I'll write a check-in for each person and bring the replies back."),
    ("chef", "No guest list yet. I'll draft the menu as soon as the replies arrive."),
    ("shopper", "I'll build the cart when the ingredient list is ready."),
]

with _lock:
    _db.executescript("""
    CREATE TABLE IF NOT EXISTS dinners (id TEXT PRIMARY KEY, title TEXT, serve_time TEXT, guests TEXT, budget REAL, status TEXT, created REAL);
    CREATE TABLE IF NOT EXISTS chat (n INTEGER PRIMARY KEY AUTOINCREMENT, dinner_id TEXT, role TEXT, author TEXT, text TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS hq (n INTEGER PRIMARY KEY AUTOINCREMENT, dinner_id TEXT, bot TEXT, bot_display TEXT, text TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS courses (dinner_id TEXT, course TEXT, dish TEXT, minutes INTEGER, cost REAL, PRIMARY KEY (dinner_id, course));
    CREATE TABLE IF NOT EXISTS events (n INTEGER PRIMARY KEY AUTOINCREMENT, dinner_id TEXT, type TEXT, data TEXT, ts REAL);
    CREATE TABLE IF NOT EXISTS cart (n INTEGER PRIMARY KEY AUTOINCREMENT, dinner_id TEXT, course TEXT, item TEXT, quantity TEXT, price REAL, store TEXT, url TEXT, note TEXT);
    CREATE TABLE IF NOT EXISTS items (n INTEGER PRIMARY KEY AUTOINCREMENT, dinner_id TEXT, item TEXT);
    """)
    _db.commit()


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _q(sql: str, args=()):
    with _lock:
        return _db.execute(sql, args).fetchall()


def _x(sql: str, args=()):
    with _lock:
        cur = _db.execute(sql, args)
        _db.commit()
        return cur.lastrowid


def exists(did: str) -> bool:
    return bool(_q("SELECT 1 FROM dinners WHERE id=?", (did,)))


def create() -> str:
    did = uuid.uuid4().hex[:12]
    # frontend defaults: Holiday dinner, 6:30 PM, $85 table
    _x("INSERT INTO dinners VALUES (?,?,?,?,?,?,?)", (did, "Holiday dinner", "6:30 PM", "[]", 85.0, DEFAULT_STATUS, time.time()))
    add_chat(did, "assistant", "Chef Santa", SEED_CHAT)
    for bot, txt in SEED_HQ:
        post_hq(did, bot, txt)
    return did


def emit(did: str, type_: str, data: dict) -> int:
    return _x("INSERT INTO events (dinner_id,type,data,ts) VALUES (?,?,?,?)", (did, type_, json.dumps(data), time.time()))


def events_after(did: str, after: int, limit: int = 500) -> list[dict]:
    rows = _q("SELECT n,type,data FROM events WHERE dinner_id=? AND n>? ORDER BY n LIMIT ?", (did, after, limit))
    return [{"id": n, "type": t, "data": json.loads(d)} for n, t, d in rows]


def last_event_id(did: str) -> int:
    return _q("SELECT COALESCE(MAX(n),0) FROM events WHERE dinner_id=?", (did,))[0][0]


def prune_tokens(did: str):
    _x("DELETE FROM events WHERE dinner_id=? AND type='chat.token'", (did,))


# ---- chat / hq ---------------------------------------------------------------
def add_chat(did: str, role: str, author: str, text: str, quick: bool = False) -> dict:
    """quick=True marks a mid-run Chef Santa reply (event only): the UI must not let it replace the live streaming bubble."""
    ts = time.time()
    n = _x("INSERT INTO chat (dinner_id,role,author,text,ts) VALUES (?,?,?,?,?)", (did, role, author, text, ts))
    m = {"id": f"m{n}", "role": role, "author": author, "text": text, "ts": iso(ts)}
    emit(did, "chat.message", {**m, "quick": True} if quick else m)
    return m


def post_hq(did: str, bot: str, text: str) -> dict:
    ts = time.time()
    disp = BOTS[bot].name if bot in BOTS else bot
    n = _x("INSERT INTO hq (dinner_id,bot,bot_display,text,ts) VALUES (?,?,?,?,?)", (did, bot, disp, text, ts))
    m = {"id": f"h{n}", "bot": bot, "bot_display": disp, "text": text, "ts": iso(ts)}
    emit(did, "hq.message", m)
    return m


# ---- menu / status -----------------------------------------------------------
def parse_clock(value) -> tuple[int, int] | None:
    """'18:30' | '6:30 PM' | '7pm' | '7 PM' -> (hour24, minute)."""
    m = re.match(r"^\s*(\d{1,2})(?::(\d{2}))?\s*([ap]m)?\s*$", str(value), re.I)
    if not m:
        return None
    h, mi, mer = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
    if mer == "pm" and h < 12:
        h += 12
    if mer == "am" and h == 12:
        h = 0
    return (h, mi) if 0 <= h < 24 and 0 <= mi < 60 else None


def clock_label(hm: tuple[int, int]) -> str:
    """Same format as the frontend's clockLabel(): '6:30 PM', '7 PM'."""
    h, m = hm
    shown = h % 12 or 12
    suffix = "PM" if h >= 12 else "AM"
    return f"{shown}:{m:02d} {suffix}" if m else f"{shown} {suffix}"


def menu(did: str) -> dict:
    d = _q("SELECT title,serve_time,guests,budget FROM dinners WHERE id=?", (did,))[0]
    cs = {c: (dish, mins, cost) for c, dish, mins, cost in _q("SELECT course,dish,minutes,cost FROM courses WHERE dinner_id=?", (did,))}
    courses = []
    for c in COURSES:
        dish, mins, cost = cs.get(c, (None, None, None))
        courses.append({"course": c, "label": c.capitalize(), "dish": dish, "name": dish, "minutes": mins, "cost": cost})
    cart = cart_state(did)
    by_course: dict[str, float] = {}
    for it in cart["items"]:
        by_course[it["course"]] = round(by_course.get(it["course"], 0) + it["price"], 2)
    for c in courses:  # a course that has cart lines is priced from them
        if c["course"] in by_course:
            c["cost"] = by_course[c["course"]]
    # budget math: cart total when the cart has items, else the course costs
    total = cart["total"] if cart["items"] else round(sum(c["cost"] or 0 for c in courses), 2)
    budget = d[3]
    remaining = None if budget is None else round(budget - total, 2)
    hm = parse_clock(d[1]) if d[1] else None
    guests = json.loads(d[2])
    return {"title": d[0], "serve_time": d[1], "serve_time_24h": f"{hm[0]:02d}:{hm[1]:02d}" if hm else None,
            "guests": guests, "guest_count": len(guests), "courses": courses,
            "total": total, "budget": budget, "remaining": remaining,
            "over_budget": remaining is not None and remaining < 0,
            "is_empty": not any(c["dish"] for c in courses)}


CART_COURSES = COURSES + ["other"]


def cart_state(did: str) -> dict:
    rows = _q("SELECT n,course,item,quantity,price,store,url,note FROM cart WHERE dinner_id=? ORDER BY n", (did,))
    items = [{"id": f"c{n}", "course": c, "item": i, "quantity": q, "price": p, "store": s, "url": u, "note": note}
             for n, c, i, q, p, s, u, note in rows]
    return {"items": items, "total": round(sum(i["price"] for i in items), 2)}


def _emit_cart(did: str):
    emit(did, "cart.updated", cart_state(did))
    emit(did, "menu.updated", menu(did))  # totals/remaining follow the cart


def set_cart_item(did: str, course: str, item: str, quantity, price, store=None, url=None, note=None) -> dict:
    course = str(course).strip().lower()
    if course not in CART_COURSES:
        raise ValueError(f"course must be one of {CART_COURSES}")
    if not str(item).strip():
        raise ValueError("item is required")
    if url is not None and not re.match(r"^https?://", str(url)):
        raise ValueError("url must be the exact http(s) page URL you found; never invent one")
    price = float(price)
    if price < 0:
        raise ValueError("price must be >= 0")
    q = _q("SELECT n FROM cart WHERE dinner_id=? AND course=? AND lower(item)=lower(?)", (did, course, item))
    if q:
        _x("UPDATE cart SET quantity=?, price=?, store=?, url=?, note=? WHERE n=?", (str(quantity), price, store, url, note, q[0][0]))
    else:
        _x("INSERT INTO cart (dinner_id,course,item,quantity,price,store,url,note) VALUES (?,?,?,?,?,?,?,?)",
           (did, course, str(item).strip(), str(quantity), price, store, url, note))
    _emit_cart(did)
    return cart_state(did)


def clear_cart(did: str, course=None) -> dict:
    if course:
        _x("DELETE FROM cart WHERE dinner_id=? AND course=?", (did, str(course).strip().lower()))
    else:
        _x("DELETE FROM cart WHERE dinner_id=?", (did,))
    _emit_cart(did)
    return cart_state(did)


def status(did: str) -> str:
    return _q("SELECT status FROM dinners WHERE id=?", (did,))[0][0]


def set_status(did: str, text: str):
    if status(did) != text:
        _x("UPDATE dinners SET status=? WHERE id=?", (text, did))
        emit(did, "status.updated", {"text": text})


def set_meta(did: str, title=None, serve_time=None, guests=None, budget=None) -> dict:
    if title is not None:
        _x("UPDATE dinners SET title=? WHERE id=?", (title, did))
    if serve_time is not None:
        hm = parse_clock(serve_time)
        _x("UPDATE dinners SET serve_time=? WHERE id=?", (clock_label(hm) if hm else str(serve_time), did))
    if guests is not None:
        _x("UPDATE dinners SET guests=? WHERE id=?", (json.dumps(list(guests)), did))
    if budget is not None:
        _x("UPDATE dinners SET budget=? WHERE id=?", (float(budget), did))
    m = menu(did)
    emit(did, "menu.updated", m)
    return m


def set_course(did: str, course: str, dish=None, minutes=None, cost=None) -> dict:
    name = str(course).strip().lower()
    if name not in COURSES:
        raise ValueError(f"course must be one of {COURSES}")
    _x("INSERT OR IGNORE INTO courses (dinner_id,course) VALUES (?,?)", (did, name))
    for col, val in (("dish", dish), ("minutes", minutes), ("cost", cost)):
        if val is not None:
            _x(f"UPDATE courses SET {col}=? WHERE dinner_id=? AND course=?", (val, did, name))
    m = menu(did)
    emit(did, "menu.updated", m)
    if all(c["dish"] for c in m["courses"]) and m["guests"]:
        set_status(did, f"Menu set for {len(m['guests'])} guests")  # same wording as the frontend
    return m


def state(did: str) -> dict:
    d = _q("SELECT created FROM dinners WHERE id=?", (did,))[0]
    return {
        "id": did,
        "created": iso(d[0]),
        "status": status(did),
        "menu": menu(did),
        "cart": cart_state(did),
        "chat": [{"id": f"m{n}", "role": r, "author": a, "text": t, "ts": iso(ts)}
                 for n, r, a, t, ts in _q("SELECT n,role,author,text,ts FROM chat WHERE dinner_id=? ORDER BY n", (did,))],
        "hq": [{"id": f"h{n}", "bot": b, "bot_display": bd, "text": t, "ts": iso(ts)}
               for n, b, bd, t, ts in _q("SELECT n,bot,bot_display,text,ts FROM hq WHERE dinner_id=? ORDER BY n", (did,))],
        "last_event_id": last_event_id(did),
    }


def summary(did: str) -> str:
    """Plain-text snapshot of the dinner for a short model call (status questions, mid-run replies)."""
    m, c = menu(did), cart_state(did)
    lines = [f"Dinner state: status={status(did)!r}; title={m['title']!r}; serve time={m['serve_time']}; guests={', '.join(m['guests']) or 'none yet'}; budget=${m['budget']}.",
             "Courses: " + "; ".join(f"{x['label']}={x['dish'] or 'not chosen yet'}" for x in m["courses"]) + ".",
             f"Cart: {len(c['items'])} items, total ${c['total']:.2f}."]
    hq = _q("SELECT bot_display,text FROM hq WHERE dinner_id=? ORDER BY n DESC LIMIT 6", (did,))[::-1]
    lines.append("Recent team (HQ) updates: " + (" | ".join(f"{b}: {t}" for b, t in hq) or "none"))
    return "\n".join(lines)


# ---- LLM item history for Chef Santa ---------------------------------------------
def load_items(did: str) -> list[dict]:
    return [json.loads(r[0]) for r in _q("SELECT item FROM items WHERE dinner_id=? ORDER BY n", (did,))]


def add_item(did: str, item: dict):
    _x("INSERT INTO items (dinner_id,item) VALUES (?,?)", (did, json.dumps(item)))
