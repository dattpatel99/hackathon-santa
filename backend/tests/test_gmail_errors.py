"""Bug 2: Gmail read failures are explicit (HTTP status + Google's message), show up in HQ, and the helper script works."""
import asyncio
import json
import sys
import types

import httpx

from app import dinners, tools
from app.settings import settings


def b64(t):
    import base64
    return base64.urlsafe_b64encode(t.encode()).decode().rstrip("=")


def setup(monkeypatch, handler, **kw):
    for k in ("gmail_access_token", "gmail_refresh_token", "google_client_id", "google_client_secret"):
        monkeypatch.setattr(settings, k, kw.get(k))
    tools._gmail_cache.update(token=None, exp=0.0)
    monkeypatch.setattr(tools, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    did = dinners.create()
    return did, {"dinner_id": did, "bot_id": "communicator"}


def call(ctx, **args):
    return json.loads(asyncio.run(tools.run_tool("read_guest_replies", {"query": "x", **args}, ctx)))


def hq_texts(did):
    return [h["text"] for h in dinners.state(did)["hq"] if h["bot"] == "communicator"]


GOOGLE_401 = {"error": {"code": 401, "message": "Request had invalid authentication credentials.", "status": "UNAUTHENTICATED"}}


def test_expired_access_token_is_explicit_and_posted_to_hq(monkeypatch):
    seen = {}

    def handler(req):
        seen["url"], seen["auth"], seen["params"] = req.url.path, req.headers["authorization"], dict(req.url.params)
        return httpx.Response(401, json=GOOGLE_401)

    did, ctx = setup(monkeypatch, handler, gmail_access_token="ya29.expired")
    out = call(ctx, max_results=3)
    assert seen["url"] == "/gmail/v1/users/me/messages" and seen["auth"] == "Bearer ya29.expired"
    assert seen["params"] == {"q": "x", "maxResults": "3"}
    assert out["http_status"] == 401 and out["google_status"] == "UNAUTHENTICATED"
    assert "invalid authentication" in out["google_message"] and "GMAIL_REFRESH_TOKEN" in out["error"]
    assert any("Gmail access expired" in t and "GMAIL_REFRESH_TOKEN" in t for t in hq_texts(did))


def test_403_api_disabled(monkeypatch):
    body = {"error": {"code": 403, "message": "Gmail API has not been used in project 1 before or it is disabled.", "status": "PERMISSION_DENIED"}}
    did, ctx = setup(monkeypatch, lambda req: httpx.Response(403, json=body), gmail_access_token="t")
    out = call(ctx)
    assert out["http_status"] == 403 and "disabled" in out["google_message"] and "gmail.readonly" in out["error"]
    assert any("HTTP 403" in t for t in hq_texts(did))


def test_refresh_token_rejected(monkeypatch):
    def handler(req):
        assert req.url.host == "oauth2.googleapis.com"
        return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."})

    did, ctx = setup(monkeypatch, handler, gmail_refresh_token="rt", google_client_id="cid", google_client_secret="sec")
    out = call(ctx)
    assert out["http_status"] == 400 and out["google_status"] == "invalid_grant" and "revoked" in out["google_message"]
    assert any("refresh token rejected" in t for t in hq_texts(did))


def test_401_with_cached_token_refreshes_once_and_retries(monkeypatch):
    log = []

    def handler(req):
        if req.url.host == "oauth2.googleapis.com":
            log.append("refresh")
            return httpx.Response(200, json={"access_token": f"tok{log.count('refresh')}", "expires_in": 3600})
        log.append(req.headers["authorization"])
        if req.headers["authorization"] == "Bearer tok1":
            return httpx.Response(401, json=GOOGLE_401)
        return httpx.Response(200, json={})

    did, ctx = setup(monkeypatch, handler, gmail_refresh_token="rt", google_client_id="cid", google_client_secret="sec")
    out = call(ctx)
    assert out["messages"] == [] and "No Gmail messages matched" in out["note"]
    assert log == ["refresh", "Bearer tok1", "refresh", "Bearer tok2"]


def test_html_only_body_and_unreadable_message_are_reported(monkeypatch):
    def handler(req):
        if req.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "a"}, {"id": "b"}]})
        if req.url.path.endswith("/a"):
            return httpx.Response(200, json={"id": "a", "snippet": "s", "payload": {"mimeType": "multipart/alternative", "headers": [], "parts": [
                {"mimeType": "text/html", "body": {"data": b64("<p>I can't eat <b>nuts</b>.</p><style>x{}</style>")}}]}})
        return httpx.Response(404, json={"error": {"code": 404, "message": "Requested entity was not found.", "status": "NOT_FOUND"}})

    did, ctx = setup(monkeypatch, handler, gmail_access_token="t")
    out = call(ctx)
    assert out["messages"][0]["body"].replace(" .", ".") == "I can't eat nuts."
    assert out["failed"][0]["http_status"] == 404 and "not found" in out["failed"][0]["google_message"]
    assert any("could not be read" in t for t in hq_texts(did))


def test_not_configured_still_posts_to_hq(monkeypatch):
    did, ctx = setup(monkeypatch, lambda req: httpx.Response(500))
    out = call(ctx)
    assert "not configured" in out["error"]
    assert any("Gmail is not set up" in t for t in hq_texts(did))


def test_sendgrid_failure_is_explicit(monkeypatch):
    monkeypatch.setattr(settings, "sendgrid_api_key", "SG.x")
    monkeypatch.setattr(settings, "sendgrid_from_email", "a@b.co")
    did, ctx = setup(monkeypatch, lambda req: httpx.Response(403, json={"errors": [{"message": "The from address does not match a verified Sender Identity."}]}))
    out = json.loads(asyncio.run(tools.run_tool("send_email", {"to": "g@x.co", "subject": "s", "body": "b"}, ctx)))
    assert out["status"] == 403 and "verified Sender" in out["error"]
    assert any("Email to g@x.co failed" in t for t in hq_texts(did))


# ---- scripts/get_gmail_refresh_token.py ----------------------------------------
def load_script():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("get_gmail_refresh_token", Path(__file__).resolve().parent.parent / "scripts" / "get_gmail_refresh_token.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeFlow:
    calls = {}

    @classmethod
    def from_client_config(cls, config, scopes):
        cls.calls = {"config": config, "scopes": scopes}
        return cls()

    def run_local_server(self, **kw):
        FakeFlow.calls["kw"] = kw
        return types.SimpleNamespace(refresh_token="1//refresh-abc", token="ya29.secret-access")


def test_refresh_token_script(monkeypatch, capsys):
    mod = load_script()
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "GOCSPX-secret")
    monkeypatch.setattr(mod, "get_refresh_token", lambda env=None, flow_cls=None, _orig=mod.get_refresh_token: _orig(env, FakeFlow))
    assert mod.main() == 0
    out = capsys.readouterr().out
    assert "1//refresh-abc" in out and "GMAIL_REFRESH_TOKEN" in out
    assert "ya29.secret-access" not in out and "GOCSPX-secret" not in out  # only the refresh token is printed
    assert FakeFlow.calls["scopes"] == ["https://www.googleapis.com/auth/gmail.readonly"]
    assert FakeFlow.calls["kw"]["access_type"] == "offline" and FakeFlow.calls["kw"]["prompt"] == "consent"
    assert FakeFlow.calls["config"]["installed"]["client_id"] == "cid.apps.googleusercontent.com"


def test_refresh_token_script_needs_real_client(monkeypatch):
    mod = load_script()
    for env in ({}, {"GOOGLE_CLIENT_ID": "mock-id", "GOOGLE_CLIENT_SECRET": "mock-secret"}):
        try:
            mod.get_refresh_token(env, FakeFlow)
            raise AssertionError("expected SystemExit")
        except SystemExit as e:
            assert "GOOGLE_CLIENT_ID" in str(e) and "op run --environment x4hvze4kflto5e535y6q5wg7uu" in str(e)
