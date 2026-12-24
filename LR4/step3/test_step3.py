import unittest
import pandas as pd
from oracle.decision import Refused
from .load import PARTS, parallel
from .scenario import partition
from .summary import PUBLIC, quantiles, wave, validate


class Timing(unittest.TestCase):
    def test_overlap_clipping(self):
        t = partition(
            0,
            100,
            [
                ("rpc", -5, 30),
                ("oracle", 20, 75),
                ("oracle_rpc", 25, 35),
                ("ml", 30, 45),
                ("storage", 45, 50),
                ("poll", 60, 90),
                ("advance", 99, 120),
            ],
        )
        self.assertEqual(
            {k: round(v * 1e9) for k, v in t.items()},
            dict(
                advance=1,
                ml=15,
                storage=5,
                oracle_rpc=5,
                oracle=30,
                rpc=20,
                api=0,
                poll=15,
                ui=9,
            ),
        )

    def test_duplicate_spans_do_not_inflate_wall(self):
        rows = [("rpc", 40, 75)] * 5
        t = partition(10, 110, rows)
        self.assertAlmostEqual(t["rpc"] * 1e9, 35)
        self.assertAlmostEqual(sum(t.values()) * 1e9, 100)

    def test_timeout_counts_in_duration(self):
        rows = pd.DataFrame(
            [
                dict(
                    status=state,
                    value=dt,
                    **{k: dt if k == "queue_ms" else 0 for k in PARTS},
                )
                for dt, state in [(10, "OK"), (20, "OK"), (100, "ERROR")]
            ]
        )
        result = wave(rows)
        self.assertEqual(result["rate"], 20)
        self.assertEqual(result["p50_ms"], 15)
        self.assertEqual(result["p95_ms"], 19.5)
        self.assertAlmostEqual(result["errors_pct"], 100 / 3)

    def test_invalid_phase_sum(self):
        r = dict(status="OK", value=10, **dict.fromkeys(PARTS, 5.0))
        with self.assertRaises(Refused):
            wave(pd.DataFrame([r]))

    def test_no_valid_response(self):
        with self.assertRaises(Refused):
            wave(pd.DataFrame([dict(status="ERROR", value=1)]))

    def test_five_repeats(self):
        self.assertEqual(
            list(quantiles(pd.Series([30, 5, 16, 10, 8])).values()), [5, 8, 10, 16, 30]
        )

    def test_barrier_and_error_redaction(self):
        def fail(*_):
            raise TimeoutError("sensitive data")

        rows = parallel(1, "read", 10, 1, fail)
        self.assertEqual(len({r["utc"] for r in rows}), 1)
        self.assertEqual({r["error"] for r in rows}, {"TimeoutError"})
        self.assertNotIn("sensitive", str(rows))

    def test_public_files(self):
        self.assertTrue(
            all(
                name.endswith((".csv", ".json", ".png")) and "/" not in name
                for name in PUBLIC
            )
        )
        self.assertEqual(len(set(PUBLIC)), len(PUBLIC))

    def test_vote_control(self):
        with self.assertRaises(Refused):
            validate(pd.DataFrame({"repeat": [1, 2, 3, 4, 4]}), pd.DataFrame())


if __name__ == "__main__":
    unittest.main()
