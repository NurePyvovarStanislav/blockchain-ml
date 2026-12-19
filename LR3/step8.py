"""Exercise the unmodified dApp in Chromium on an isolated local Anvil only."""

import argparse
import csv
import json
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import expect, sync_playwright
from web3 import Web3

from dapp.__main__ import sandbox
from dapp.api import serve
from oracle import chain
from oracle.decision import ROOT, require, sha, version

# A separate voting fixture, never used for training or for choosing flags.
SUPPORT = {1, 3, 4, 5, 6}
DGT = 10**18


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def exercise(page, app, out):
    """All actions use visible controls. Only independent evidence checks read Web3."""
    screens = out / "screens"
    screens.mkdir()
    hashes = {}

    def shot(name):
        page.screenshot(path=screens / (name + ".png"), full_page=True, animations="disabled")

    def wallet(index):
        page.click("#wallet")
        page.select_option("#local", str(index))
        page.click("#connect")
        expect(
            page.locator("#page .mono").filter(has_text=app.cfg["accounts"][index]["address"])
        ).to_be_visible()

    def act(name, capture=None):
        page.click(f'[data-act="{name}"]')
        page.wait_for_selector("#wallet:enabled")
        require(not page.is_visible("#alert"), page.inner_text("#alert"))
        if capture:
            shot(capture)
        if name != "advance":
            key = capture or name
            hashes[key] = page.locator("#notice a").get_attribute("data-tx")

    page.wait_for_selector("#voter")
    require(len(page.locator("#voter option").all()) == 32, "Initial vote incomplete")
    wallet(0)
    shot("00_author")
    act("propose", "01_propose")
    expect(page.locator("#proposal")).to_have_value("2")
    print("PROPOSAL 2 |", hashes["01_propose"], flush=True)

    for phase in ("commit", "reveal"):
        for n in range(1, 33):
            wallet(n + 1)
            name = "reveal" if phase == "reveal" else ("yes" if n in SUPPORT else "no")
            act(name, f"{phase}_{n:02d}")
        print(phase.upper(), "| 32/32", flush=True)
        act("advance")
    page.wait_for_selector('[data-act="finalize"]', timeout=90000)
    shot("02_complete")
    page.click("#bell")
    shot("03_events")
    page.click("#close")
    page.click("nav [data-tab=model]")
    page.wait_for_selector("#voter")
    expect(page.locator("#voter option")).to_have_count(32)
    shot("04_model")
    page.click("nav [data-tab=vote]")
    act("finalize", "05_finalize")
    act("advance", "06_timelock")
    act("execute", "07_execute")
    wallet(1)
    shot("08_reserved")
    act("claim", "09_claim")
    page.click("nav [data-tab=audit]")
    expect(page.locator("tbody tr")).to_have_count(2)
    page.click("#verify")
    expect(page.locator("#verified .val")).to_have_count(3)
    shot("10_audit")
    for kind in ("model", "input", "report"):
        with page.expect_download() as ev:
            page.click(f'a[download="p2-{kind}.json"]')
        ev.value.save_as(out / (kind + ".json"))

    # Change one byte of the local copy, leaving the on-chain analysis untouched.
    before = app.w.eth.block_number
    report = (out / "report.json").read_bytes()
    altered = report.replace(b'"threshold":0.5', b'"threshold":0.9', 1)
    require(
        sum(a != b for a, b in zip(report, altered, strict=True)) == 1, "Expected one altered byte"
    )
    (out / "changed.json").write_bytes(altered)
    page.click("details:has(#kind) summary")
    page.select_option("#kind", "report")
    for name, result, image in [
        ("changed", "fail", "11_rejected"),
        ("report", "val", "12_original"),
    ]:
        page.set_input_files("#file", out / (name + ".json"))
        page.click("#verifyLocal")
        page.wait_for_selector("#verified ." + result)
        text = page.inner_text("#verified")
        require(
            sha((out / (name + ".json")).read_bytes()) in text and sha(report) in text,
            "Unexpected browser verification",
        )
        shot(image)
    require(app.w.eth.block_number == before, "File verification wrote a block")
    print("FILE | one changed byte rejected | original accepted | no new block", flush=True)
    return hashes


def evidence(page, app, out, hashes):
    """Verify the browser observations against receipts and export each UI receipt."""
    w, dao = app.w, app.dao
    treasury = chain.contract(w, "Treasury", app.cfg["treasury"])
    p = dao.functions.getProposal(2).call()
    a = p.analysis
    require(
        p.revealedCount == 32 and a.completed and a.rollingHash == a.marksHash, "Incomplete vote"
    )
    require(
        (p.rawFor, p.rawAgainst, p.adjustedFor, p.adjustedAgainst)
        == tuple(n * DGT for n in (464, 536, 452, 428)),
        "Unexpected DGT totals",
    )
    require(
        dao.functions.state(2).call() == 6
        and treasury.functions.claimable(p.recipient).call() == 0,
        "Not executed or payment outstanding",
    )
    for kind, digest in [
        ("model", app.registry.functions.modelHash(p.modelVersion).call()),
        ("input", a.dataHash),
        ("report", a.reportHash),
    ]:
        require(sha((out / (kind + ".json")).read_bytes()) == Web3.to_hex(digest), "Hash mismatch")
    require(Web3.to_hex(p.modelVersion) == version.VERSION_ID, "Unexpected model")
    types = [
        "ProposalCreated",
        "VoteCommitted",
        "VoteRevealed",
        "AnalysisStarted",
        "VoteAdjusted",
        "AnalysisCompleted",
        "ProposalFinalized",
        "ProposalExecuted",
    ]
    events = []
    for name in types + ["PaymentReserved", "PaymentClaimed"]:
        contract = dao if name in types else treasury
        for e in getattr(contract.events, name)().get_logs(from_block=app.cfg["startBlock"]):
            if e.args.get("id", e.args.get("proposalId")) != 2 and name != "PaymentClaimed":
                continue
            args = {
                k: Web3.to_hex(v) if isinstance(v, bytes) else str(v) if type(v) == int else v
                for k, v in e.args.items()
            }
            events.append(
                {
                    "event": name,
                    "block": e.blockNumber,
                    "index": e.logIndex,
                    "hash": Web3.to_hex(e.transactionHash),
                    "args": args,
                }
            )
    events.sort(key=lambda e: (e["block"], e["index"]))
    save(out / "events.json", events)
    by_hash = {}
    for e in events:
        by_hash.setdefault(e["hash"], []).append(e)
    require(
        len(by_hash) == 72
        and len(set(hashes.values())) == 68
        and set(hashes.values()) <= set(by_hash),
        "Missing transaction or duplicate UI action",
    )
    marks = [e["args"] for e in events if e["event"] == "VoteAdjusted"]
    require(
        len({m["voter"] for m in marks}) == len(marks) == a.appliedCount == 10
        and sum(m["support"] for m in marks) == 1
        and all(int(m["oldWeight"]) == 16 * DGT and int(m["newWeight"]) == 4 * DGT for m in marks),
        "Unexpected vote corrections",
    )
    claims = [e for e in events if e["event"] == "PaymentClaimed"]
    require(
        len(claims) == 1
        and claims[0]["args"]["recipient"] == p.recipient
        and int(claims[0]["args"]["amount"]) == p.amount == 10**16,
        "Incorrect payment",
    )
    receipts = out / "receipts"
    receipts.mkdir()
    rows = []
    for i, (h, items) in enumerate(by_hash.items(), 1):
        r = w.eth.get_transaction_receipt(h)
        require(r.status == 1 and r.blockNumber == items[0]["block"], "Receipt mismatch")
        name = items[0]["event"]
        file = f"{i:02d}_{name}.png"
        page.click("#bell")
        page.locator(f'dialog [data-tx="{h}"]').first.click()
        expect(page.locator("#body h2")).to_have_text("Транзакція в Anvil")
        require(
            h in page.inner_text("#body") and "Підтверджено" in page.inner_text("#body"),
            "Wrong UI receipt",
        )
        page.locator("dialog").screenshot(path=receipts / file)
        page.click("#close")
        rows.append(
            {
                "block": r.blockNumber,
                "event": name,
                "tx": h,
                "sender": r["from"],
                "to": r.to,
                "gas": r.gasUsed,
                "status": r.status,
                "image": "receipts/" + file,
            }
        )
    with (out / "transactions.csv").open("w", encoding="utf-8-sig", newline="") as f:
        table = csv.DictWriter(f, fieldnames=list(rows[0]))
        table.writeheader()
        table.writerows(rows)
    save(
        out / "summary.json",
        {
            "chain": 31337,
            "dao": dao.address,
            "proposal": 2,
            "version": version.VERSION,
            "support": sorted(SUPPORT),
            "voters": 32,
            "raw": [464, 536],
            "adjusted": [452, 428],
            "marked": a.appliedCount,
            "state": "Executed",
            "claimWei": str(p.amount),
            "transactions": len(rows),
            "gas": sum(x["gas"] for x in rows),
            "files": {
                k: sha((out / (k + ".json")).read_bytes())
                for k in ["input", "model", "report", "changed"]
            },
            "actions": hashes,
        },
    )
    print("DAO | 464:536 -> 452:428 | Executed | claimed 0.01 ETH")
    print("PASS | step 8 | 72/72 receipts | 3 hashes | changed copy rejected")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--headed", action="store_true", help="Show Chromium")
    parser.add_argument("--browser-path", help="Optional path to installed Chromium")
    args = parser.parse_args()
    root = ROOT / "runtime" / "step8"
    root.mkdir(parents=True, exist_ok=True)
    out = Path(tempfile.mkdtemp(dir=root, prefix="run-"))
    print("RUN |", out.relative_to(ROOT), flush=True)
    with sync_playwright() as pw, sandbox() as app, serve(app, 0) as http:
        threading.Thread(target=http.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(headless=not args.headed, executable_path=args.browser_path)
        try:
            page = browser.new_page(viewport={"width": 1180, "height": 760})
            page.set_default_timeout(20000)
            page.goto(f"http://127.0.0.1:{http.server_port}")
            actions = exercise(page, app, out)
            evidence(page, app, out, actions)
        finally:
            browser.close()
            http.shutdown()


if __name__ == "__main__":
    main()
