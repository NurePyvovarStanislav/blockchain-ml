"""Prepare proposal 2 on a fresh local Anvil. Leave Chromium open for the presenter."""

import argparse
import sys
import threading

from playwright.sync_api import expect, sync_playwright

from . import ROOT

sys.path.insert(0, str(ROOT.parent / "LR3"))
from dapp.__main__ import sandbox
from dapp.api import serve


def prepare(page, app, check):
    def wallet(i):
        page.click("#wallet")
        page.select_option("#local", str(i))
        page.click("#connect")
        expect(
            page.locator("#page .mono").filter(
                has_text=app.cfg["accounts"][i]["address"]
            )
        ).to_be_visible(timeout=15000)

    def act(a):
        page.click(f'[data-act="{a}"]')
        page.wait_for_selector("#wallet:enabled")
        if page.is_visible("#alert"):
            raise RuntimeError(page.inner_text("#alert"))

    page.wait_for_selector("#voter")
    expect(page.locator("#voter option")).to_have_count(32)
    wallet(0)
    act("propose")
    expect(page.locator("#proposal")).to_have_value("2")
    for phase in ["commit", "reveal"]:
        for i in range(1, 33):
            wallet(i + 1)
            act(
                ("yes" if i in {1, 3, 4, 5, 6} else "no")
                if phase == "commit"
                else "reveal"
            )
        print(phase, "32/32", flush=True)
        act("advance")
    page.wait_for_selector('[data-act="finalize"]', timeout=150000)
    p = app.dao.functions.getProposal(2).call()
    if p.revealedCount != 32 or (
        p.rawFor,
        p.rawAgainst,
        p.adjustedFor,
        p.adjustedAgainst,
    ) != tuple(v * 10**18 for v in (464, 536, 452, 428)):
        raise ValueError("Unexpected vote")
    page.click('nav [data-tab="model"]')
    page.wait_for_selector("#voter")
    print(
        "READY | proposal 2 | 464/536 -> 452/428 | leave this terminal open", flush=True
    )
    if not check:
        page.wait_for_event("close", timeout=0)
        return
    page.click('nav [data-tab="audit"]')
    page.click("#verify")
    expect(page.locator("#verified .val")).to_have_count(3)
    page.click('nav [data-tab="vote"]')
    for a in ("finalize", "advance", "execute"):
        act(a)
    wallet(1)
    act("claim")
    expect(page.locator('[data-act="claim"]')).to_have_count(0)
    if app.dao.functions.state(2).call() != 6:
        raise ValueError("Not executed")
    print("PASS | 3 hashes | Executed | claim", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Rehearse automatically without opening a window",
    )
    parser.add_argument("--browser-path")
    args = parser.parse_args()
    with sandbox() as app, serve(app, 0) as http, sync_playwright() as pw:
        thread = threading.Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            browser = pw.chromium.launch(
                headless=args.check, executable_path=args.browser_path
            )
            page = browser.new_page(viewport={"width": 1280, "height": 760})
            page.goto(f"http://127.0.0.1:{http.server_port}")
            prepare(page, app, args.check)
            browser.close()
        finally:
            http.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
