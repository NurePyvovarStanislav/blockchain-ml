"""Fast checks, without Anvil or generated outputs."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np
import pandas as pd
from ml import baseline, evaluate, grouping, version

from . import FINAL, ROOT, SEEDS
from .common import sha
from .quality import paired
from .registry import group_sets, verify_model
from .sensitivity import flip, nested
from .speed import measure
from .summary import PUBLIC, fill_nfr, requirements


class Step4Test(unittest.TestCase):
    def test_blocks_and_service_exclusion(self):
        f = pd.DataFrame(
            {
                "kind": ["nonservice"] * 3 + ["service"] * 2 + ["unknown"] * 2,
                "first_source": ["a", "b", "b", "s", "s", None, None],
                "first_source_size": [1, 2, 2, 9, 9, 9, 9],
            }
        )
        g = evaluate.blocks(f, pd.Series([1, 1, 2, 3, 4, 5, 6]))
        self.assertEqual(len(set(g[:3])), 1)
        self.assertEqual(len(set(g)), 5)
        self.assertEqual(baseline.predict(f, 3).sum(), 0)

    def test_missed_pairs_and_noise(self):
        truth = pd.DataFrame({"group": ["a", "a", "a", None, None], "label": [1, 1, 1, 0, 0]})
        m = grouping.group_metrics(truth, pd.Series([1, 1, -1, -1, -1]))
        self.assertEqual((m["correct_pairs"], m["pred_pairs"], m["true_pairs"]), (1, 1, 3))
        self.assertEqual(m["pair_f1"], 0.5)

    def test_paired_matches_lr3(self):
        y = np.array([1, 0, 0, 1, 1, 0])
        g = np.array([0, 1, 1, 2, 2, 3])
        flags = {FINAL: y > 0, "Rule": np.array([1, 1, 0, 1, 0, 0], bool)}
        saved = paired(y, flags, g, 100)
        expected = evaluate.bootstrap(y, flags, g, 100).iloc[-1]
        np.testing.assert_allclose(saved.delta.quantile([0.025, 0.975]), [expected.low, expected.high])
        flags["Rule"] = flags[FINAL]
        self.assertTrue(paired(y, flags, g, 100).delta.eq(0).all())

    def test_noise_nested_and_history_immutable(self):
        votes = pd.DataFrame({"choice": [1, 2] * 10, "created": range(20)})
        before = votes.copy()
        order = np.random.default_rng(2).permutation(20)
        last = set()
        for pct in (0, 10, 20, 30):
            frame, idx = flip(votes, order, pct)
            self.assertTrue(last.issubset(idx))
            self.assertEqual(len(idx), pct // 5)
            self.assertEqual(set(frame.index[frame.choice != votes.choice]), set(idx))
            self.assertTrue(frame.created.equals(votes.created))
            last = set(idx)
        pd.testing.assert_frame_equal(before, votes)

    def test_learning_masks_keep_whole_blocks(self):
        g = np.repeat(np.arange(10), np.arange(1, 11))
        for seed in SEEDS:
            old = np.zeros(len(g), bool)
            for pct, count, mask in nested(g, seed):
                self.assertTrue(mask[old].all())
                self.assertEqual(len(set(g[mask])), count)
                self.assertFalse(set(g[mask]) & set(g[~mask]))
                old = mask
            self.assertTrue(old.all())

    def test_timed_path_matches_release(self):
        model = version.load_model(version.MODEL, version.release_hash())
        f, v, _ = evaluate.histories()
        raw = evaluate.raw_features(f[f.split == "test"], v)
        links, votes = grouping.history(raw.index)
        result, clusters = measure(model, raw, links, votes)
        ref = version.predict(model, raw, links, votes)
        pd.testing.assert_series_equal(clusters, ref.cluster, check_names=False)
        self.assertEqual(result["marked"], 69)
        self.assertAlmostEqual(
            sum(v for k, v in result.items() if k.endswith("_s") and k != "total_s"), result["total_s"]
        )

    def test_group_membership_ignores_local_ids(self):
        a = group_sets(pd.Series([-1, 0, 0, 1, 1]))
        self.assertEqual(a, group_sets(pd.Series([-1, 2, 2, 0, 0])))
        self.assertNotEqual(a, group_sets(pd.Series([-1, 0, 1, 0, 1])))
        self.assertEqual(len(a), 2)

    def test_hash_and_version_are_checked(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "model.json"
            path.write_bytes(b'{"version":"v2"}')
            digest = sha(path.read_bytes())
            self.assertEqual(verify_model(path, "v2", digest)["version"], "v2")
            with self.assertRaises(ValueError):
                verify_model(path, "v1", digest)
            path.write_bytes(path.read_bytes() + b" ")
            with self.assertRaises(ValueError):
                verify_model(path, "v2", digest)

    def test_nfr_limits_and_preservation(self):
        m = SimpleNamespace(
            f1=0.80,
            precision=0.85,
            recall=0.70,
            pair_f1=0.65,
            tp=70,
            fn=30,
            correct_pairs=65,
            true_pairs=100,
        )
        checks = requirements(m, 30)
        self.assertTrue(all(v[1] for v in checks.values()))
        m.recall = 0.69
        m.pair_f1 = 0.64999
        self.assertFalse(any(v[1] for v in requirements(m, 30.00001).values()))
        original = pd.read_csv(ROOT / "nfr.csv", dtype=str, keep_default_na=False)
        new = fill_nfr(original, checks)
        keep = ~original.iloc[:, 0].isin(checks)
        pd.testing.assert_frame_equal(new.loc[keep], original.loc[keep])
        pd.testing.assert_frame_equal(new.iloc[:, :5], original.iloc[:, :5])

    def test_archive_is_allowlisted(self):
        self.assertEqual(len(PUBLIC), len(set(PUBLIC)))
        for name in PUBLIC:
            self.assertEqual(Path(name).name, name)
            self.assertIn(Path(name).suffix, (".png", ".csv", ".json"))
