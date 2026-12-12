# Sleigh the Menu

The Dinner Elf plans a holiday dinner around allergies, budget, and questionable preferences.

The page has three parts:

- A chat with Chef Santa. Send the emails, a time, or a budget, and he sleighs the menu. Dinner, 6:30 PM, and the $85 table are the defaults until you say otherwise.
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

Tell Chef Santa who is coming, for example `Maya, Theo, Nana, Leo, Priya` or their email addresses. Add a time or a budget in the same message if you want. Then ask about the menu, the budget, or the inbox.

The Dinner Elf bot template is at [https://x.ai/bot/8xAri7avbTCcX1IVgpHeJ](https://x.ai/bot/8xAri7avbTCcX1IVgpHeJ).
