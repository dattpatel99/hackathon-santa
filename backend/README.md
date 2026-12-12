# Dinner Elf Backend ("Sleigh the Menu")

FastAPI backend for the Sleigh the Menu frontend (repo root: `index.html`, `js/app.js`). It recreates the Dinner Elf bots (Chef Santa = old Event Manager, Communicator, Chef, Shopper) on the **xAI Grok Responses API** (`POST https://api.x.ai/v1/responses`, default model `grok-4.7`, client-side `function_call` / `function_call_output` items). The xAI key never leaves the server.

UI mapping: **left chat** = `chat` - **center menu card** = `menu` - **right "Dinner Elf HQ" feed** = `hq` - **status pill** = `status`.

## Run
```bash
cd backend
python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
# No key needed: scripted demo run
MOCK_LLM=1 uvicorn app.main:app --reload --port 8000
# Real Grok, secrets from the 1Password Environment x4hvze4kflto5e535y6q5wg7uu (plain env vars):
op run --environment x4hvze4kflto5e535y6q5wg7uu --env-file=.env.example -- uvicorn app.main:app --port 8000
# Fallback (vault secret references): op run --env-file=.env.op --env-file=.env.example -- uvicorn app.main:app --port 8000
pytest -q          # tests force mock mode, no network
# frontend (repo root, other terminal):
python3 -m http.server 4173      # open http://localhost:4173
```
Frontend -> backend URL: `window.SLEIGH_API_BASE` in `js/config.js` (default `http://localhost:8000`), or `?api=http://host:port` in the page URL. `?new` starts a fresh dinner (the dinner id is kept in localStorage).

Env: XAI_API_KEY and the connector keys (SENDGRID_API_KEY, SENDGRID_FROM_EMAIL for send_email; GMAIL_REFRESH_TOKEN + GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET, or a short-lived GMAIL_ACCESS_TOKEN, for Gmail) come from the 1Password Environment x4hvze4kflto5e535y6q5wg7uu as plain env-var names. Non-secret config lives in the committed .env.example: XAI_MODEL (default grok-4.7), XAI_BASE_URL, DB_PATH, CORS_ORIGINS (default http://localhost:4173,http://127.0.0.1:4173,http://localhost:5173,http://localhost:3000), MOCK_LLM, MOCK_DELAY (seconds between scripted steps, default 0.6). Only XAI_API_KEY is required to chat. Gmail: if the refresh token, client id and client secret are all set, the backend refreshes the access token itself (POST https://oauth2.googleapis.com/token, grant_type=refresh_token, cached until it expires); otherwise it uses GMAIL_ACCESS_TOKEN. read_guest_replies is read-only (scope gmail.readonly). Connector keys that are missing or still hold a placeholder (mock-...) make the tool return a "not configured" / "placeholder key" message to the bot instead of calling the service. .env.op (with op:// vault references) is kept only as a fallback.

## Frontend flow (what js/app.js does)
1. `POST /dinners` (or `GET /dinners/{id}` for the id saved in localStorage) -> render everything. Note `last_event_id`.
2. Open `EventSource("/dinners/{id}/events?after=<last_event_id>")`. On auto-reconnect the browser sends `Last-Event-ID`, which wins over `after`. Dedupe by message `id`.
3. `POST /dinners/{id}/messages` with the user text, at any time (the input is never locked during a run); everything arrives on the stream, including the user's own message echoed as `chat.message`. `run.state` / `done` only drive the 'working' hint.
4. On reload repeat from step 1; everything is persisted in SQLite.

## REST
Errors: `{"detail": "..."}` with 404 (unknown dinner/bot/session), 502 (legacy sessions only: model error).

### POST /dinners -> 201, GET /dinners/{id} -> 200
Fresh dinner (defaults match the old frontend: Holiday dinner, 6:30 PM, $85 table; seeded greeting and crew intro lines):
```json
{
  "id": "6d5a50e9a6aa",
  "created": "2026-12-12T22:32:02Z",
  "status": "Waiting on the wish list",
  "running": false,
  "menu": {
    "title": "Holiday dinner",
    "serve_time": "6:30 PM", "serve_time_24h": "18:30",
    "guests": [], "guest_count": 0,
    "courses": [
      {"course": "starter", "label": "Starter", "dish": null, "name": null, "minutes": null, "cost": null},
      {"course": "main",    "label": "Main",    "dish": null, "name": null, "minutes": null, "cost": null},
      {"course": "side",    "label": "Side",    "dish": null, "name": null, "minutes": null, "cost": null},
      {"course": "dessert", "label": "Dessert", "dish": null, "name": null, "minutes": null, "cost": null}
    ],
    "total": 0.0, "budget": 85.0, "remaining": 85.0, "over_budget": false, "is_empty": true
  },
  "chat": [
    {"id": "m1", "role": "assistant", "author": "Chef Santa", "text": "Tell me what you're wishing for. ...", "ts": "2026-12-12T22:32:02Z"}
  ],
  "hq": [
    {"id": "h1", "bot": "communicator", "bot_display": "Communicator", "text": "Once the guest list lands, ...", "ts": "2026-12-12T22:32:02Z"},
    {"id": "h2", "bot": "chef", "bot_display": "Chef", "text": "No guest list yet. ...", "ts": "2026-12-12T22:32:02Z"},
    {"id": "h3", "bot": "shopper", "bot_display": "Shopper", "text": "I'll build the cart when ...", "ts": "2026-12-12T22:32:02Z"}
  ],
  "cart": {"items": [], "total": 0.0},
  "last_event_id": 4
}
```
After the mock run (`chat`/`hq` abbreviated; `course` keys are lowercase, `name` is an alias of `dish`):
```json
{
  "status": "Menu set for 2 guests", "running": false,
  "menu": {
    "title": "Holiday dinner", "serve_time": "6:30 PM", "serve_time_24h": "18:30",
    "guests": ["Akshaj", "Datt"], "guest_count": 2,
    "courses": [
      {"course": "starter", "label": "Starter", "dish": "Citrus fennel salad",   "name": "Citrus fennel salad",   "minutes": 20, "cost": 4.62},
      {"course": "main",    "label": "Main",    "dish": "Chickpea tomato stew",  "name": "Chickpea tomato stew",  "minutes": 40, "cost": 7.21},
      {"course": "side",    "label": "Side",    "dish": "Cranberry rice pilaf",  "name": "Cranberry rice pilaf",  "minutes": 30, "cost": 4.34},
      {"course": "dessert", "label": "Dessert", "dish": "Olive oil citrus cake", "name": "Olive oil citrus cake", "minutes": 55, "cost": 4.27}
    ],
    "total": 20.44, "budget": 85.0, "remaining": 64.56, "over_budget": false, "is_empty": false
  },
  "chat": [{"id": "m3", "role": "assistant", "author": "Chef Santa", "text": "The menu is up. Citrus fennel salad, ... Shopper kept it to $20.44.", "ts": "..."}],
  "hq": [{"id": "h9", "bot": "chef", "bot_display": "Chef", "text": "Main: Chickpea tomato stew. It stays clear of every restriction in the inbox.", "ts": "..."}],
  "last_event_id": 70
}
```
A course with a `dish` but `cost: null` is not priced yet (the Shopper has not answered). Footer text the frontend builds: `"$20.44 · $64.56 still in the $85.00 table"` (or "over the" when `over_budget`). Timestamps are ISO-8601 UTC. `bot` is `communicator|chef|shopper|chef_santa`; `author` is `You` or `Chef Santa`.

### POST /dinners/{id}/messages -> 202
Request `{"content": "akshaj@x.com, datt@x.com. 6:30 PM, budget $85"}`
```json
{"dinner_id": "6d5a50e9a6aa", "message": {"id": "m2", "role": "user", "author": "You", "text": "...", "ts": "2026-12-12T22:32:03Z"}, "running": true}
```
Returns at once; the run continues in the background and reports on the SSE stream (the user message is also echoed there as `chat.message`). 
**You can post at any time; there is no 409.** If the team is already working, the response has `"queued": true`: Chef Santa answers right away with a short model call (current dinner state as context; its `chat.message` carries `"quick": true`) and the message is put in the dinner's inbox. The orchestrator reads the inbox between tool rounds (and again before it finishes), so the request is acted on and never dropped; anything left when a run ends starts a follow-up turn. `?wait=true` blocks until all background work for the dinner is finished (tests).

### GET /dinners/{id}/events -> text/event-stream
Default sends only **new** events. `?after=<id>` resumes after that event id (`after=0` replays everything); a `Last-Event-ID` header overrides `after`. `?follow=false` sends the backlog and closes. A `: ping` comment is sent every 15 s. Frame:
```
id: 17
event: hq.message
data: {"id": "h4", "bot": "chef", "bot_display": "Chef", "text": "Main: ...", "ts": "2026-12-12T22:32:03Z"}
```
| event | data | notes |
|---|---|---|
| `chat.token` | `{"text": "Wish "}` | streamed Chef Santa text; append to a live bubble. Not kept in the backlog |
| `chat.message` | `{"id":"m2","role":"user\|assistant","author":"You\|Chef Santa","text":"...","ts":"..."}` | complete message (user messages too); replaces the live bubble unless it has `"quick": true` (a mid-run Chef Santa reply, which must not replace the streaming bubble); dedupe by `id` |
| `hq.message` | `{"id":"h4","bot":"chef","bot_display":"Chef","text":"...","ts":"..."}` | append to the HQ feed |
| `menu.updated` | the full `menu` object | replace the whole menu card |
| `cart.updated` | the full `cart` object (see Cart below) | replace the whole cart panel; a `menu.updated` follows because totals follow the cart |
| `status.updated` | `{"text": "Menu set for 2 guests"}` | status pill. Texts: `Waiting on the wish list`, `Emailing A, B`, `Menu set for N guests` |
| `error` | `{"error": "NoApiKey: ..."}` | run failed; `done` still follows |
| `run.state` | `{"running": true}` or `false` | the team started/stopped working (also `running` in GET /dinners/{id}). Never disable the input on it |
| `done` | `{}` | all background work for the dinner is finished |

## Cart
The Shopper builds a grocery cart for the chosen menu using xAI web search and the tool `set_cart_item(course, item, quantity, price, store, url[, note])`. It never checks out; the host buys from the links.

`GET /dinners/{id}` returns it as `cart`, and the SSE event `cart.updated` carries the same object after every change:
```json
{
  "items": [
    {"id": "c1", "course": "starter", "item": "Fennel bulbs", "quantity": "2 bulbs", "price": 2.98,
     "store": "Walmart", "url": "https://www.walmart.com/search?q=fennel",
     "note": "Example price (mock mode). The link opens a retailer search page, not a verified product page."}
  ],
  "total": 2.98
}
```
- `price` is the estimated USD for that whole line (quantity included). `course` is `starter|main|side|dessert|other`. `store`, `url` and `note` may be null. `set_cart_item` updates in place when the course and item name already exist. `url` must be an http(s) URL.
- Budget math: `menu.total` is the cart total when the cart has items, otherwise the sum of course costs; `remaining` = `budget` - `total`. A course that has cart lines gets its `cost` from them. Every cart change also emits `menu.updated`.
- Mock mode (`MOCK_LLM=1`): 10 lines from Target and Walmart using retailer search URLs with example prices that add up to the scripted $20.44; each line carries `note` saying so.

## Bots and tools
Bots (`GET /bots`): `chef_santa` (old Event Manager; aliases `event_manager`, `hq`), `communicator`, `chef`, `shopper`. Prompts are the real Grok Bot prompts (`bots/prompts/*.json`) plus a short backend note.
Tools (`GET /tools`): `post_to_hq(text)` (auto-tags the caller), `set_course(course, dish?, minutes?, cost?)` (merges fields; sets status "Menu set for N guests" when all four dishes and guests exist), `set_menu_meta(title?, serve_time?, guests?, budget?)` (serve_time accepts "18:30", "6:30 PM", "7pm"), `set_status(text)`, `ask_bot(bot_id, question)` (a bot-to-bot ask posts "Asking X: ..." to HQ; if the callee did not post to HQ itself, its answer is posted as that bot), `set_cart_item`, `clear_cart` (Shopper), `read_guest_replies(query, max_results?)` (Communicator; Gmail messages.list/get, read-only), `send_email` (from-address = SENDGRID_FROM_EMAIL), plus the xAI built-in `{"type":"web_search"}` server tool for Chef and Shopper. The backend computes `total`, `remaining`, `over_budget`.

## Legacy generic sessions
`POST /sessions {"bot_id"}`, `GET /sessions/{id}`, `POST /sessions/{id}/messages[?stream=true]` chat with any single bot (no dinner state).

## Status / stubs
- Real-model path is written against the xAI Responses API docs and tested with a fake client only, **not against live xAI**. If streaming event names differ, fix `app/agent.py`.
- Gmail: read_guest_replies is only tested against a mocked Gmail API (no live Google credentials here). Sending is SendGrid only; nothing sends through Gmail.
- Instacart was dropped (its developer key access is approval-based); the cart comes from Grok web search instead. Real-run cart URLs and prices are whatever the model found, so they are only as good as the search: the Shopper prompt forbids inventing URLs, but the backend can only require an http(s) URL, not prove the page exists. Mock-mode cart links are retailer search pages with example prices. `send_email` is a real SendGrid call with a placeholder from-address. In mock mode guest replies are simulated (every guest "wrote back with no restrictions", dishes are scripted).
- No auth; single-user.

## Gmail (read_guest_replies)
Needs GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET (a Desktop-app OAuth client) and **GMAIL_REFRESH_TOKEN**. A plain GMAIL_ACCESS_TOKEN expires after about an hour, so without the refresh token reads start failing with HTTP 401.
Failures are explicit: the tool returns `{error, http_status, google_message, google_status}` to the bot and the Communicator posts a line to the HQ feed (e.g. "Gmail access expired (HTTP 401). Add GMAIL_REFRESH_TOKEN ..."); messages that cannot be read are listed under `failed`. On a 401 with the refresh flow set up, the token is refreshed once and the call retried. HTML-only emails are converted to text. `send_email` also reports SendGrid errors (e.g. an unverified sender) instead of just a status code.

Get the refresh token once (opens a browser; prints only instructions and the token). From `backend/`, Windows PowerShell or any shell:
```
pip install -r requirements.txt
op run --environment x4hvze4kflto5e535y6q5wg7uu -- python scripts/get_gmail_refresh_token.py
```
Sign in with the Gmail account that gets the guest replies, allow read-only access (scope gmail.readonly), then save the printed value as GMAIL_REFRESH_TOKEN in the 1Password Environment and restart the backend. The Google Cloud OAuth consent screen must list that account as a test user; apps in "Testing" mode have refresh tokens that expire after 7 days (publish the app or re-run the script).
