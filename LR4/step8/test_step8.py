import unittest

from . import OUT, N, fees, read, rows, stats, validate


class Costs(unittest.TestCase):
    def setUp(self):
        self.q = read(OUT / "quotes.json")["samples"]

    def test_publication_once(self):
        self.assertEqual(fees(12, 10, dict(l1_gas=3, base_wei=2)), (120, 30))

    def test_complete_pairs(self):
        with self.assertRaises(ValueError):
            validate(self.q[:-1])
        self.q[2]["arbitrum"]["height"] = self.q[1]["arbitrum"]["height"]
        with self.assertRaises(ValueError):
            validate(self.q)

    def test_price_comes_from_raw_result(self):
        self.q[1]["components"]["commitVote"]["l1_gas"] += 1
        with self.assertRaises(ValueError):
            validate(self.q)

    def test_calldata(self):
        self.q[2]["components"]["commitVote"]["payload_sha256"] = "changed"
        with self.assertRaises(ValueError):
            validate(self.q)

    def test_median_of_pair_differences(self):
        data = [
            dict(diff_wei=a - b) for a, b in zip([20, 25, 30, 35, 40], [1, 4, 10, 2, 3])
        ]
        self.assertEqual(stats(data)[0]["median"], 21)

    def test_exact_wei(self):
        m = 10**18
        s = stats([dict(cost_wei=m + i) for i in range(5)])[0]
        self.assertEqual((s["q1"], s["median"], s["q3"]), (m + 1, m + 2, m + 3))

    def test_actual_profile_and_month(self):
        self.assertEqual(N, 30000)
        for r in rows(self.q):
            self.assertEqual(
                (r["gas"], r["alternate_gas"], r["deploy_gas"]),
                (59657, 142077, 5239492),
            )
            self.assertEqual(r["month_diff_wei"], N * (r["l1_wei"] - r["l2_wei"]))
            self.assertEqual(
                r["month_l2_wei"],
                N * (r["gas"] * r["l2_base_wei"] + r["l2_publication_wei"]),
            )


if __name__ == "__main__":
    unittest.main()
