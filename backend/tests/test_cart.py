import asyncio
import json

from fastapi.testclient import TestClient

from app import dinners, tools
from app.main import app
from app.settings import settings
from tests.test_dinners import MSG, parse_sse

settings.mock_llm = True
settings.mock_delay = 0
c = TestClient(app)


def test_new_dinner_has_empty_cart():
    d = c.post("/dinners").json()
    assert d["cart"] == {"items": [], "total": 0.0}


def test_mock_run_builds_cart_consistent_with_budget():
    did = c.post("/dinners").json()["id"]
    c.post(f"/dinners/{did}/messages?wait=true", json={"content": MSG})
    s = c.get(f"/dinners/{did}").json()
    cart = s["cart"]
    assert len(cart["items"]) == 10 and cart["total"] == 20.44
    for it in cart["items"]:
        assert set(it) == {"id", "course", "item", "quantity", "price", "store", "url", "note"}
        assert it["url"].startswith(("https://www.target.com/s?searchTerm=", "https://www.walmart.com/search?q="))
        assert it["store"] in ("Target", "Walmart") and "Example price" in it["note"]
    by = {}
    for it in cart["items"]:
        by[it["course"]] = round(by.get(it["course"], 0) + it["price"], 2)
    assert by == {"starter": 4.62, "main": 7.21, "side": 4.34, "dessert": 4.27}
    m = s["menu"]
    assert (m["total"], m["remaining"], m["budget"]) == (20.44, 64.56, 85.0)
    evs = parse_sse(c.get(f"/dinners/{did}/events?after=0&follow=false").text)
    carts = [e for e in evs if e[1] == "cart.updated"]
    assert carts and carts[-1][2] == cart  # event carries the full cart
    assert len(carts[-1][2]["items"]) == 10 and len(carts[0][2]["items"]) == 1  # grows line by line


def test_budget_uses_cart_total_when_cart_has_items():
    did = dinners.create()
    dinners.set_meta(did, budget=50)
    dinners.set_course(did, "main", dish="Stew", cost=10)
    assert dinners.menu(did)["total"] == 10 and dinners.menu(did)["remaining"] == 40  # no cart: course costs
    dinners.set_cart_item(did, "main", "Chickpeas", "2 cans", 3.5, "Target", "https://www.target.com/p/x")
    m = dinners.menu(did)
    assert (m["total"], m["remaining"]) == (3.5, 46.5)  # cart total wins
    assert next(x for x in m["courses"] if x["course"] == "main")["cost"] == 3.5
    dinners.set_cart_item(did, "main", "chickpeas", "3 cans", 4.5, "Target", "https://www.target.com/p/x")  # same item updates
    assert len(dinners.cart_state(did)["items"]) == 1 and dinners.menu(did)["total"] == 4.5
    dinners.clear_cart(did)
    assert dinners.menu(did)["total"] == 10  # back to course costs


def test_set_cart_item_tool_validates_url():
    did = dinners.create()
    ctx = {"dinner_id": did, "bot_id": "shopper"}
    bad = json.loads(asyncio.run(tools.run_tool("set_cart_item", {"course": "main", "item": "x", "quantity": "1", "price": 1, "url": "not-a-url"}, ctx)))
    assert "error" in bad and dinners.cart_state(did)["items"] == []
    ok = json.loads(asyncio.run(tools.run_tool("set_cart_item", {"course": "main", "item": "x", "quantity": "1", "price": 1.25, "store": "Kroger", "url": "https://www.kroger.com/p/x/1"}, ctx)))
    assert ok["ok"] and ok["cart_total"] == 1.25
    assert json.loads(asyncio.run(tools.run_tool("clear_cart", {}, ctx)))["cart_total"] == 0
