"""Optional integration test. Only the loss of the first batch receipt is simulated."""

import unittest
from unittest.mock import patch

from offchain import oracle
from offchain.chain import proposal, rpc, run
from offchain.step3 import local_anvil, send
from offchain.step4 import check_result, prepare


class RecoveryTest(unittest.TestCase):
    def test_resume_without_reapplying_confirmed_marks(self):
        run("forge", "build", "--quiet")
        with local_anvil() as url:
            dao, pid, sender, admin, _, _, registry = prepare(url)
            with self.assertRaisesRegex(ValueError, "Wrong oracle"):
                oracle.submit(url, dao, pid, admin)

            def drop_receipt(*args):
                receipt = send(*args)
                if args[3].startswith("submitMarks("):
                    raise ConnectionError("Lost receipt")
                return receipt

            with patch("offchain.oracle.send", side_effect=drop_receipt):
                with self.assertRaisesRegex(ConnectionError, "Lost receipt"):
                    oracle.submit(url, dao, pid, sender, batch_size=10)

            state = proposal(url, dao, pid)["analysis"]
            self.assertEqual(int(state["appliedCount"]), 10)
            self.assertFalse(state["completed"])
            print("Simulated lost receipt. Confirmed on-chain: 10/30")
            txs = oracle.submit(url, dao, pid, sender, batch_size=10)
            self.assertEqual(len(txs), 3)  # two more batches and completeAnalysis
            check_result(url, dao, pid, registry)
            block = rpc(url, "eth_blockNumber")
            self.assertEqual(oracle.submit(url, dao, pid, sender), [])
            self.assertEqual(rpc(url, "eth_blockNumber"), block)
