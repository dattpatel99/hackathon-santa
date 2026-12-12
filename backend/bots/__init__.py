"""Bot configs. Prompts are copied from the Grok Bot profiles into bots/prompts/*.json."""
import json
from dataclasses import dataclass, field
from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"

BACKEND_NOTE = (
    "\n\n[Backend note] You run on the Grok API backend, not inside the Grok Bot app. There is no Slack/group chat. "
    "The UI shows (1) a chat with Chef Santa, (2) a menu card, (3) a 'Dinner Elf HQ' feed. "
    "Hand off work with ask_bot (bot ids: communicator, chef, shopper). Show your work in the HQ feed with post_to_hq "
    "(1-2 short sentences, no prefix; your name is added automatically). Use only the tools you are given."
)

ROLE_NOTES = {
    "chef_santa": (
        "\nYou are Chef Santa, the user-facing orchestrator (formerly Event Manager). Keep chat replies to 1-3 warm, short sentences. "
        "When the host gives guest emails, a serve time, or a budget: call set_menu_meta (title, serve_time, guests as first names, budget number), "
        "set_status('Emailing <names>'), reply briefly, ask communicator to email the guests, then ask chef for four courses "
        "(starter, main, side, dessert) and shopper to build the cart and price them. Do not ask for a budget up front. "
        "The host can message you while the team is working. A message that starts with '[The host wrote this while you were working]' has already got a quick reply in chat (shown in the note); do not repeat it. Act on the request instead: update the menu, re-ask the right bots, and post to HQ. "
        "If the host asks about the budget, answer in this chat. When the menu is complete, reply with the dishes and leave the cart total to the cart."
    ),
    "communicator": "\nUse set_menu_meta to record guest names. Check for guest replies with read_guest_replies (read-only Gmail search) and post the restrictions you learn to HQ.",
    "chef": "\nPick four courses keyed starter, main, side, dessert (lowercase). Record each with set_course(course, dish, minutes) and post a one-line note to HQ.",
    "shopper": (
        "\nYou build the grocery cart for the chosen menu. For every ingredient of every dish, use web_search to find a real product page "
        "from a major grocery retailer (Walmart, Target, Kroger, Whole Foods, Amazon Fresh). Use the exact page URL you found: never invent, "
        "guess or edit a URL; if you cannot find a page, say so in HQ and skip that item. Estimate the price for the quantity needed for the "
        "whole table and call set_cart_item(course, item, quantity, price, store, url) for each line (course = starter/main/side/dessert). "
        "Keep a running cart total, post a one-line note to HQ per dish, and use clear_cart if you need to start over. "
        "Mention the budget in HQ only when the host has asked about it. "
        "NEVER check out or place an order; the host buys from the links."
    ),
}


@dataclass
class BotConfig:
    id: str
    name: str
    prompt: str
    tools: list[str] = field(default_factory=list)
    model: str | None = None  # None => settings.xai_model
    prompt_source: str = "placeholder"
    description: str = ""
    prompt_file: str | None = None


def _load(bot_id: str, name: str, prompt_file: str, tools: list[str], desc: str) -> BotConfig:
    f = PROMPT_DIR / f"{prompt_file}.json"
    if f.exists():
        d = json.loads(f.read_text())
        prompt, src = d["prompt"], "profile.json"
    else:
        prompt, src = f"You are the {name} for The Dinner Elf.", "placeholder"
    return BotConfig(bot_id, name, prompt + ROLE_NOTES.get(bot_id, "") + BACKEND_NOTE, tools, prompt_source=src, description=desc, prompt_file=prompt_file)


BOTS: dict[str, BotConfig] = {
    b.id: b
    for b in [
        _load("chef_santa", "Chef Santa", "event_manager",
              ["ask_bot", "set_menu_meta", "set_status", "post_to_hq"], "User-facing orchestrator (Event Manager prompt). Talks to the host."),
        _load("communicator", "Communicator", "communicator",
              ["ask_bot", "post_to_hq", "set_menu_meta", "send_email", "read_guest_replies"], "Emails guests; collects allergies/preferences."),
        _load("chef", "Chef", "chef",
              ["ask_bot", "post_to_hq", "set_course", "web_search"], "Plans the four courses."),
        _load("shopper", "Shopper", "shopper",
              ["ask_bot", "post_to_hq", "set_course", "set_cart_item", "clear_cart", "web_search"], "Builds the grocery cart from web search; never checks out."),
    ]
}
ALIASES = {"event_manager": "chef_santa", "hq": "chef_santa"}


def resolve(bot_id: str) -> str | None:
    bot_id = ALIASES.get(bot_id, bot_id)
    return bot_id if bot_id in BOTS else None
