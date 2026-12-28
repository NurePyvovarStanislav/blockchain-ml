"""Small offline tests. Forge, Anvil and result files are unnecessary here."""

import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from . import CONTRACTS, SEEDS, summary
from .coverage import lcov, suite
from .integration import offline


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.records = [
            f"SF:src\\{name}.sol\nLH:8\nLF:10\nBRH:3\nBRF:4\nend_of_record\n" for name in CONTRACTS
        ]

    def test_lcov_uses_only_own_contracts(self):
        result = lcov("".join(self.records) + "SF:test/x.sol\nend_of_record\nSF:lib/y.sol\n")
        self.assertEqual(result, dict.fromkeys(CONTRACTS, (8, 10, 3, 4)))

    def test_missing_or_duplicated_contract(self):
        for data in (self.records[:-1], self.records + self.records[:1]):
            with self.assertRaises(ValueError):
                lcov("".join(data))

    def test_impossible_hits(self):
        with self.assertRaises(ValueError):
            lcov("".join(self.records).replace("BRH:3", "BRH:5"))

    def test_forge_diagnostics(self):
        run = {
            "test\\A.sol:A": {
                "test_results": {"testA()": {"status": "Success"}, "testB()": {"status": "Failure"}}
            }
        }
        self.assertEqual(
            suite("Compiling...\n" + json.dumps(run)),
            [("test/A.sol:A", "testA()", "Success"), ("test/A.sol:A", "testB()", "Failure")],
        )
        with self.assertRaises(ValueError):
            suite("No files changed")

    def test_weighted_threshold(self):
        t, c = [], []
        for i, seed in enumerate(SEEDS, 1):
            t.extend(
                dict(repeat=i, condition="test", metric=str(j), seed=seed, status="Success", value=1)
                for j in range(35)
            )
            for metric in ("lines", "branches"):
                for name, h, n in zip((*CONTRACTS, "Total"), (9, 4, 2, 2, 17), (10, 5, 3, 2, 20)):
                    c.append(
                        dict(
                            repeat=i,
                            seed=seed,
                            metric=metric,
                            condition=name,
                            hits=h,
                            total=n,
                            value=100 * h / n,
                        )
                    )
        t, c = pd.DataFrame(t), pd.DataFrame(c)
        self.assertTrue(summary.e11(t, c))
        t.loc[0, ["status", "value"]] = ["Failure", 0]
        self.assertFalse(summary.e11(t, c))
        c.loc[4, ["total", "value"]] = [17, 100.0]
        with self.assertRaisesRegex(ValueError, "weighted"):
            summary.e11(t, c)


class ResultTests(unittest.TestCase):
    def setUp(self):
        rows, tx = [], []
        for i in range(1, 6):
            for key, reason in zip(
                ("file", "role", "version", "duplicate", "closed"),
                (
                    "Хеш не збігається",
                    "InvalidOracle",
                    "VersionMismatch",
                    "DuplicateFlag",
                    "WrongPhase(2,3)",
                ),
            ):
                rows.append(
                    dict(
                        condition=key,
                        repeat=i,
                        control="valid",
                        observed=reason,
                        status="OK",
                        tx_hash=key if key != "file" else "",
                        value=1,
                        before="x",
                        after="x",
                    )
                )
                if key != "file":
                    tx.append(
                        dict(
                            repeat=i,
                            tx_hash=key if key != "file" else "",
                            experiment="E12",
                            status="REVERT",
                        )
                    )
        self.g, self.tx = pd.DataFrame(rows), pd.DataFrame(tx)

    def test_wrong_reason_not_a_success(self):
        self.assertTrue(summary.e12(self.g, self.tx))
        self.g.loc[0, "observed"] = "network error"
        with self.assertRaisesRegex(ValueError, "reason"):
            summary.e12(self.g, self.tx)

    def test_missing_receipt_or_control(self):
        with self.assertRaises(ValueError):
            summary.e12(self.g, self.tx.iloc[:-1])
        self.g.loc[0, "control"] = ""
        with self.assertRaises(ValueError):
            summary.e12(self.g, self.tx)

    def test_changed_state_disqualifies_rejection(self):
        self.g.loc[1, "after"] = "y"
        self.assertFalse(summary.e12(self.g, self.tx))

    def test_incomplete_replays(self):
        with self.assertRaisesRegex(ValueError, "Incomplete E13"):
            summary.e13(self.g, self.tx)

    def test_restore_database_even_on_error(self):
        with tempfile.TemporaryDirectory() as path:
            folder = Path(path)
            db = folder / "oracle.sqlite"
            db.write_bytes(b"fixture")
            with self.assertRaises(RuntimeError):
                with offline(folder):
                    self.assertTrue(db.is_dir())
                    raise RuntimeError()
            self.assertEqual(db.read_bytes(), b"fixture")

    def test_nfr_update_scope(self):
        with (
            tempfile.TemporaryDirectory() as path,
            patch.object(summary, "ROOT", Path(path)),
            patch.object(summary, "OUT", Path(path)),
            redirect_stdout(StringIO()),
        ):
            src = summary.ROOT / "nfr.csv"
            src.write_text(
                "ID,Фактичне значення,Виконано,Пояснення\nNFR-01,a,Ні,b\nNFR-06,,,\n",
                encoding="utf-8-sig",
            )
            old = src.read_bytes()
            changes = {"NFR-06": (True, "значення", "метод")}
            summary.nfr(changes, False)
            self.assertEqual(src.read_bytes(), old)
            summary.nfr(changes, True)
            self.assertEqual(
                pd.read_csv(src).values.tolist(),
                [["NFR-01", "a", "Ні", "b"], ["NFR-06", "значення", "Так", "метод"]],
            )
