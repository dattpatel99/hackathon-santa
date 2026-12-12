# Sleigh the Menu

The Dinner Elf plans a holiday dinner around allergies, budget, and questionable preferences.

The page has three parts:

- A chat with Chef Santa. Send the emails and a time, and he sleighs the menu. Dinner and 6:30 PM are the defaults until you say otherwise. If a budget matters, say so in that chat.
- A crew conversation where Communicator, Chef, and Shopper email friends and build the menu.

Dietary notes come back as email replies. The menu card fills in one course at a time.

## Backend

The page now talks to a Python backend (FastAPI + xAI Grok) in [backend/](backend/README.md): chat, the Dinner Elf HQ feed, the menu card and the status pill all come from its API and SSE stream.

```bash
cd backend && python3 -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
MOCK_LLM=1 uvicorn app.main:app --port 8000                              # scripted demo, no key
op run --environment x4hvze4kflto5e535y6q5wg7uu --env-file=.env.example -- uvicorn app.main:app --port 8000   # real Grok, keys from the 1Password Environment
```

The frontend uses `http://localhost:8000` by default; change it in `js/config.js` or open the page with `?api=http://host:port`.

## Run

```bash
python3 -m http.server 4173
```

Open [http://localhost:4173](http://localhost:4173).

Tell Chef Santa who is coming, for example `Maya, Theo, Nana, Leo, Priya` or their email addresses. Add a time in the same message if you want. If a budget is required, tell Chef Santa in that chat. Then ask about the menu or the inbox. The cart total stays at the bottom of the cart.

The Dinner Elf bot template is at [https://x.ai/bot/8xAri7avbTCcX1IVgpHeJ](https://x.ai/bot/8xAri7avbTCcX1IVgpHeJ).
