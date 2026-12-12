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

Env: XAI_API_KEY and the connector keys GMAIL_ACCESS_TOKEN, SENDGRID_API_KEY, SEARCH_PRODUCTS_API_KEY, INSTACART_API_KEY come from the 1Password Environment x4hvze4kflto5e535y6q5wg7uu as plain env-var names. Non-secret config lives in the committed .env.example: XAI_MODEL (default grok-4.7), XAI_BASE_URL, DB_PATH, CORS_ORIGINS (default http://localhost:4173,http://127.0.0.1:4173,http://localhost:5173,http://localhost:3000), MOCK_LLM, MOCK_DELAY (seconds between scripted steps, default 0.6). Only XAI_API_KEY is required to chat. Connector keys that are missing or still hold a placeholder (mock-...) make the tool return a "not configured" / "placeholder key" message to the bot instead of calling the service. .env.op (with op:// vault references) is kept only as a fallback.

## Frontend flow (what js/app.js does)
1. `POST /dinners` (or `GET /dinners/{id}` for the id saved in localStorage) -> render everything. Note `last_event_id`.
2. Open `EventSource("/dinners/{id}/events?after=<last_event_id>")`. On auto-reconnect the browser sends `Last-Event-ID`, which wins over `after`. Dedupe by message `id`.
3. `POST /dinners/{id}/messages` with the user text; updates arrive on the stream; `done` unlocks the input.
4. On reload repeat from step 1; everything is persisted in SQLite.

## REST
Errors: `{"detail": "..."}` with 404 (unknown dinner/bot/session), 409 (a run is already in progress), 502 (legacy sessions only: model error).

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
Returns at once; the run continues in the background and reports on the SSE stream (the user message is also echoed there as `chat.message`). `409` if a run is in progress. `?wait=true` blocks until the run finishes (tests).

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
| `chat.message` | `{"id":"m2","role":"user\|assistant","author":"You\|Chef Santa","text":"...","ts":"..."}` | complete message (user messages too); replaces the live bubble; dedupe by `id` |
| `hq.message` | `{"id":"h4","bot":"chef","bot_display":"Chef","text":"...","ts":"..."}` | append to the HQ feed |
| `menu.updated` | the full `menu` object | replace the whole menu card |
| `status.updated` | `{"text": "Menu set for 2 guests"}` | status pill. Texts: `Waiting on the wish list`, `Emailing A, B`, `Menu set for N guests` |
| `error` | `{"error": "NoApiKey: ..."}` | run failed; `done` still follows |
| `done` | `{}` | the turn is finished; unlock the input |

## Bots and tools
Bots (`GET /bots`): `chef_santa` (old Event Manager; aliases `event_manager`, `hq`), `communicator`, `chef`, `shopper`. Prompts are the real Grok Bot prompts (`bots/prompts/*.json`) plus a short backend note.
Tools (`GET /tools`): `post_to_hq(text)` (auto-tags the caller), `set_course(course, dish?, minutes?, cost?)` (merges fields; sets status "Menu set for N guests" when all four dishes and guests exist), `set_menu_meta(title?, serve_time?, guests?, budget?)` (serve_time accepts "18:30", "6:30 PM", "7pm"), `set_status(text)`, `ask_bot(bot_id, question)` (a bot-to-bot ask posts "Asking X: ..." to HQ; if the callee did not post to HQ itself, its answer is posted as that bot), `send_email`, `search_products`, `add_to_cart`, plus xAI server-side `web_search` for Chef. The backend computes `total`, `remaining`, `over_budget`.

## Legacy generic sessions
`POST /sessions {"bot_id"}`, `GET /sessions/{id}`, `POST /sessions/{id}/messages[?stream=true]` chat with any single bot (no dinner state).

## Status / stubs
- Real-model path is written against the xAI Responses API docs and tested with a fake client only, **not against live xAI**. If streaming event names differ, fix `app/agent.py`.
- `search_products` / `add_to_cart` are stubs (Instacart Developer Platform suggested). `send_email` is a real SendGrid call with a placeholder from-address. Gmail OAuth is not implemented, so the Communicator cannot read real guest replies yet (mock mode simulates them: every guest "wrote back with no restrictions", dishes are scripted).
- No auth; single-user.
