"""Step 6. Run from LR3 with python -m unittest discover -s tests -p test_oracle.py -v."""
import io
import json
import math
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from requests.exceptions import Timeout
from web3 import Web3

from oracle import chain, demo, store, worker
from oracle.decision import (LR2, Refused, decide, load_wallets, pack, prefixes, prepare,
                             sha, snapshot, version)


class Decisions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        model = version.load_model(version.MODEL, version.release_hash())
        roster = version.read(LR2 / "offchain/demo30.json")["members"]
        meta = dict(chainId=31337, dao="0x" + "ab"*20, proposalId=1,
                    modelVersion=version.VERSION_ID, modelHash=version.release_hash())
        # A reverse order of input must not leak into the oracle digest.
        cls.data = snapshot(model, meta, dict.fromkeys(reversed(roster), 16), {a: a for a in roster})
        cls.report = decide(model, cls.data)
        cls.result = json.loads(cls.report)

    def test_test_history_without_targets(self):
        h = json.loads(self.data)["history"]
        self.assertEqual((len(h["profiles"]), len(h["features"])), (1200, 23))
        for forbidden in (b"label", b"scenario", b"owner_id", b"true_group", b"demo30", b"support"):
            self.assertNotIn(forbidden, self.data)

    def test_decisions_replay_and_logit(self):
        model = version.load_model(version.MODEL, version.release_hash())
        self.assertEqual(decide(model, self.data), self.report)
        for row in self.result["scores"]:
            logit = self.result["intercept"] + sum(row["contributions"].values())
            self.assertAlmostEqual(1/(1+math.exp(-logit)), row["score"], places=12)

    def test_only_ten_sorted_marks_for_demo30(self):
        flags = self.result["flags"]
        self.assertEqual(len(flags), 10)
        self.assertEqual(len(set(r["groupId"] for r in flags)), 1)
        self.assertEqual([r["voter"] for r in flags], sorted(set(r["voter"] for r in flags)))
        self.assertEqual(len(prefixes(self.report)), 11)

    def test_prefix_and_wrong_header(self):
        hashes = prefixes(self.report)
        row = {"data_hash": sha(self.data), "report_hash": sha(self.report)}
        a = SimpleNamespace(dataHash=Web3.to_bytes(hexstr=sha(self.data)),
                            reportHash=Web3.to_bytes(hexstr=sha(self.report)), marksHash=hashes[-1],
                            expectedCount=10, appliedCount=5, rollingHash=hashes[5], completed=False)
        self.assertEqual(worker.checked_progress(a, row, hashes), 5)
        a.rollingHash = hashes[4]
        with self.assertRaisesRegex(Refused, "Rolling"):
            worker.checked_progress(a, row, hashes)
        a.rollingHash, a.marksHash = hashes[5], hashes[3]
        with self.assertRaisesRegex(Refused, "header"):
            worker.checked_progress(a, row, hashes)

    def test_duplicate_and_unsorted_marks(self):
        flags = self.result["flags"]
        for bad in (flags[::-1], flags[:1]*2):
            with self.assertRaises(Refused):
                prefixes(pack({**self.result, "flags": bad}))

    def test_wrong_wallet_map(self):
        a, b = [x["voter"] for x in self.result["flags"][:2]]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"wallets.json"
            for body in (json.dumps({a: b, b: b}), f'{{"{a}":"{a}","{a}":"{b}"}}',
                         json.dumps({b: "not-an-address"})):
                path.write_text(body)
                with self.assertRaises(Refused):
                    load_wallets(path)

    def test_missing_reveal_or_false_ballot(self):
        dao = MagicMock()
        event = SimpleNamespace(args=SimpleNamespace(voter="0x"+"12"*20, weight=4))
        dao.functions.getBallot.return_value.call.return_value = SimpleNamespace(revealed=False)
        for events in ([], [event]):
            with patch.object(chain, "logs", return_value=events), self.assertRaises(Refused):
                worker.read_voters(dao, 1, 10, 11, 1)

    def test_wal_and_modified_object(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = store.connect(Path(tmp))
            try:
                self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                store.save(db, "one", self.data, self.report)
                self.assertEqual(store.load(db, "one")["snapshot"], self.data)
                db.execute("UPDATE jobs SET report=?", (self.report+b" ",))
                with self.assertRaises(Refused):
                    store.load(db, "one")
            finally:
                db.close()


class Reliability(unittest.TestCase):
    def test_backoff_and_no_rpc_secrets(self):
        waits, messages = [], []
        calls = MagicMock(side_effect=[Timeout("hidden endpoint")] * 3 + [7])
        self.assertEqual(chain.retry(calls, messages.append, waits.append), 7)
        self.assertEqual(waits, [1, 2, 4])
        self.assertNotIn("hidden", str(messages))

    def test_bounded_retries_and_permanent_failure(self):
        for error, count in ((Timeout(), 4), (Refused("header mismatch"), 1)):
            operation = MagicMock(side_effect=error)
            with self.assertRaises(Refused):
                chain.retry(operation, MagicMock(), MagicMock())
            self.assertEqual(operation.call_count, count)

    def test_no_inherited_key_or_implicit_sepolia(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"ORACLE_PRIVATE_KEY": "unused"}):
            folder = Path(tmp)
            (folder / ".env").write_text("ORACLE_CHAIN_ID=11155111\n")
            with self.assertRaisesRegex(Refused, "chain ID"):
                worker.Worker(folder, None)
            with self.assertRaisesRegex(Refused, ".env fields"):
                worker.Worker(folder, None, True)

    @unittest.skipUnless(shutil.which("anvil") and shutil.which("forge"), "Foundry required")
    def test_live_watch_lost_ack_and_pending_retry(self):
        """Lose a reply after mining begin, then fail once before broadcasting a batch."""
        subprocess.run(["forge", "build", "src", "--quiet"], cwd=LR2, check=True)
        with tempfile.TemporaryDirectory() as tmp, demo.anvil() as w, patch.dict(os.environ):
            folder = Path(tmp)
            capture = io.StringIO()
            db = store.connect(folder)
            try:
                with redirect_stdout(capture):
                    dao, reg, voters, admin, recipient, signer = demo.setup(w, folder)
                    agent = worker.Worker(folder, db)
                    rpc_send = agent.w.eth.send_raw_transaction
                    attempts = []

                    def intermittent(raw):
                        attempts.append(Web3.keccak(raw))
                        if len(attempts) == 1:
                            rpc_send(raw)
                            raise Timeout("lost after mining")
                        if len(attempts) == 2:
                            raise Timeout("lost before broadcast")
                        return rpc_send(raw)

                    def on_poll(_):
                        if dao.functions.proposalCount().call():
                            self.fail("Watch did not pick up the proposal")
                        demo.vote(w, dao, admin, recipient, voters, 32)

                    with patch.object(agent.w.eth, "send_raw_transaction", side_effect=intermittent), \
                            patch.object(worker, "time") as clock:
                        clock.sleep.side_effect = on_poll
                        agent.run(watch=True, pid=1)
                    self.assertEqual(attempts[1], attempts[2])
                    self.assertEqual(len(attempts), 5)
                    self.assertEqual(w.eth.get_transaction_count(signer), 4)
                    self.assertTrue(dao.functions.getProposal(1).call().analysis.completed)
                    self.assertEqual(db.execute("SELECT count(mined_block) FROM txs").fetchone()[0], 4)
                    self.assertEqual(capture.getvalue().count("RPC RETRY"), 2)
                    self.assertNotIn(agent.signer.key.hex(), capture.getvalue())
                    self.assertNotIn(agent.signer.key.hex(), "".join(db.iterdump()))
            finally:
                db.close()
