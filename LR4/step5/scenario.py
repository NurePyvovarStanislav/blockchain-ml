"""E04 with the same Playwright actions, roles and claim boundary on both servers."""

import json
import threading
from contextlib import nullcontext
from unittest.mock import patch

from dapp import api
from oracle.decision import pack, require, sha
from playwright.sync_api import sync_playwright
from step8 import SUPPORT
from web3 import HTTPProvider, Web3

from step3 import scenario as ui
from step3.common import csv_save, fixture, from_ns, server

from . import OUT, REPEATS, order
from .central import DGT, UNIT, phase, proposal
from .service import Handler, central, roster


def watch(app, trace, stop, ready, errors):
    try:
        ready.set()
        while not stop.wait(3):
            with app.db.connect() as db:
                p = db.execute("SELECT * FROM proposal WHERE id=2").fetchone()
            if p and phase(p) == 2:
                trace.ml = app.db.analyze(2)
                return
    except Exception as exc:
        errors.append(exc)


def exercise(app, browser, trace, sql):
    app.post = trace.record_post(app.post)
    stop, ready, errors = threading.Event(), threading.Event(), []
    worker = threading.Thread(
        target=watch if sql else trace.watch,
        daemon=True,
        args=(app, trace, stop, ready, errors) if sql else (app.folder, stop, ready, errors),
    )
    if sql:
        trace.receipts = app.receipts
    with server(app, Handler if sql else api.Handler) as port:
        page = browser.new_page(viewport={"width": 1180, "height": 760})
        page.on("pageerror", lambda e: print("Browser error", type(e).__name__, flush=True))
        try:
            page.goto(f"http://127.0.0.1:{port}")
            worker.start()
            require(ready.wait(15) and not errors, "Cannot start watcher")
            bounds = ui.exercise(page, app, trace)
        finally:
            stop.set()
            if worker.ident:
                worker.join(15)
            page.close()
        require(not errors and not worker.is_alive(), "Watcher failed")
        return bounds


def evidence(accounts, data, report, choices):
    doc, obj = json.loads(data), json.loads(report)
    expected = {a["address"].lower(): i in SUPPORT for i, a in enumerate(accounts[2:], 1)}
    require(
        choices == expected and len(doc["voters"]) == 32 and len(obj["flags"]) == 10,
        "Wrong vote or flag set",
    )
    # Exclude chain-specific provenance and random salts from the paired input.
    return dict(
        input_sha256=sha(
            pack(
                [doc["history"], doc["voters"], choices, accounts[1]["address"], UNIT, doc["modelHash"]]
            )
        ),
        flags_sha256=sha(pack(obj["flags"])),
    )


def anvil_result(app, trace, rep, bounds):
    result, txs = ui.check(app, trace, rep, *bounds)
    p = app.dao.functions.getProposal(2).call()
    data, report = api.artifacts(
        app.folder, Web3.to_hex(p.analysis.dataHash), Web3.to_hex(p.analysis.reportHash)
    )
    adjustments = app.dao.events.VoteAdjusted().get_logs(
        from_block=txs[0]["block"], argument_filters={"id": 2}
    )
    applied = {ev.args.voter.lower(): Web3.to_hex(ev.args.groupId) for ev in adjustments}
    require(
        applied == {r["voter"]: r["groupId"] for r in json.loads(report)["flags"]},
        "Wrong applied marks",
    )
    votes = app.dao.events.VoteRevealed().get_logs(
        from_block=txs[0]["block"], argument_filters={"id": 2}
    )
    choices = {v.args.voter.lower(): v.args.support for v in votes}
    for tx in txs:
        tx.update(experiment="E10", condition="scenario")
    return dict(
        raw_for=result["raw_for"],
        raw_against=result["raw_against"],
        adjusted_for=result["adjusted_for"],
        adjusted_against=result["adjusted_against"],
        marks=result["marks"],
        quorum=p.quorum // DGT,
        state=result["state"],
        claims=result["claims"],
        claim_wei=result["claim_wei"],
        claimable_wei=result["claimable_wei"],
        transactions=len(txs),
        gas=sum(t["gasUsed"] for t in txs),
        ml_s=result["ml"],
        jumps=[result[k + "_jump_s"] for k in ["commit", "reveal", "timelock"]],
        **evidence(app.cfg["accounts"], data, report, choices),
    ), txs


def sql_result(app, trace, rep, bounds):
    with app.db.connect() as db:
        p = proposal(db, 2)
        choices = {
            u.lower(): bool(v)
            for u, v in db.execute(
                "SELECT user,support FROM ballot WHERE pid=2 AND support IS NOT NULL"
            )
        }
        funds = db.execute("SELECT funds FROM treasury").fetchone()[0]
        applied = dict(
            db.execute("SELECT lower(user),flag FROM ballot WHERE pid=2 AND flag IS NOT NULL")
        )
        marks = len(applied)
        ops = [
            dict(
                experiment="E10",
                repeat=rep,
                system="SQLite",
                condition="scenario",
                record=i,
                method=m,
                utc=t,
                status="OK",
                metric="committed",
                unit="record",
                value=1,
            )
            for i, m, t in db.execute("SELECT id,method,stamp FROM receipt WHERE pid=2 ORDER BY id")
        ]
    data, report = app.db.artifacts(2)
    require(
        applied == {r["voter"]: r["groupId"] for r in json.loads(report)["flags"]}, "Wrong SQL marks"
    )
    require(
        phase(p) == 6
        and funds + p["paid"] == DGT
        and len(ops) == len(app.receipts) == 68
        and app.receipts[bounds[-1]] == "claim"
        and len(app.db.jumps) == 3,
        "Wrong SQLite settlement",
    )
    return dict(
        raw_for=p["raw_yes"],
        raw_against=p["raw_no"],
        adjusted_for=p["yes"],
        adjusted_against=p["no"],
        marks=marks,
        quorum=p["quorum"],
        state="Executed",
        claims=sum(r["method"] == "claim" for r in ops),
        claim_wei=p["paid"],
        claimable_wei=p["reserved"],
        transactions=0,
        gas=0,
        ml_s=trace.ml,
        jumps=app.db.jumps,
        **evidence(app.cfg["accounts"], data, report, choices),
    ), ops


def run(browser_path=None):
    rows, txs, ops = [], [], []
    inputs = None
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=browser_path)
        for rep in REPEATS:
            for position, system in enumerate(order(rep), 1):
                print(f"E10 | pair {rep}/5 | {system} | UI 32", flush=True)
                sql = system == "SQLite"
                trace = ui.Trace()
                hook = (
                    nullcontext()
                    if sql
                    else patch.object(
                        HTTPProvider, "make_request", trace.wrap_rpc(HTTPProvider.make_request)
                    )
                )
                with hook, central(inputs) if sql else fixture() as app:
                    if not sql:
                        if inputs is None:
                            inputs = roster(app)
                        require(roster(app) == inputs, "Roster changed")
                    bounds = exercise(app, browser, trace, sql)
                    start, end, _ = bounds
                    if sql:
                        result, events = sql_result(app, trace, rep, bounds)
                        ops.extend(events)
                        csv_save(OUT / "sql_receipts.csv", ops)
                    else:
                        result, events = anvil_result(app, trace, rep, bounds)
                        txs.extend(events)
                        csv_save(OUT / "transactions.csv", txs)
                    jumps = result.pop("jumps")
                    advance = ui.partition(start, end, trace.spans)["advance"]
                    wall = (end - start) / 1e9
                    rows.append(
                        dict(
                            experiment="E10",
                            condition="scenario",
                            repeat=rep,
                            system=system,
                            position=position,
                            utc=from_ns(start, trace.anchor),
                            end_utc=from_ns(end, trace.anchor),
                            metric="wall",
                            unit="s",
                            status="OK",
                            value=wall,
                            technical_s=wall - advance,
                            advance_s=advance,
                            wait_real_s=0,
                            commit_jump_s=jumps[0],
                            reveal_jump_s=jumps[1],
                            timelock_jump_s=jumps[2],
                            **result,
                        )
                    )
                    csv_save(OUT / "scenario.csv", rows)
                    print(
                        f"{system} | {wall:.3f} s | {result['adjusted_for']}:{result['adjusted_against']} | gas {result['gas']}",
                        flush=True,
                    )
            for k in (
                "input_sha256",
                "flags_sha256",
                "raw_for",
                "raw_against",
                "adjusted_for",
                "adjusted_against",
                "quorum",
                "claim_wei",
                "claimable_wei",
            ):
                require(rows[-1][k] == rows[-2][k], f"Pair mismatch: {k}")
        browser.close()
        return browser.version
