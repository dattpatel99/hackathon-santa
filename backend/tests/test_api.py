from fastapi.testclient import TestClient

from app.main import app
from app.settings import settings

c = TestClient(app)


def test_bots():
    r = c.get("/bots")
    assert r.status_code == 200
    assert {b["id"] for b in r.json()} == {"chef_santa", "communicator", "chef", "shopper"}
    assert next(b for b in r.json() if b["id"] == "chef_santa")["name"] == "Chef Santa"


def test_cors_allows_frontend_dev_origin():
    r = c.options("/dinners", headers={"Origin": "http://localhost:4173", "Access-Control-Request-Method": "POST"})
    assert r.headers.get("access-control-allow-origin") == "http://localhost:4173"


def test_legacy_session_no_key():
    settings.mock_llm = False
    settings.xai_api_key = None
    try:
        sid = c.post("/sessions", json={"bot_id": "event_manager"}).json()["id"]  # alias
        assert c.get(f"/sessions/{sid}").json()["bot_id"] == "chef_santa"
        r = c.post(f"/sessions/{sid}/messages", json={"content": "hi"})
        assert r.status_code == 502 and "XAI_API_KEY" in r.text
        assert c.post("/sessions", json={"bot_id": "nope"}).status_code == 404
    finally:
        settings.mock_llm = True


def test_placeholder_connector_keys_are_not_configured():
    import asyncio
    from app import tools
    from app.settings import settings

    old = settings.instacart_api_key
    settings.instacart_api_key = "mock-instacart-api-key"
    try:
        out = asyncio.run(tools.run_tool("add_to_cart", {"item": "rice"}, {}))
        assert "placeholder key" in out and "INSTACART_API_KEY" in out
    finally:
        settings.instacart_api_key = old
