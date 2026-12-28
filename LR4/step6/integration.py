"""E12/E13: local regression checks with the existing LR3 dApp, SQLite and Worker."""

import io
import json
import os
import secrets
import sqlite3
import subprocess
import tempfile
from contextlib import closing, contextmanager, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dapp import api
from eth_abi import encode
from oracle import chain, demo, store, worker
from oracle.decision import prefixes, sha, version
from playwright.sync_api import expect, sync_playwright
from requests.exceptions import ConnectionError as RPCDown
from step8 import SUPPORT
from web3 import Web3

from step3.common import server, utc

from . import LR2, ROOT, need, save

UNIT = 10**16
HEX = Web3.to_hex


def expected_error(signature, types=(), args=()):
    return HEX(Web3.keccak(text=signature)[:4] + encode(types, args))


def check_reason(w, fn, sender, expected):
    # eth_call on the disposable node distinguishes a business error from an RPC failure.
    reply = w.provider.make_request(
        "eth_call",
        [dict(to=fn.address, data=fn._encode_transaction_data(), **{"from": sender}), "latest"],
    )
    actual = reply.get("error", {}).get("data")
    need(actual == expected, f"Expected {expected}, got {actual} in {fn.fn_name}")


@contextmanager
def offline(folder):
    # Only this test's disposable database is touched. All connections must already be closed.
    path = folder / "oracle.sqlite"
    backup = folder / "offline.sqlite"
    path.replace(backup)
    try:
        path.mkdir()
        yield
    finally:
        if path.is_dir():
            path.rmdir()
        backup.replace(path)


class Run:
    def __init__(self, w, folder, rep, browser, results):
        self.w, self.folder, self.rep, self.browser = w, folder, rep, browser
        self.integrity, self.recovery, self.transactions, self.controls = results
        self.dao, self.reg, self.voters, self.admin, self.recipient, self.oracle = demo.setup(w, folder)
        self.fn = self.dao.functions
        self.t = chain.contract(w, "Treasury", self.fn.treasury().call())
        people = [self.admin, self.recipient, *self.voters]
        self.app = api.App(
            w,
            self.dao,
            self.reg,
            folder,
            [dict(name=f"Demo {i}", address=x) for i, x in enumerate(people)],
        )
        self.tx_start = w.eth.block_number
        self.screens = {}

    @contextmanager
    def page(self):
        page = self.browser.new_page(viewport={"width": 1100, "height": 750})
        page.set_default_timeout(12000)
        try:
            page.goto(self.url)
            yield page
            page.wait_for_load_state("networkidle")
        finally:
            page.close()

    def screenshot(self, name, locator):
        if self.rep == 1:
            self.screens[name] = locator.screenshot()

    def create(self, case):
        self.case = case
        w = self.w
        receipt = demo.send(w, self.fn.propose(self.recipient, UNIT, "LR4 " + case), self.admin)
        self.event = self.dao.events.ProposalCreated().process_receipt(receipt)[0]
        self.pid = self.event.args.id
        self.key = f"31337:{self.dao.address.lower()}:{self.pid}:{HEX(self.event.blockHash)}"
        self.tx_case_start = receipt.blockNumber
        p = self.proposal()
        salts = [secrets.token_bytes(32) for v in self.voters]
        for i, (v, salt) in enumerate(zip(self.voters, salts), 1):
            digest = self.fn.commitmentHash(self.pid, v, i in SUPPORT, salt).call()
            demo.send(w, self.fn.commitVote(self.pid, digest), v)
        w.manager.request_blocking("evm_setNextBlockTimestamp", [p.commitEnd])
        for i, (v, salt) in enumerate(zip(self.voters, salts), 1):
            demo.send(w, self.fn.revealVote(self.pid, i in SUPPORT, salt), v)
        self.advance(p.revealEnd)
        p = self.proposal()
        need(
            (self.phase(), p.revealedCount, p.rawFor, p.rawAgainst)
            == (2, 32, 464 * demo.DGT, 536 * demo.DGT),
            "Unexpected voting fixture",
        )

    def advance(self, target):
        self.w.manager.request_blocking("evm_setNextBlockTimestamp", [target])
        self.w.manager.request_blocking("evm_mine", [])

    def proposal(self):
        return self.fn.getProposal(self.pid).call()

    def phase(self):
        return self.fn.state(self.pid).call()

    def funds(self):
        t = self.t.functions
        return (
            self.w.eth.get_balance(self.t.address),
            t.totalClaimable().call(),
            t.claimable(self.recipient).call(),
            t.reservedProposal(self.pid).call(),
        )

    def events(self, name):
        return list(
            chain.logs(
                getattr(self.dao.events, name)(), self.tx_case_start, self.w.eth.block_number, self.pid
            )
        )

    def fingerprint(self):
        groups = list(
            chain.logs(
                self.reg.events.AddressFlagged(), self.tx_case_start, self.w.eth.block_number, self.pid
            )
        )
        data = [(ev.args.voter, HEX(ev.args.groupId)) for ev in groups]
        return sha(
            repr((self.proposal(), self.phase(), self.fn.paused().call(), self.funds(), data)).encode()
        )

    def process(self, limit=None):
        # Every invocation opens a fresh worker and connection for precisely the same event.
        with closing(store.connect(self.folder)) as db:
            return worker.Worker(self.folder, db).process(self.event, limit=limit)

    def state(self):
        p = self.proposal()
        a = p.analysis
        with closing(store.connect(self.folder)) as db:
            row = store.load(db, self.key)
            need(row is not None, "Missing job")
            ops = tuple(
                tuple(r)
                for r in db.execute(
                    "SELECT op,tx_hash,mined_block FROM txs WHERE job=? ORDER BY nonce", (self.key,)
                )
            )
            journal = db.execute("SELECT COUNT(*) FROM journal WHERE job=?", (self.key,)).fetchone()[0]
            need(
                db.execute("SELECT COUNT(*) FROM jobs WHERE job=?", (self.key,)).fetchone()[0] == 1,
                "Wrong job count",
            )
        flags = json.loads(row["report"])["flags"]
        hashes = prefixes(row["report"])
        n = worker.checked_progress(a, row, hashes)
        evs = self.events("VoteAdjusted")
        actual = [(e.args.voter.lower(), HEX(e.args.groupId)) for e in evs]
        need(
            len(flags) == 10
            and row["applied"] == n
            and row["status"] == ("completed" if a.completed else "started"),
            "Job differs from DAO",
        )
        need(
            n in (5, 10) and actual == [(f["voter"], f["groupId"]) for f in flags[:n]],
            "Wrong applied prefix",
        )
        need(
            all(
                self.reg.functions.getGroup(self.pid, Web3.to_checksum_address(v)).call()
                == Web3.to_bytes(hexstr=g)
                for v, g in actual
            ),
            "Missing registry entry",
        )
        expected = ["beginAnalysis", "submitMarks[0:5]", "submitMarks[5:10]", "completeAnalysis"]
        count = 1 + n // 5 + int(a.completed)
        need(
            [op[0] for op in ops] == expected[:count] and all(op[2] for op in ops),
            "Missing or repeated operation",
        )
        starts = len(self.events("AnalysisStarted"))
        ends = len(self.events("AnalysisCompleted"))
        need(starts == 1 and ends == int(a.completed), "Unexpected analysis events")
        if a.completed:
            need(
                (p.adjustedFor, p.adjustedAgainst) == (452 * demo.DGT, 428 * demo.DGT),
                "Different adjusted vote",
            )
        return dict(
            job=sha(self.key.encode()),
            data=row["data_hash"],
            report=row["report_hash"],
            applied=n,
            rolling=HEX(a.rollingHash),
            marks=HEX(a.marksHash),
            operations=ops,
            journal=journal,
            started=starts,
            adjusted=len(evs),
            completed=ends,
            phase=self.phase(),
            funds=self.funds(),
        )

    def integrity_row(self, case, reason, control, pre, receipt=None):
        after = self.fingerprint()
        need(after == pre, "State change after " + case)
        self.integrity.append(
            dict(
                experiment="E12",
                condition=case,
                repeat=self.rep,
                utc=utc(),
                metric="rejected",
                value=1,
                unit="case",
                status="OK",
                proposal=self.pid,
                control=control,
                observed=reason,
                before=pre,
                after=after,
                tx_hash=HEX(receipt.transactionHash) if receipt is not None else "",
            )
        )

    def rejected(self, case, good, bad, expected, reason, other=False):
        if good is not None:
            good.call({"from": self.oracle})
        sender = self.admin if other else self.oracle
        before = self.fingerprint()
        check_reason(self.w, bad, sender, expected)
        # Also check the mined receipt and rollback, not just the read-only simulation.
        tx = {"from": sender, "gas": 2_000_000}
        if other:
            h = bad.transact(tx)
        else:
            with closing(store.connect(self.folder)) as db:
                signer = worker.Worker(self.folder, db).signer
                tx["nonce"] = self.w.eth.get_transaction_count(sender)
                signed = signer.sign_transaction(bad.build_transaction(tx))
                h = self.w.eth.send_raw_transaction(signed.raw_transaction)
        rc = self.w.eth.wait_for_transaction_receipt(h, timeout=20)
        need(rc.status == 0 and not rc.logs, "Expected rollback " + case)
        self.integrity_row(
            case, reason, good.fn_name if good is not None else "AnalysisCompleted", before, rc
        )

    def integrity_cases(self):
        self.create("integrity")
        pid = self.pid
        self.process(0)
        with closing(store.connect(self.folder)) as db:
            row = store.load(db, self.key)
        flags = json.loads(row["report"])["flags"]

        def begin(v):
            return self.fn.beginAnalysis(
                pid, v, row["data_hash"], row["report_hash"], prefixes(row["report"])[-1], len(flags)
            )

        good = begin(version.VERSION_ID)
        self.rejected(
            "role", good, good, expected_error("InvalidOracle()"), "InvalidOracle", other=True
        )
        self.rejected(
            "version",
            good,
            begin(b"other".ljust(32, b"\0")),
            expected_error("VersionMismatch()"),
            "VersionMismatch",
        )
        self.process(1)
        v = [Web3.to_checksum_address(f["voter"]) for f in flags[:2]]
        g = [f["groupId"] for f in flags[:2]]
        self.rejected(
            "duplicate",
            self.fn.submitMarks(pid, v, g),
            self.fn.submitMarks(pid, [v[0], v[0]], g),
            expected_error("DuplicateFlag(uint256,address)", ["uint256", "address"], [pid, v[0]]),
            "DuplicateFlag",
        )
        self.process(2)
        close = self.fn.completeAnalysis(pid)
        close.call({"from": self.oracle})
        need(self.process(), "Initial analysis failed")
        # The first call succeeded on-chain. Only a second completion is invalid.
        need(len(self.events("AnalysisCompleted")) == 1, "Missing successful control")
        self.rejected(
            "closed",
            None,
            close,
            expected_error("WrongPhase(uint8,uint8)", ["uint8", "uint8"], [2, 3]),
            "WrongPhase(2,3)",
        )
        with self.page() as page:
            page.wait_for_selector("#voter")
            page.click('nav [data-tab="audit"]')
            page.click("#verify")
            expect(page.locator("#verified .val")).to_have_count(3)
            page.click("details:has(#file) summary")
            page.select_option("#kind", "report")

            def check(data, css):
                page.set_input_files(
                    "#file", {"name": "result.json", "mimeType": "application/json", "buffer": data}
                )
                page.click("#verifyLocal")
                page.wait_for_selector("#verified ." + css)

            check(row["report"], "val")
            before = self.fingerprint()
            check(row["report"] + b" ", "fail")
            text = page.locator("#verified .fail").inner_text()
            need(
                "Хеш не збігається" in text
                and sha(row["report"] + b" ") in text
                and row["report_hash"] in text,
                "File audit failed",
            )
            self.screenshot("file", page.locator("#verified"))
            self.integrity_row("file", "Хеш не збігається", "SHA-256 OK", before)

    def recovery_row(self, case, a, b, notice, delivery=1, failed_tx=""):
        unchanged = (a["job"], a["data"], a["report"]) == (b["job"], b["data"], b["report"])
        prefix = b["operations"][: len(a["operations"])] == a["operations"]
        need(unchanged and prefix and b["journal"] >= a["journal"], "Lost job or journal")
        deadline = case == "deadline"
        need(
            b["phase"] == (7 if deadline else (4 if case == "transaction" else 3)),
            "Wrong phase after fault",
        )
        need(b["completed"] == int(not deadline), "Wrong completion count")
        need(b["funds"] == a["funds"] and not any(b["funds"][1:]), "Unexpected balance or reserve")
        if deadline or case in ("transaction", "replay"):
            need(
                b["operations"] == a["operations"] and b["rolling"] == a["rolling"],
                "Duplicate operation",
            )
        if case in ("rpc", "sqlite"):
            need(
                a["applied"] == 5
                and b["applied"] == 10
                and self.w.eth.get_block("latest").timestamp < self.proposal().analysisEnd,
                "Late recovery",
            )
        if case != "replay":
            need(bool(notice), "No visible notification")

        def flat(s, suffix):
            x = {
                k: s[k]
                for k in ("applied", "rolling", "started", "adjusted", "completed", "phase", "journal")
            }
            x.update(
                txs=len(s["operations"]),
                balance_wei=s["funds"][0],
                reserved_wei=s["funds"][1],
                claimable_wei=s["funds"][2],
                reserved=int(s["funds"][3]),
            )
            return {k + "_" + suffix: v for k, v in x.items()}

        self.recovery.append(
            dict(
                experiment="E13",
                condition=case,
                repeat=self.rep,
                delivery=delivery,
                utc=utc(),
                metric="recovery_ok",
                value=1,
                unit="case",
                status="OK",
                proposal=self.pid,
                job=a["job"],
                data_hash=b["data"],
                report_hash=b["report"],
                marks_hash=b["marks"],
                notice=notice,
                failed_tx=failed_tx,
                duplicates=b["completed"] - int(not deadline),
                lost=int(not unchanged or not prefix),
                wrong_payouts=int(a["funds"] != b["funds"]),
                **flat(a, "before"),
                **flat(b, "after"),
            )
        )

    def repeat_event(self):
        for n in range(1, 6):
            before = self.state()
            height = self.w.eth.block_number
            need(self.process(), "Event not reconciled")
            after = self.state()
            need(
                height == self.w.eth.block_number and after["journal"] > before["journal"],
                "Unexpected replay",
            )
            self.recovery_row("replay", before, after, "", n)

    def rejected_transaction(self):
        # A valid queued proposal. Pause execution, observe the reverted receipt, then retry after unpausing.
        demo.send(self.w, self.fn.finalize(self.pid), self.admin)
        self.advance(self.proposal().readyAt)
        fn = self.fn.execute(self.pid)
        fn.call({"from": self.admin})
        demo.send(self.w, self.fn.pause(), self.admin)
        check_reason(self.w, fn, self.admin, expected_error("EnforcedPause()"))
        before = self.state()
        snapshot = self.fingerprint()
        height = self.w.eth.block_number
        with self.page() as page:
            page.wait_for_selector("#voter")
            page.click("#wallet")
            page.select_option("#local", "0")
            page.click("#connect")
            page.click('[data-act="execute"]')
            alert = page.locator("#alert")
            expect(alert).to_contain_text("Контракт відхилив дію")
            notice = alert.inner_text()
            self.screenshot("transaction", alert)
        block = self.w.eth.get_block(height + 1)
        need(len(block.transactions) == 1, "Missing rejected transaction")
        receipt = self.w.eth.get_transaction_receipt(block.transactions[0])
        need(
            receipt.status == 0 and not receipt.logs and snapshot == self.fingerprint(),
            "Failed execute changed state",
        )
        after = self.state()
        demo.send(self.w, self.fn.unpause(), self.admin)
        demo.send(self.w, fn, self.admin)
        need(self.funds() == (before["funds"][0], UNIT, UNIT, True), "Reservation not restored")
        demo.send(self.w, self.t.functions.claim(), self.recipient)
        need(
            self.funds() == (before["funds"][0] - UNIT, 0, 0, True) and self.phase() == 6,
            "Claim failed",
        )
        self.recovery_row("transaction", before, after, notice, failed_tx=HEX(receipt.transactionHash))

    def visible_error(self, name):
        with self.page() as page:
            alert = page.locator("#alert")
            expect(alert).to_contain_text("Перевірте доступність Anvil та файлів оракула")
            self.screenshot(name, alert)
            return alert.inner_text()

    def recovered_ui(self):
        with self.page() as page:
            page.wait_for_selector("#voter")
            page.select_option("#proposal", str(self.pid))
            page.click('nav [data-tab="audit"]')
            expect(page.locator("#page")).to_contain_text(f"Перевірка SHA-256 · №{self.pid}")
            page.click("#verify")
            expect(page.locator("#verified .val")).to_have_count(3)
            expect(page.locator("#alert")).to_be_hidden()

    def interrupt(self, case):
        self.create(case)
        need(not self.process(2), "Worker missed checkpoint")
        before = self.state()
        height = self.w.eth.block_number
        need(before["applied"] == 5 and before["completed"] == 0, "Expected partial analysis")
        if case == "rpc":
            # Fail the next provider read in the worker and the UI. Use the actual bounded retry policy.
            with closing(store.connect(self.folder)) as db:
                agent = worker.Worker(self.folder, db)
                notes = []

                def attempt():
                    if notes:
                        need(self.w.eth.block_number == height, "Unexpected RPC write")
                        return agent.process(self.event)
                    with patch.object(
                        agent.w.provider, "_make_request", side_effect=RPCDown("offline")
                    ):
                        return agent.process(self.event)

                with patch.object(self.app.w.provider, "make_request", side_effect=RPCDown("offline")):
                    notice = self.visible_error(case)

                def log(line):
                    store.log(db, self.key, line)
                    notes.append(line)

                need(
                    chain.retry(attempt, log) and notes == ["RPC RETRY | 1/3 | 1s"],
                    "Unexpected RPC recovery",
                )
        elif case == "sqlite":
            # The default dApp screen reads the previously completed proposal 1 from this same database.
            with offline(self.folder):
                try:
                    self.process()
                except sqlite3.OperationalError as err:
                    need(
                        (err.sqlite_errorcode & 255) == sqlite3.SQLITE_CANTOPEN,
                        "Unexpected SQLite error",
                    )
                else:
                    raise ValueError("SQLite outage not detected")
                notice = self.visible_error(case)
            need(
                self.w.eth.block_number == height and self.state() == before,
                "State changed during storage outage",
            )
            need(self.process(), "SQLite did not resume")
        elif case == "deadline":
            self.advance(self.proposal().analysisEnd)
            need(self.phase() == 7 and self.process(), "Missing expiry")
            check_reason(
                self.w,
                self.fn.finalize(self.pid),
                self.admin,
                expected_error("WrongPhase(uint8,uint8)", ["uint8", "uint8"], [3, 7]),
            )
            check_reason(
                self.w,
                self.fn.execute(self.pid),
                self.admin,
                expected_error("WrongPhase(uint8,uint8)", ["uint8", "uint8"], [4, 7]),
            )
            with self.page() as page:
                page.wait_for_selector("#voter")
                page.select_option("#proposal", str(self.pid))
                expired = page.locator("#page h2").filter(has_text="Час вичерпано")
                expect(expired).to_be_visible()
                notice = expired.inner_text()
                self.screenshot(case, expired.locator(".."))
        else:
            raise ValueError(case)
        if case != "deadline":
            self.recovered_ui()
        self.recovery_row(case, before, self.state(), notice)

    def receipts(self, experiment):
        # Capture measured fixture calls, without transaction inputs, salts or signatures.
        contracts = {self.dao.address: self.dao, self.t.address: self.t}
        for height in range(self.tx_start + 1, self.w.eth.block_number + 1):
            block = self.w.eth.get_block(height, full_transactions=True)
            for tx in block.transactions:
                rc = self.w.eth.get_transaction_receipt(tx.hash)
                fn, _ = contracts[tx.to].decode_function_input(tx.input)
                label = (
                    "transaction"
                    if self.pid == 1
                    and fn.fn_name in ("finalize", "execute", "pause", "unpause", "claim")
                    else self.case
                )
                exp = "E13" if label == "transaction" else experiment
                self.transactions.append(
                    dict(
                        experiment=exp,
                        condition=label,
                        repeat=self.rep,
                        utc=utc(),
                        proposal=self.pid,
                        network="Anvil",
                        method=fn.fn_name,
                        tx_hash=HEX(tx.hash),
                        block=height,
                        chain_timestamp=block.timestamp,
                        metric="gasUsed",
                        value=rc.gasUsed,
                        unit="gas",
                        gasUsed=rc.gasUsed,
                        status="OK" if rc.status else "REVERT",
                    )
                )
        self.tx_start = self.w.eth.block_number

    def extra_controls(self):
        # Separate from the pre-registered five E12 scenarios. Only read the local test chain.
        before = self.w.eth.block_number
        with closing(self.browser.new_context()) as context:
            rpc = self.url + "/api/rpc"
            data = {"method": "eth_chainId", "params": []}
            valid = context.request.post(rpc, data=data, headers={"Origin": self.url})
            need(valid.status == 200 and int(valid.json()["result"], 16) == 31337, "API control failed")
            denied = context.request.post(rpc, data=data, headers={"Origin": "https://example.invalid"})
            need(
                denied.status == 403 and denied.json()["error"] == "Запит з іншого сайту відхилено",
                "Unexpected API response",
            )
        expected = version.release_hash()
        version.load_model(version.MODEL, expected)
        copy = self.folder / "model-copy.json"
        copy.write_bytes(version.MODEL.read_bytes() + b" ")
        try:
            version.load_model(copy, expected)
        except ValueError as exc:
            need(str(exc) == "Model SHA-256 mismatch", "Unexpected model error")
        else:
            raise ValueError("Modified model was accepted")
        need(self.w.eth.block_number == before, "Unexpected transaction in read-only controls")
        for case, positive, observed in (
            ("api", "HTTP 200 / 31337", "HTTP 403"),
            ("model", version.VERSION, "Model SHA-256 mismatch"),
        ):
            self.controls.append(
                dict(
                    experiment="E12-extra",
                    condition=case,
                    repeat=self.rep,
                    utc=utc(),
                    metric="rejected",
                    value=1,
                    unit="case",
                    status="OK",
                    control=positive,
                    observed=observed,
                )
            )

    def exercise(self, port):
        self.url = f"http://127.0.0.1:{port}"
        self.extra_controls()
        self.integrity_cases()
        self.repeat_event()
        self.rejected_transaction()
        self.receipts("E12")
        for case in ("rpc", "sqlite", "deadline"):
            self.interrupt(case)
            self.receipts("E13")


def run(browser_path=None):
    need(api.ETHERS.is_file(), "Install ethers in LR3 first")
    subprocess.run(["forge", "build", "src", "--quiet"], cwd=LR2, check=True)
    parent = ROOT / "runtime" / "step6"
    parent.mkdir(exist_ok=True, parents=True)
    results = ([], [], [], [])
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=browser_path)
        try:
            for rep in range(1, 6):
                print(f"E12 + E13 | {rep}/5 | local Anvil + Chromium", flush=True)
                with (
                    tempfile.TemporaryDirectory(dir=parent) as folder,
                    demo.anvil() as w,
                    patch.dict(os.environ),
                    redirect_stdout(io.StringIO()),
                ):
                    test = Run(w, Path(folder), rep, browser, results)
                    with server(test.app) as port:
                        test.exercise(port)
                for name, rows in zip(("integrity", "recovery", "transactions", "controls"), results):
                    save(name + ".csv", rows)
                for name, data in test.screens.items():
                    (ROOT / "results" / "step6" / (name + ".png")).write_bytes(data)
                print(
                    f"OK | {len(results[0])} negative cases | {len(results[1])} recovery checks",
                    flush=True,
                )
        finally:
            browser.close()
        return browser.version
