"""Unit and local integration checks. No Anvil, wallet files or browser required."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from dapp import api
from oracle.decision import LR2, Refused, prepare, version

from . import order
from .central import DGT, UNIT, ZERO, Ledger, commitment, phase, proposal
from .service import App
from .summary import PUBLIC, wave


def address(i):
    return "0x" + format(i, "040x")


class VotingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        group = sorted(version.read(LR2 / "offchain/demo30.json")["members"])
        test = prepare.subset(prepare.DATA / "features.csv", "split", ["test"]).address
        profiles = sorted(set(test) - set(group))[:2] + group
        cls.users = [address(i) for i in range(3, 35)]
        cls.mapping = dict(zip(cls.users, profiles, strict=True))
        cls.accounts = [dict(address=address(i)) for i in range(1, 35)]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Ledger(Path(tmp.name) / "test.sqlite", self.accounts, address(90), self.mapping)
        self.apply = self.ledger.apply
        self.apply(address(1), "propose", [address(2), UNIT, "Test"])
        self.user = self.users[0]
        self.salt = b"t" * 32
        self.digest = commitment(address(90), 1, self.user, True, self.salt)

    def current(self):
        with self.ledger.connect() as db:
            return dict(proposal(db, 1))

    def commit(self):
        self.apply(self.user, "commitVote", [1, self.digest])

    def test_quorum_and_proposer(self):
        self.assertEqual(self.current()["quorum"], 200)
        with self.assertRaises(Refused):
            self.apply(self.user, "propose", [address(2), UNIT, "bad"])

    def test_zero_or_ineligible(self):
        with self.assertRaises(Refused):
            self.apply(self.user, "commitVote", [1, ZERO])
        with self.assertRaises(Refused):
            self.apply(address(2), "commitVote", [1, self.digest])

    def test_single_commit_per_voter(self):
        def attempt(i):
            try:
                self.commit()
                return 1
            except Refused:
                return 0

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(attempt, range(4))), 1)

    def test_commit_and_reveal_check_phase_and_preimage(self):
        reveal = lambda vote: self.apply(self.user, "revealVote", [1, vote, "0x" + self.salt.hex()])
        self.commit()
        with self.assertRaises(Refused):
            reveal(True)
        self.ledger.advance(1)
        with self.assertRaises(Refused):
            self.commit()
        with self.assertRaises(Refused):
            reveal(False)
        self.assertEqual(self.current()["raw_yes"], 0)
        reveal(True)
        with self.assertRaises(Refused):
            reveal(True)
        self.assertEqual(self.current()["raw_yes"], 400)

    def test_analysis_and_deadline(self):
        with self.assertRaises(Refused):
            self.ledger.analyze(1)
        self.ledger.advance(1)
        self.ledger.advance(1)
        with self.assertRaises(Refused):
            self.apply(self.user, "finalize", [1])
        self.assertEqual(phase(dict(self.current(), now=2399)), 2)
        self.assertEqual(phase(dict(self.current(), now=2400)), 7)

    def test_tie_or_low_quorum(self):
        for yes, no in [(150, 150), (120, 50)]:
            with self.ledger.connect(True) as db:
                db.execute("UPDATE proposal SET outcome=0,now=600,analyzed=1,yes=?,no=?", (yes, no))
            self.apply(self.user, "finalize", [1])
            self.assertEqual(phase(self.current()), 5)
            with self.assertRaises(Refused):
                self.apply(self.user, "execute", [1])

    def test_insufficient_balance_does_not_change_state(self):
        with self.ledger.connect(True) as db:
            db.execute("UPDATE proposal SET outcome=4,now=800,ready=800")
            db.execute("UPDATE treasury SET funds=0")
        with self.assertRaises(Refused):
            self.apply(self.user, "execute", [1])
        self.assertEqual(self.current()["reserved"], 0)
        self.assertEqual(phase(self.current()), 4)

    def test_unregistered_session(self):
        with self.assertRaises(api.Error):
            App(self.ledger).post(
                "/api/command", dict(session="none", method="commitVote", args=[1, self.digest])
            )

    def test_full_sqlite_vote_and_single_credit(self):
        for i, u in enumerate(self.users, 1):
            v = i in (1, 3, 4, 5, 6)
            self.apply(u, "commitVote", [1, commitment(address(90), 1, u, v, self.salt)])
        self.ledger.advance(1)
        for i, u in enumerate(self.users, 1):
            self.apply(u, "revealVote", [1, i in (1, 3, 4, 5, 6), "0x" + self.salt.hex()])
        self.ledger.advance(1)
        with patch("step5.central.decide", side_effect=ValueError):
            with self.assertRaises(ValueError):
                self.ledger.analyze(1)
        self.assertFalse(self.current()["analyzed"])
        self.ledger.analyze(1)
        with self.assertRaises(Refused):
            self.ledger.analyze(1)
        p = self.current()
        self.assertEqual([p[k] for k in ("raw_yes", "raw_no", "yes", "no")], [464, 536, 452, 428])
        self.apply(self.user, "finalize", [1])
        with self.assertRaises(Refused):
            self.apply(self.user, "execute", [1])
        self.ledger.advance(1)
        self.apply(self.user, "execute", [1])
        with self.assertRaises(Refused):
            self.apply(self.user, "execute", [1])
        self.assertEqual(self.current()["reserved"], UNIT)
        with self.assertRaises(Refused):
            self.apply(self.user, "claim", [1])
        self.apply(address(2), "claim", [1])
        with self.assertRaises(Refused):
            self.apply(address(2), "claim", [1])
        p = self.current()
        self.assertEqual([p["paid"], p["reserved"]], [UNIT, 0])
        with self.ledger.connect() as db:
            self.assertEqual(db.execute("SELECT funds FROM treasury").fetchone()[0], DGT - UNIT)


class MeasurementTests(unittest.TestCase):
    def test_alternation(self):
        self.assertEqual(
            [order(i)[0] for i in range(1, 6)], ["Anvil", "SQLite", "Anvil", "SQLite", "Anvil"]
        )

    def test_failed_clients_count_against_rate(self):
        w = wave(pd.DataFrame(dict(status=["OK", "OK", "ERROR"], value=[10, 20, 1000])))
        self.assertEqual((w["rate"], w["p50_ms"], w["p95_ms"], w["failed"]), (2, 15, 19.5, 1))
        self.assertAlmostEqual(w["errors_pct"], 100 / 3)

    def test_public_results_only(self):
        self.assertEqual(len(PUBLIC), len(set(PUBLIC)))
        for n in PUBLIC:
            self.assertEqual(Path(n).name, n)
            self.assertIn(Path(n).suffix, [".csv", ".json", ".png"])
