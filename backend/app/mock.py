"""Scripted run for MOCK_LLM=1: reproduces the 'Sleigh the Menu' flow through the same dinners.* functions real tools use.
Guests/time/budget are parsed from the user's message the way the frontend does; dishes are scripted."""
import asyncio
import re
from urllib.parse import quote_plus

from . import dinners
from .settings import settings

SCRIPT = [  # course, dish, minutes, cost, chef line, shopper line
    ("starter", "Citrus fennel salad", 20, 4.62, "Starter: Citrus fennel salad. It stays clear of every restriction in the inbox.",
     "Citrus fennel salad is about $4.62. I am keeping a running total."),
    ("main", "Chickpea tomato stew", 40, 7.21, "Main: Chickpea tomato stew. It stays clear of every restriction in the inbox.",
     "Chickpea tomato stew is about $7.21. I am keeping a running total."),
    ("side", "Cranberry rice pilaf", 30, 4.34, "Side: Cranberry rice pilaf. It stays clear of every restriction in the inbox.",
     "Cranberry rice pilaf is about $4.34. I am keeping a running total."),
    ("dessert", "Olive oil citrus cake", 55, 4.27, "Dessert: Olive oil citrus cake. It stays clear of every restriction in the inbox.",
     "Olive oil citrus cake is about $4.27. I am keeping a running total."),
]
MOCK_NOTE = "Example price (mock mode). The link opens a retailer search page, not a verified product page."
CART = {  # course -> (item, quantity, price, store, search term); line prices sum to each course's scripted cost
    "starter": [("Fennel bulbs", "2 bulbs", 2.98, "Walmart", "fennel"), ("Navel oranges", "3 lb bag", 1.64, "Target", "navel oranges")],
    "main": [("Canned chickpeas (15 oz)", "2 cans", 2.18, "Target", "chickpeas"), ("Crushed tomatoes (28 oz)", "1 can", 2.49, "Walmart", "crushed tomatoes"),
             ("Yellow onions", "2 onions", 1.34, "Target", "yellow onions"), ("Garlic", "1 head", 1.20, "Walmart", "garlic")],
    "side": [("Long-grain rice (2 lb)", "1 bag", 2.12, "Walmart", "long grain rice"), ("Dried cranberries (5 oz)", "1 bag", 2.22, "Target", "dried cranberries")],
    "dessert": [("Extra-virgin olive oil (8.5 oz)", "1 bottle", 2.99, "Walmart", "olive oil"), ("Lemons", "3 lemons", 1.28, "Target", "lemons")],
}


def search_url(store: str, term: str) -> str:
    q = quote_plus(term)
    return f"https://www.walmart.com/search?q={q}" if store == "Walmart" else f"https://www.target.com/s?searchTerm={q}"


STOP = set("please invite email emails budget of is at around serve serving dinner for the table wish wishing coming guest guests people and a an to my our with on in pm am dollars holiday christmas feast supper family new year years send these this".split())
BUDGET_RE = r"\$\s*(\d+(?:\.\d{1,2})?)|\bbudget\s*(?:of|is|:)?\s*\$?\s*(\d+(?:\.\d{1,2})?)|\b(\d+(?:\.\d{1,2})?)\s*dollars\b"
TIME_RE = r"\b(\d{1,2}:\d{2}\s*(?:am|pm)?|\d{1,2}\s*(?:am|pm))\b"


def money(v: float) -> str:
    return "$%.2f" % v


def parse_guests(text: str) -> list[str]:
    emails = re.findall(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", text, re.I)
    rest = text
    for e in emails:
        rest = rest.replace(e, ",")
    rest = re.sub(BUDGET_RE + "|" + TIME_RE, " ", rest, flags=re.I)
    names = [e.split("@")[0].replace(".", " ").replace("_", " ") for e in emails]
    for part in re.split(r"[,;&\n]+|\band\b", rest, flags=re.I):
        words = [re.sub(r"[^A-Za-z.'-]", "", w) for w in part.split()]
        words = [w for w in words if len(w) > 1 and w.lower() not in STOP]
        if words:
            names.append(" ".join(words))
    out = []
    for n in names:
        t = n.strip().title()
        if t and t not in out:
            out.append(t)
    return out


def should_plan(text: str) -> bool:  # port of the frontend's shouldPlan()
    t = text.strip()
    is_q = t.endswith("?") or re.match(r"^(who|what|when|where|why|how|are|is|can|do|did|will|should)\b", t, re.I)
    if is_q and "@" not in t and "," not in t:
        return False
    return bool("@" in t or (re.search(r",| and ", t, re.I) and re.search(r"[a-z]", t, re.I)) or re.match(r"^(email|plan|start|build|invite)\b", t, re.I))


async def _pause(mult: float = 1.0):
    await asyncio.sleep(settings.mock_delay * mult)


async def _stream_chat(did: str, text: str):
    for w in text.split(" "):
        dinners.emit(did, "chat.token", {"text": w + " "})
        await asyncio.sleep(settings.mock_delay * 0.03)
    dinners.add_chat(did, "assistant", "Chef Santa", text)


async def handle_notes(did: str, pendings):
    """Mock stand-in for 'Chef Santa feeds a mid-run host message to the team': every note shows up in HQ, none is dropped."""
    for p in pendings:
        dinners.post_hq(did, "chef", f"Note from the host: “{p.text[:160]}”. I'll work it into the courses still to come.")


async def _notes(did: str, drain):
    if drain:
        await handle_notes(did, await drain())


def quick_reply(did: str, text: str) -> str:
    """Scripted mid-run Chef Santa reply: status questions get the live status, anything else is acknowledged and passed on."""
    done = sum(1 for c in dinners.menu(did)["courses"] if c["dish"])
    st = dinners.status(did)
    if re.search(r"\?|\b(status|progress|ready|done|how|where|what)\b", text, re.I):
        return f"Still cooking: {st.lower()}. {done} of 4 courses are on the menu so far."
    return "Got it. I've passed that to the team and they'll work it in as soon as the current step finishes."


async def run(did: str, user_text: str, drain=None):
    b = re.search(BUDGET_RE, user_text, re.I)
    t = re.search(TIME_RE, user_text, re.I)
    if b or t:  # absorb details even when no guests are given yet
        dinners.set_meta(did, serve_time=t.group(1) if t else None,
                         budget=float(next(g for g in b.groups() if g)) if b else None)
    if not dinners.menu(did)["is_empty"]:
        await _stream_chat(did, "The menu is already up. Tell me what to change and I will re-sleigh it.")
        return
    guests = parse_guests(user_text) if should_plan(user_text) else []
    if not guests:
        await _stream_chat(did, "Send the emails or names here and I'll sleigh the menu.")
        return
    names = ", ".join(guests)
    dinners.set_status(did, f"Emailing {names}")
    dinners.set_meta(did, guests=guests)
    await _stream_chat(did, f"Wish received. I'll have Communicator email {names}, then I'll sleigh the menu as the replies come in.")
    await _pause()
    await _notes(did, drain)
    for g in guests:
        dinners.post_hq(did, "communicator", f"Email sent to {g} about the holiday dinner.")
        await _pause(0.5)
        dinners.post_hq(did, "communicator", f"{g} wrote back with no restrictions.")
        await _pause(0.5)
    dinners.post_hq(did, "chef", "I have the replies. I'll write one course at a time and skip anything the emails ruled out.")
    await _pause()
    for course, dish, minutes, cost, chef_line, shop_line in SCRIPT:
        dinners.post_hq(did, "chef", chef_line)
        dinners.set_course(did, course, dish=dish, minutes=minutes)
        await _pause(0.7)
        dinners.post_hq(did, "shopper", shop_line)
        for item, qty, price, store, term in CART[course]:
            dinners.set_cart_item(did, course, item, qty, price, store, search_url(store, term), MOCK_NOTE)
        dinners.set_course(did, course, cost=cost)
        await _pause(0.7)
        await _notes(did, drain)
    await _notes(did, drain)
    mm = dinners.menu(did)
    dinners.post_hq(did, "shopper", f"The cart lands at {money(mm['total'])}.")
    dinners.post_hq(did, "shopper", "Cart is ready. In mock mode the links are retailer search pages with example prices; real runs use product pages found by web search.")
    dishes = ", ".join(c["dish"] for c in mm["courses"])
    await _stream_chat(did, f"The menu is up. {dishes}. Shopper's cart comes to {money(mm['total'])}.")
    dinners.set_status(did, f"Menu set for {len(guests)} guests")
