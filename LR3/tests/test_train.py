import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from sklearn.model_selection import ParameterGrid
from threadpoolctl import threadpool_limits

from ml import grouping, train


class TrainingTests(unittest.TestCase):
    def test_splits_and_address_order(self):
        x, y = train.load_split("train")
        v, z = train.load_split("validation")
        self.assertEqual((x.shape, v.shape), ((3600, 23), (1200, 23)))
        self.assertEqual((y.label.sum(), z.label.sum()), (720, 240))
        self.assertTrue(x.index.equals(y.index) and v.index.equals(z.index))
        self.assertTrue(x.index.intersection(v.index).empty)
        self.assertTrue({"group", "label", "address", "scenario"}.isdisjoint(x.columns))
        with self.assertRaises(ValueError):
            train.load_split("test")

    def test_corrupt_sidecar_or_features(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            for name in ("summary.json", "X_train.csv", "addresses_train.csv"):
                shutil.copy(train.STEP1 / name, path)
            file = path / "addresses_train.csv"
            pd.read_csv(file).iloc[::-1].to_csv(file, index=False)
            with self.assertRaisesRegex(ValueError, "Misaligned"):
                train.load_split("train", path)
            (path / "X_train.csv").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Changed"):
                train.load_split("train", path)

    def test_grid_sizes(self):
        fits = sum(len(ParameterGrid(grid)) for grid in train.GRIDS.values())
        self.assertEqual((fits, fits * len(train.THRESHOLDS)), (24, 192))
        self.assertEqual(sum(len(ParameterGrid(g)) for g in grouping.GRIDS.values()), 12)

        self.assertEqual(len(grouping.PROFILES), 3)
        self.assertEqual(train.THRESHOLDS, (.3, .4, .5, .6, .7, .8, .85, .9))

    def test_selection_priority(self):
        a = dict(precision=0.85, recall=0.70, f1=0.768, f05=0.815)
        b = dict(precision=0.79, recall=1.00, f1=0.883, f05=0.825)
        self.assertGreater(train.rank(a), train.rank(b))
        self.assertGreater(train.rank(b), train.rank(dict(precision=0.8, recall=0.6, f1=0.686, f05=0.75)))

    def test_f05_fallback_and_inclusive_threshold(self):
        y = np.array([1, 1, 0, 0, 0, 0])
        scores = np.array([.8, .45, .4, .2, .1, .12])
        high = train.evaluate(y, scores, .8)
        low = train.evaluate(y, scores, .4)
        self.assertEqual((high["tp"], high["fp"]), (1, 0))
        self.assertAlmostEqual(high["f05"], 5/6)
        self.assertAlmostEqual(low["f05"], 10/14)
        self.assertLess(high["f1"], low["f1"])
        self.assertGreater(train.rank(high), train.rank(low))

    @threadpool_limits.wrap(limits=1)
    def test_seed_and_thresholds(self):
        x, y = train.load_split("train")
        v, z = train.load_split("validation")
        grids = {"LR": {"C": [1]}, "RF": {"n_estimators": [10]}, "HGB": {"max_depth": [3]}}
        args = (x.iloc[:300], y.label.to_numpy()[:300], v, z.label.to_numpy())
        with patch.object(train, "GRIDS", grids):
            rows, best, probabilities = train.search(*args)
            repeat, _, _ = train.search(*args)
        self.assertEqual(rows, repeat)
        self.assertEqual(len(rows), 24)
        for name, chosen in best.items():
            self.assertEqual((probabilities[name] >= chosen["threshold"]).sum(), chosen["tp"] + chosen["fp"])

    def test_empty_sources_and_no_common_proposals(self):
        x = pd.DataFrame({"x": [0., 0.]}, index=["a", "b"])
        links = pd.DataFrame(columns=["address", "source"])
        votes = pd.DataFrame({"address": ["a", "b"], "proposal_id": [1, 2], "choice": [1, 1]})
        for weights in [(0., 1., 0.), (0., 0., 1.)]:
            d = grouping.distances(x, 1., links, votes, weights)
            np.testing.assert_array_equal(d, [[0, 1], [1, 0]])
        d = grouping.distances(x, 1., links, votes.iloc[:0])
        np.testing.assert_allclose(d, [[0., .85], [.85, 0.]])

    def test_shared_source_requires_distinct_addresses(self):
        links = pd.DataFrame({"address": list("aaabc"), "source": ["u", "u", "s", "s", None]})
        self.assertEqual(grouping.shared_links(links).address.tolist(), ["a", "b"])

    def test_shared_evidence_and_missing_history(self):
        x = pd.DataFrame({"x": [0., 0., 1.]}, index=["a", "b", "c"])
        links = pd.DataFrame({"address": ["a", "a", "b"], "source": ["s", "t", "s"]})
        votes = pd.DataFrame({"address": list("abab"), "proposal_id": [1, 1, 2, 2],
                              "choice": [1, 1, 1, 2]})
        d = grouping.distances(x, 1, links, votes)
        # a and b share one of two sources and agree on one of two votes.
        np.testing.assert_allclose(d, [[0, .425, 1], [.425, 0, 1], [1, 1, 0]])

    def test_noise_and_missed_pairs(self):
        truth = pd.DataFrame({"label": [1, 1, 1, 0, 0], "group": ["g", "g", "g", None, None]})
        pred = pd.Series([0, 0, -1, -1], index=[0, 1, 3, 4])
        m = grouping.group_metrics(truth, pred)
        self.assertEqual((m["true_pairs"], m["pred_pairs"], m["correct_pairs"]), (3, 1, 1))
        self.assertEqual((m["pair_f1"], m["fn"], m["marked"]), (0.5, 1, 2))

    def test_too_few_candidates(self):
        for method, grid in grouping.GRIDS.items():
            params = ParameterGrid(grid)[0]
            labels = grouping.cluster(method, params, np.zeros((2, 2)))
            self.assertEqual(labels.tolist(), [-1, -1])

    def test_thresholds_after_grouping(self):
        x = pd.DataFrame({"x": [0., 0., 0., 0.]}, index=list("abcd"))
        y = pd.DataFrame({"label": [1, 1, 1, 0], "group": ["g", "g", "g", None]}, index=x.index)
        links = pd.DataFrame({"address": x.index, "source": ["u", "u", "u", "v"]})
        votes = pd.DataFrame(columns=["address", "proposal_id", "choice"])
        chosen = dict(method="DBSCAN", profile="shared", params=dict(eps=.5, min_samples=3))
        rows = grouping.group_thresholds(x, np.array([.5, .3, .7, .1]), (.9, .5, .3), y,
                                         chosen, 1., links, votes)
        self.assertEqual(rows.candidates.tolist(), [3, 2, 0])
        self.assertEqual(rows.tp.tolist(), [3, 0, 0])
        self.assertEqual(rows.true_pairs.tolist(), [3, 3, 3])
        self.assertEqual(rows.pair_f1.tolist(), [1., 0., 0.])
