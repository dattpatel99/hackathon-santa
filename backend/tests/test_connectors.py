import asyncio
import base64
import json

import httpx

from app import tools
from app.settings import settings


def run(name, args):
    return json.loads(asyncio.run(tools.run_tool(name, args, {})))


def patch_http(monkeypatch, handler):
    monkeypatch.setattr(tools, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def reset(monkeypatch, **kw):
    for k in ("gmail_access_token", "gmail_refresh_token", "google_client_id", "google_client_secret", "sendgrid_api_key", "sendgrid_from_email"):
        monkeypatch.setattr(settings, k, kw.get(k))
    tools._gmail_cache.update(token=None, exp=0.0)


def b64(t):
    return base64.urlsafe_b64encode(t.encode()).decode().rstrip("=")


def test_send_email_uses_from_env(monkeypatch):
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        return httpx.Response(202)

    reset(monkeypatch, sendgrid_api_key="SG.real", sendgrid_from_email="host@example.org")
    patch_http(monkeypatch, handler)
    assert run("send_email", {"to": "a@b.co", "subject": "s", "body": "b"}) == {"status": 202}
    assert seen["body"]["from"] == {"email": "host@example.org"}


def test_send_email_missing_or_placeholder_from(monkeypatch):
    reset(monkeypatch, sendgrid_api_key="SG.real")
    assert "SENDGRID_FROM_EMAIL" in run("send_email", {"to": "a@b.co", "subject": "s", "body": "b"})["error"]
    reset(monkeypatch, sendgrid_api_key="SG.real", sendgrid_from_email="mock-from-email")
    assert "placeholder key" in run("send_email", {"to": "a@b.co", "subject": "s", "body": "b"})["error"]


def gmail_handler(calls):
    def handler(req):
        calls.append(str(req.url))
        if req.url.host == "oauth2.googleapis.com":
            form = dict(x.split("=") for x in req.content.decode().split("&"))
            assert form["grant_type"] == "refresh_token" and form["refresh_token"] == "rt"
            return httpx.Response(200, json={"access_token": "fresh-token", "expires_in": 3600})
        assert req.headers["authorization"] in ("Bearer fresh-token", "Bearer static-token")
        if req.url.path.endswith("/messages"):
            assert req.url.params["q"] == "from:datt"
            return httpx.Response(200, json={"messages": [{"id": "m1"}]})
        return httpx.Response(200, json={"id": "m1", "threadId": "t1", "snippet": "snip", "payload": {
            "headers": [{"name": "From", "value": "Datt <datt@gmail.com>"}, {"name": "Subject", "value": "Re: dinner"}, {"name": "Date", "value": "Sat"}],
            "mimeType": "multipart/alternative",
            "parts": [{"mimeType": "text/plain", "body": {"data": b64("I am allergic to shellfish.")}}]}})
    return handler


def test_read_guest_replies_with_refresh_token(monkeypatch):
    calls = []
    reset(monkeypatch, gmail_refresh_token="rt", google_client_id="cid", google_client_secret="sec", gmail_access_token="static-token")
    patch_http(monkeypatch, gmail_handler(calls))
    out = run("read_guest_replies", {"query": "from:datt"})
    assert out["messages"][0]["from"] == "Datt <datt@gmail.com>" and out["messages"][0]["body"] == "I am allergic to shellfish."
    assert any("oauth2.googleapis.com/token" in c for c in calls)
    n = len([c for c in calls if "oauth2" in c])
    run("read_guest_replies", {"query": "from:datt"})  # token cached, no second refresh
    assert len([c for c in calls if "oauth2" in c]) == n


def test_read_guest_replies_falls_back_to_access_token(monkeypatch):
    calls = []
    reset(monkeypatch, gmail_access_token="static-token")
    patch_http(monkeypatch, gmail_handler(calls))
    assert run("read_guest_replies", {"query": "from:datt"})["messages"]
    assert not any("oauth2" in c for c in calls)


def test_gmail_placeholder_and_missing(monkeypatch):
    reset(monkeypatch, gmail_access_token="mock-gmail-access-token", gmail_refresh_token="mock-refresh", google_client_id="mock-id", google_client_secret="mock-secret")
    assert "placeholder key" in run("read_guest_replies", {"query": "x"})["error"]
    reset(monkeypatch)
    assert "not configured" in run("read_guest_replies", {"query": "x"})["error"]
