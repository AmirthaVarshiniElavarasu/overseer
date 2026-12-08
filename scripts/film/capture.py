"""Capture crisp UI stills for the launch film from a running Overseer app.

    python -m scripts.film.capture http://127.0.0.1:7799 admin admin123
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).parent / "shots"


def main(base: str, user: str, password: str) -> None:
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        page = p.chromium.launch().new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=2)
        page.goto(base)
        page.fill("#username", user)
        page.fill("#password", password)
        page.click("#login button[type=submit]")
        page.wait_for_selector("#app", state="visible")
        page.wait_for_timeout(1500)

        def tab(name, shot, scroll_to=None, clip=None):
            page.click(f"button[data-tab={name}]")
            page.wait_for_timeout(900)
            if scroll_to:
                page.evaluate("(s) => document.querySelector(s).scrollIntoView({block: 'start'})", scroll_to)
                page.evaluate("() => document.querySelector('.main').scrollBy(0, -24)")
                page.wait_for_timeout(400)
            target = page.locator(clip) if clip else page
            target.screenshot(path=str(OUT / f"{shot}.png"))

        tab("overview", "overview")
        tab("overview", "hero", clip=".site-board")
        tab("overview", "attention", clip=".attn-box")
        tab("overview", "clocks", scroll_to=".clocks-grid", clip=".clocks-grid")
        tab("overview", "xray", scroll_to=".xray-card", clip=".xray-card")
        tab("approvals", "permit", clip=".approval-card")
        tab("approvals", "approvals")
        tab("evidence", "evidence")
        tab("messages", "messages")
    print("\n".join(sorted(str(f.name) for f in OUT.glob("*.png"))))


if __name__ == "__main__":
    main(*sys.argv[1:4])
