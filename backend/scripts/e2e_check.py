#!/usr/bin/env python3
"""End-to-end check for Sleigh the Menu: backend (MOCK_LLM=1) + static frontend + headless Chromium.

Usage (from backend/, venv active):
    python -m playwright install chromium   # once
    python scripts/e2e_check.py [--shots /workspace/verify] [--no-start]

By default it starts the backend on :8000 (MOCK_LLM=1, temp DB) and the frontend on :4173,
runs the loop, reloads, prints PASS/FAIL per assertion and exits non-zero on any failure.
With --no-start it uses servers that are already running.
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

BACKEND = Path(__file__).resolve().parent.parent
FRONTEND = BACKEND.parent
DISHES = ["Citrus fennel salad", "Chickpea tomato stew", "Cranberry rice pilaf", "Olive oil citrus cake"]
IGNORED_CONSOLE = ("fonts.googleapis.com", "fonts.gstatic.com", "favicon.ico")

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = ""):
    results.append((name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  -- {detail}" if detail else ""), flush=True)


def up(url: str) -> bool:
    try:
        urllib.request.urlopen(url, timeout=2)
        return True
    except Exception:
        return False


def wait_for(url: str, secs: float = 20):
    end = time.time() + secs
    while time.time() < end:
        if up(url):
            return True
        time.sleep(0.3)
    return False


def start_servers():
    procs = []
    if not up("http://localhost:8000/health"):
        env = {**os.environ, "MOCK_LLM": "1", "DB_PATH": os.path.join(tempfile.mkdtemp(), "e2e.db")}
        procs.append(subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", "8000"], cwd=BACKEND, env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    if not up("http://localhost:4173/"):
        procs.append(subprocess.Popen([sys.executable, "-m", "http.server", "4173"], cwd=FRONTEND,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    return procs


def snapshot(page) -> dict:
    return page.evaluate("""() => ({
      chat: [...document.querySelectorAll('#manager-thread li')].map(li => ({who: li.querySelector('strong')?.textContent, text: li.querySelector('span')?.textContent})),
      hq: [...document.querySelectorAll('#crew-thread li')].map(li => ({who: li.querySelector('strong')?.textContent, text: li.querySelector('span')?.textContent})),
      courses: [...document.querySelectorAll('#courses li')].map(li => ({key: li.dataset.course, dish: li.querySelector('strong')?.textContent, note: li.querySelector('em')?.textContent, cls: li.className})),
      title: document.getElementById('menu-title').textContent,
      when: document.getElementById('menu-when').textContent,
      guests: document.getElementById('menu-guests').textContent,
      foot: document.getElementById('menu-foot').textContent,
      status: document.getElementById('status-line').textContent,
    })""")


def check_final(label: str, s: dict):
    santa = [c for c in s["chat"] if c["who"] == "Chef Santa"]
    check(f"{label}: Chef Santa replies appear in left chat",
          any("Wish received" in (c["text"] or "") for c in santa) and any("The menu is up" in (c["text"] or "") for c in santa),
          f"{len(santa)} Chef Santa bubbles")
    for bot in ("Communicator", "Chef", "Shopper"):
        n = sum(1 for h in s["hq"] if h["who"] == bot and not h["text"].startswith(("Once the guest list", "No guest list", "I'll build the cart")))
        check(f"{label}: HQ feed has {bot} entries", n > 0, f"{n} posts")
    got = [c["dish"] for c in s["courses"]]
    check(f"{label}: menu card shows the 4 courses", got == DISHES, " | ".join(got))
    foot = s["foot"]
    check(f"{label}: footer shows $20.44, $64.56 left of $85.00", "$20.44" in foot and "$64.56" in foot and "$85.00" in foot, repr(foot))
    check(f"{label}: status pill reads 'Menu set for 2 guests'", s["status"] == "Menu set for 2 guests", repr(s["status"]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", default="/workspace/verify")
    ap.add_argument("--no-start", action="store_true")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    shots = Path(args.shots)
    shots.mkdir(parents=True, exist_ok=True)
    procs = [] if args.no_start else start_servers()
    try:
        if not (wait_for("http://localhost:8000/health") and wait_for("http://localhost:4173/")):
            print("servers did not start")
            return 2
        health = urllib.request.urlopen("http://localhost:8000/health").read().decode()
        print("backend /health:", health)
        check("backend running in MOCK_LLM mode", '"mock_llm":true' in health.replace(" ", ""), health)

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=not args.headed)
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            errors: list[str] = []
            net_failed: list[str] = []
            console_all: list[str] = []

            def on_console(msg):
                console_all.append(f"{msg.type}: {msg.text}")
                if msg.type == "error" and not any(x in msg.text + (msg.location or {}).get("url", "") for x in IGNORED_CONSOLE):
                    errors.append(f"console: {msg.text}")

            page.on("console", on_console)
            page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
            page.on("requestfailed", lambda r: net_failed.append(f"{r.url} {r.failure}"))

            page.goto("http://localhost:4173/?new")
            page.wait_for_function("!document.getElementById('manager-input').disabled", timeout=10000)
            before = snapshot(page)
            page.screenshot(path=str(shots / "before.png"), full_page=True)
            check("before: menu is blank", before["title"] == "The menu is blank", repr(before["title"]))

            page.fill("#manager-input", "akshaj@gmail.com, datt@gmail.com")
            page.click("#manager-form button[type=submit]")
            page.wait_for_function("document.getElementById('status-line').textContent === 'Menu set for 2 guests'", timeout=60000)
            page.wait_for_function("!document.getElementById('manager-input').disabled", timeout=10000)
            time.sleep(0.5)
            after = snapshot(page)
            page.screenshot(path=str(shots / "after.png"), full_page=True)
            check_final("after", after)
            dinner_id = page.evaluate("localStorage.getItem('sleigh.dinnerId')")
            check("page stores the dinner id", bool(dinner_id), str(dinner_id))

            page.goto("http://localhost:4173/")
            page.wait_for_function("!document.getElementById('manager-input').disabled", timeout=10000)
            time.sleep(0.5)
            reloaded = snapshot(page)
            page.screenshot(path=str(shots / "reloaded.png"), full_page=True)
            check("reload: same dinner id", page.evaluate("localStorage.getItem('sleigh.dinnerId')") == dinner_id)
            for key in ("chat", "hq", "courses", "foot", "status", "title", "when", "guests"):
                check(f"reload: {key} rebuilt identically", reloaded[key] == after[key],
                      "" if reloaded[key] == after[key] else f"{reloaded[key]!r} != {after[key]!r}")
            check_final("reload", reloaded)
            print("all console messages:", console_all)
            print("failed requests (network, e.g. SSE closed on reload):", net_failed)
            check("no console errors", not errors, "; ".join(errors[:5]))
            browser.close()
    finally:
        for pr in procs:
            pr.terminate()
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
