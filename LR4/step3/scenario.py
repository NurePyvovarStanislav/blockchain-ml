"""E04. Real browser and watcher. Only elapsed intervals inside the UI scenario count."""

import os
import threading
import time
from collections import Counter, defaultdict
from contextlib import closing, ExitStack
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
from web3 import Web3, HTTPProvider

from step8 import SUPPORT, DGT
from dapp import api
from oracle import worker, chain, store
from oracle.decision import require, version
from . import OUTPUT
from .common import clock, fixture, server, from_ns, csv_save, environment

PARTS = ("advance", "ml", "storage", "oracle_rpc", "oracle", "rpc", "api", "poll", "ui")


def partition(start, end, spans):
    # Sweep line. Nested and concurrent requests may occupy the same time only once.
    events = defaultdict(list)
    for k, a, b in [*spans, ("ui", start, end)]:
        a, b = max(a, start), min(b, end)
        if b > a:
            events[a].append((k, 1))
            events[b].append((k, -1))
    last, active, total = start, Counter(), Counter()
    for t in sorted(events):
        if t > last:
            owner = next(k for k in PARTS if active[k])
            total[owner] += t - last
        for k, n in events[t]:
            active[k] += n
        last = t
    require(sum(total.values()) == end - start, "Elapsed time mismatch")
    return {k: total[k] / 1e9 for k in PARTS}


def measured(fn, kind, spans):
    def call(*args, **kw):
        a = clock()
        try:
            return fn(*args, **kw)
        finally:
            spans.append((kind, a, clock()))

    return call


class Trace:
    def __init__(self):
        self.spans, self.targets, self.sent, self.receipts = [], [], {}, {}
        self.anchor = time.time() - clock() / 1e9
        self.worker = threading.local()
        self.live = False

    def wrap_rpc(self, original):
        def rpc(provider, method, params):
            a = clock()
            result = original(provider, method, params)
            b = clock()
            if self.live:
                oracle = getattr(self.worker, "active", None)
                if oracle is not None:
                    oracle.append(("oracle_rpc", a, b))
                else:
                    self.spans.append(("rpc", a, b))
                val = result.get("result")
                if method in ("eth_sendTransaction", "eth_sendRawTransaction") and val:
                    self.sent[val] = a
                if (
                    method == "eth_getTransactionReceipt"
                    and val
                    and int(val["status"], 16) == 1
                ):
                    self.receipts.setdefault(val["transactionHash"], b)
            return result

        return rpc

    def record_post(self, fn):
        def post(path, obj):
            a = clock()
            ret = fn(path, obj)
            if path == "/api/advance":
                self.targets.append(ret["timestamp"])
                self.spans.append(("advance", a, clock()))
            return ret

        return post

    def watch(self, folder, stop, ready, errors):
        try:
            with closing(store.connect(folder)) as db, ExitStack() as stack:
                with patch.dict(os.environ):
                    job = worker.Worker(folder, db)
                for module, name, kind in [
                    (worker, "decide", "ml"),
                    (store, "load", "storage"),
                    (store, "save", "storage"),
                    (store, "progress", "storage"),
                    (store, "log", "storage"),
                ]:
                    stack.enter_context(
                        patch.object(
                            module,
                            name,
                            measured(getattr(module, name), kind, self.spans),
                        )
                    )
                process = job.process

                def tracked(*args, **kw):
                    a = clock()
                    self.worker.active = []
                    if process(*args, **kw):
                        self.spans.extend(self.worker.active)
                        self.spans.append(("oracle", a, clock()))
                        return True
                    return False

                job.process = tracked

                # Same three-second poll interval. Permit cleanup on a browser error.
                class Wait:
                    @staticmethod
                    def sleep(seconds):
                        if stop.wait(seconds):
                            raise InterruptedError()

                stack.enter_context(patch.object(worker, "time", Wait))
                self.worker.active = []
                ready.set()
                job.run(True, pid=2)
        except Exception as err:
            errors.append(err)
            ready.set()


def exercise(page, app, trace):
    def wallet(index):
        page.click("#wallet")
        page.select_option("#local", str(index))
        page.click("#connect")
        expect(
            page.locator("#page .mono").filter(
                has_text=app.cfg["accounts"][index]["address"]
            )
        ).to_be_visible()

    def act(action):
        page.click(f'[data-act="{action}"]')
        page.wait_for_selector("#wallet:enabled")
        require(not page.is_visible("#alert"), "UI rejected " + action)

    page.wait_for_selector("#voter")
    expect(page.locator("#voter option")).to_have_count(32)
    wallet(0)
    trace.live = True
    start = clock()
    act("propose")
    expect(page.locator("#proposal")).to_have_value("2")
    for phase in ("commit", "reveal"):
        for n in range(1, 33):
            wallet(n + 1)
            act("reveal" if phase == "reveal" else ("yes" if n in SUPPORT else "no"))
        print("UI", phase, 32, flush=True)
        act("advance")
    a = clock()
    page.wait_for_selector('[data-act="finalize"]', timeout=90000)
    trace.spans.append(("poll", a, clock()))
    act("finalize")
    act("advance")
    act("execute")
    wallet(1)
    done = {}

    def finished(request):
        if request.url.endswith("/api/rpc") and request.method == "POST":
            obj = request.post_data_json
            if (
                obj["method"] == "eth_getTransactionReceipt"
                and obj["params"][0] in trace.receipts
            ):
                done[obj["params"][0]] = clock()

    page.on("requestfinished", finished)
    act("claim")
    tx = page.locator("#notice a").get_attribute("data-tx")
    trace.live = False
    require(tx in done, "Missing browser claim receipt")
    return start, done[tx], tx


def check(app, trace, rep, start, end, claim):
    w, dao = app.w, app.dao
    treasury = chain.contract(w, "Treasury", app.cfg["treasury"])
    p = dao.functions.getProposal(2).call()
    amounts = (p.rawFor, p.rawAgainst, p.adjustedFor, p.adjustedAgainst)
    a = p.analysis
    require(
        amounts == tuple(n * DGT for n in (464, 536, 452, 428))
        and p.revealedCount == 32
        and a.completed
        and a.appliedCount == a.expectedCount == 10
        and a.rollingHash == a.marksHash
        and dao.functions.state(2).call() == 6,
        "Wrong voting result",
    )
    api.artifacts(app.folder, Web3.to_hex(a.dataHash), Web3.to_hex(a.reportHash))
    require(
        app.registry.functions.modelHash(p.modelVersion).call().hex()
        == version.release_hash()[2:],
        "Wrong model",
    )
    paid = treasury.events.PaymentClaimed().get_logs(from_block=app.cfg["startBlock"])
    require(
        len(paid) == 1
        and Web3.to_hex(paid[0].transactionHash) == claim
        and paid[0].args.recipient == p.recipient
        and paid[0].args.amount == p.amount == 10**16
        and treasury.functions.claimable(p.recipient).call()
        == treasury.functions.totalClaimable().call()
        == 0,
        "Incorrect payment",
    )
    require(
        len(trace.sent) == len(trace.receipts) == 72,
        "Expected 68 UI + 4 oracle transactions",
    )
    common = dict(
        experiment="E04",
        condition="UI32",
        repeat=rep,
        utc=from_ns(start, trace.anchor),
        status="OK",
    )
    txs = []
    for tx, t in sorted(trace.sent.items(), key=lambda x: x[1]):
        rc = w.eth.get_transaction_receipt(tx)
        obj = w.eth.get_transaction(tx)
        name = (
            (dao if obj.to == dao.address else treasury)
            .decode_function_input(obj.input)[0]
            .fn_name
        )
        require(
            rc.status == 1 and start <= t <= trace.receipts[tx] <= end,
            "Invalid receipt",
        )
        txs.append(
            dict(
                **common,
                network="Anvil",
                method=name,
                tx_hash=tx,
                block=rc.blockNumber,
                gasUsed=rc.gasUsed,
                sent_utc=from_ns(t, trace.anchor),
                received_utc=from_ns(trace.receipts[tx], trace.anchor),
                metric="provider_to_receipt",
                value=(trace.receipts[tx] - t) / 1e6,
                unit="ms",
            )
        )
    require(
        trace.targets == [p.commitEnd, p.revealEnd, p.readyAt], "Expected 3 time jumps"
    )
    jumps = []
    for i in range(txs[0]["block"], txs[-1]["block"] + 1):
        block = w.eth.get_block(i)
        if not block.transactions and block.timestamp in trace.targets:
            jumps.append(block.timestamp - w.eth.get_block(i - 1).timestamp)
    require(len(jumps) == 3 and min(jumps) > 0, "Unknown phase jump")
    parts = partition(start, end, trace.spans)
    wall = (end - start) / 1e9
    return dict(
        **common,
        metric="wall",
        unit="s",
        value=wall,
        technical_s=wall - parts["advance"],
        wait_real_s=0,
        commit_jump_s=jumps[0],
        reveal_jump_s=jumps[1],
        timelock_jump_s=jumps[2],
        **parts,
        raw_for=p.rawFor // DGT,
        raw_against=p.rawAgainst // DGT,
        adjusted_for=p.adjustedFor // DGT,
        adjusted_against=p.adjustedAgainst // DGT,
        marks=a.appliedCount,
        state="Executed",
        claims=len(paid),
        claim_wei=p.amount,
        claimable_wei=0,
        claim_tx=claim,
        end_utc=from_ns(end, trace.anchor),
    ), txs


def run(browser_path=None):
    results, txs = [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=browser_path)
        environment(OUTPUT / "environment_e04.json", browser.version)
        for rep in range(1, 6):
            trace = Trace()
            with (
                patch.object(
                    HTTPProvider,
                    "make_request",
                    trace.wrap_rpc(HTTPProvider.make_request),
                ),
                fixture() as app,
            ):
                app.post = trace.record_post(app.post)
                app.get = measured(app.get, "api", trace.spans)
                stop, ready, errors = threading.Event(), threading.Event(), []
                watcher = threading.Thread(
                    target=trace.watch,
                    args=(app.folder, stop, ready, errors),
                    daemon=True,
                )
                with server(app) as port:
                    page = browser.new_page(viewport={"width": 1180, "height": 760})
                    try:
                        page.goto(f"http://127.0.0.1:{port}")
                        watcher.start()
                        require(
                            ready.wait(10) and not errors, "Watcher failed to start"
                        )
                        bounds = exercise(page, app, trace)
                    finally:
                        stop.set()
                        if watcher.ident:
                            watcher.join(15)
                        page.close()
                    require(not errors and not watcher.is_alive(), "Oracle error")
                result, rows = check(app, trace, rep, *bounds)
                results.append(result)
                txs.extend(rows)
                csv_save(OUTPUT / "e04_runs.csv", results)
                csv_save(OUTPUT / "e04_transactions.csv", txs)
                print(
                    f"E04 | {rep}/5 | {result['value']:.3f}s | 452:428 | 0.01 ETH | 72 receipts",
                    flush=True,
                )
        browser.close()
