"""Offline checks. The integration test uses only an isolated loopback Anvil."""

import io
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from eth_account import Account
from offchain.step3 import local_anvil
from step8 import network as net

from . import (
    METHODS,
    REPS,
    SIZES,
    VOTERS,
    common,
    latency,
    sepolia,
    summary,
    visibility,
)


class Samples(TestCase):
    def setUp(self):
        self.rows = []
        for pid in range(1, REPS + 1):
            for name in METHODS:
                row = latency.describe("Anvil", pid, pid, f"p{pid}.{name}")
                role = "admin" if name in ("finalize", "execute") else "alice"
                row.update(role=role, status="ok", seconds=pid, gasUsed=1, hash=row["label"])
                self.rows.append(row)

    def test_quantiles_and_methods(self):
        s = summary.times("Anvil", self.rows)
        self.assertEqual(list(s), list(METHODS.values()))
        self.assertEqual(list(summary.stats(s["finalize"]).values()), [5, 1, 2, 3, 4, 5])

    def test_recovered_is_not_a_timing(self):
        self.rows[-1].update(status="recovered", seconds=None)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            summary.times("Anvil", self.rows)

    def test_no_duplicate_timings(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            summary.times("Anvil", self.rows + [self.rows[0]])

    def test_partial_series_remains_in_raw_data_only(self):
        extra = dict(self.rows[0], proposal=8, label="p8.commit.alice", hash="different", seconds=90)
        rows = self.rows + [extra]
        groups = summary.times("Anvil", rows, {"1", "2", "3", "4", "5"})
        self.assertEqual(len(groups["commitVote"]), 5)
        self.assertEqual(len(rows), 26)

    def test_bob_is_auxiliary(self):
        self.assertEqual(latency.describe("Anvil", 1, 1, "p1.commit.bob")["metric"], "auxiliary")

    def test_gas_requires_all_pairs(self):
        rows = [
            dict(
                method=m,
                voters=n,
                batch=k,
                repeat=i,
                status="ok",
                gasUsed=1,
                network="Anvil",
                outcome="Queued" if k == 30 else "Rejected",
            )
            for m in ("submitMarks", "finalize")
            for n in VOTERS
            for k in SIZES
            for i in range(1, REPS + 1)
        ]
        self.assertEqual(len(summary.gas_values(rows)), 18)
        with self.assertRaises(ValueError):
            summary.gas_values(rows[:-1] + [rows[0]])

    def test_pinned_deployment(self):
        data = sepolia.manifest()
        self.assertEqual(data["chainId"], 11155111)
        self.assertEqual(
            data["contracts"]["DAOGovernance"]["address"], "0xef50cFbEa78eaf6DF588eD9b166145be154B525e"
        )


class Resume(TestCase):
    def test_interruption_after_inclusion(self):
        with TemporaryDirectory() as tmp, local_anvil() as url, redirect_stdout(io.StringIO()):
            w = net.connection(url, net.CHAIN)
            builds = net.artifacts()
            keys = {r: Account.create() for r in net.ROLES}
            roles = {r: a.address for r, a in keys.items()}
            for addr in roles.values():
                w.provider.make_request("anvil_setBalance", [addr, hex(100 * 10**18)])
            out = Path(tmp) / "public"

            def fresh():
                return latency.Benchmark(w, builds, Path(tmp), roles, keys, cap=3000000000)

            send = latency.Benchmark.send

            def interrupt(self, label, *args, **kwargs):
                if label == "p1.commit.alice":
                    with patch.object(w.eth, "wait_for_transaction_receipt", side_effect=TimeoutError()):
                        return send(self, label, *args, **kwargs)
                return send(self, label, *args, **kwargs)

            with (
                patch.object(latency, "PUBLIC", out),
                patch.object(common, "PUBLIC", out),
                patch.object(latency, "REPS", 1),
            ):
                with patch.object(latency.Benchmark, "send", interrupt), self.assertRaises(TimeoutError):
                    fresh().run({})
                c = fresh()
                txid = c.tx["p1.commit.alice"]["hash"]
                with self.assertRaisesRegex(ValueError, "Missing valid timings"):
                    c.run({})
                self.assertEqual(c.tx["p1.commit.alice"]["hash"], txid)
                self.assertEqual(c.tx["p1.commit.alice"]["status"], "recovered")
                self.assertIsNone(c.tx["p1.commit.alice"]["seconds"])
                self.assertEqual(w.eth.get_transaction_count(roles["alice"]), 3)
                fresh().run({}, replace=True)
                height = w.eth.block_number
                fresh().run({})
                self.assertEqual(w.eth.block_number, height)
                self.assertEqual(len(fresh().state["rounds"]), 2)

    def test_proposal_read_lag_and_missed_phases(self):
        with TemporaryDirectory() as tmp, local_anvil() as url, redirect_stdout(io.StringIO()):
            w = net.connection(url, net.CHAIN)
            keys = {r: Account.create() for r in net.ROLES}
            roles = {r: k.address for r, k in keys.items()}
            for addr in roles.values():
                w.provider.make_request("anvil_setBalance", [addr, hex(100 * 10**18)])
            c = latency.Benchmark(w, net.artifacts(), Path(tmp), roles, keys, cap=3000000000)
            c.network, c.rep, c.pid = "Anvil", 0, 0
            latency.deploy.deploy(c)
            latency.seed.seed(c)
            c.rep = c.pid = 1
            dao = c.dao.functions
            c.send("p1.propose", "admin", dao.propose(roles["alice"], net.PAYMENT, "LR4 compact demo2"))
            base = w.eth.block_number
            previous = w.eth.get_block(base - 1)
            latest = w.eth.get_block(base)
            actual_call = w.eth.call
            probe = []

            def stale(*args, **kwargs):
                probe.append(kwargs.get("block_identifier"))
                if len(probe) == 2:
                    raise latency.rpc.ProviderError("eth_call | RPC 3 (contract reverted)")
                return actual_call(*args, **kwargs)

            def inspect():
                return visibility.snapshot(w, c.dao, roles, c.tx, 1)

            with (
                patch.object(w.eth, "get_block", side_effect=[previous, latest, latest]),
                patch.object(w.eth, "call", side_effect=stale),
                patch("time.sleep") as pause,
            ):
                self.assertEqual(inspect(), (base, ""))
                self.assertEqual(pause.call_count, 2)
                self.assertEqual(set(probe), {base})
            self.assertEqual(w.eth.block_number, base)
            p = dao.getProposal(1).call()
            checkpoint = w.provider.make_request("evm_snapshot", [])["result"]
            c.wait(p.commitEnd, "Reveal")
            self.assertEqual(inspect()[1], "missed_commit")
            c.wait(p.analysisEnd, "Expiry")
            self.assertEqual(inspect()[1], "expired")
            self.assertTrue(w.provider.make_request("evm_revert", [checkpoint])["result"])
            for role in latency.seed.WEIGHTS:
                c.send("p1.commit." + role, role, dao.commitVote(1, bytes.fromhex("01" * 32)))
            c.wait(p.commitEnd, "Reveal")
            self.assertEqual(inspect()[1], "")
            c.wait(p.revealEnd, "Analysis")
            self.assertEqual(inspect()[1], "missed_reveal")
