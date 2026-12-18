import itertools
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
from sklearn.metrics import f1_score, precision_score, recall_score

from ml import evaluate as ev
from ml import prepare


class EvaluationTests(unittest.TestCase):
    def test_transitive_blocks_exclude_services_and_unknowns(self):
        f = pd.DataFrame({"first_source": ["a", "b", "b", "x", "x", None, None],
                          "kind": ["nonservice"]*3 + ["service"]*2 + [None]*2})
        b = ev.blocks(f, pd.Series([1, 1, 2, 3, 4, 5, 6]))
        self.assertEqual(len(set(b[:3])), 1)
        self.assertEqual(len(set(b)), 5)

    def test_bootstrap_paired_and_repeatable(self):
        y = np.array([1, 1, 0, 0, 1, 0])
        b = np.array([0, 0, 1, 2, 3, 4])
        p = {ev.RULE: y, ev.FINAL: y.copy()}
        first = ev.bootstrap(y, p, b, 200)
        pd.testing.assert_frame_equal(first, ev.bootstrap(y, p, b, 200))
        self.assertEqual(first.iloc[-1][["low", "high"]].tolist(), [0., 0.])

    def test_perfect_ranking(self):
        m = ev.ranking_metrics([0, 1, 1, 0], [.2, .8, .7, .1])
        for value in m.values():
            self.assertAlmostEqual(value, 1.)

    def test_holdout_no_refit_or_cross_window_history(self):
        f, v, _ = ev.histories()
        ft = f.loc[f.split == "test"]
        cols = pd.Index(ev.read_json(prepare.OUTPUT / "summary.json")["columns"])
        with patch.object(prepare, "fit_preprocessor", side_effect=AssertionError):
            x = ev.test_features(ft, v, cols)
            own = ev.test_features(ft, v.loc[v.address.isin(ft.index)], cols)
        self.assertEqual(x.shape, (1200, 23))
        self.assertTrue(x.index.equals(ft.index))
        self.assertFalse(set(x) & {"label", "owner_id", "group", "scenario", "address"})
        pd.testing.assert_frame_equal(x, own)

    def test_rejects_non_validation_config(self):
        with patch.object(ev, "read_json", side_effect=[
                {"split": "validation"}, {"split": "test", "grouping": {}}]):
            with self.assertRaises(ValueError):
                ev.settings()


class ResultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = ev.read_json(ev.OUTPUT / "results.json")
        cls.rows = pd.read_csv(ev.OUTPUT / "predictions.csv").set_index("address")
        labels = pd.read_csv(prepare.DATA / "labels.csv").set_index("address")
        cls.truth = labels.loc[labels.split == "test"].sort_index()

    def test_test_addresses_and_frozen_predictions(self):
        rule, spec = ev.settings()
        self.assertTrue(self.rows.index.equals(self.truth.index))
        np.testing.assert_array_equal(self.rows.label, self.truth.label)
        self.assertEqual(self.result["validation"], spec)
        f = pd.read_csv(prepare.DATA / "features.csv").set_index("address").loc[self.rows.index]
        expected = f.kind.eq("nonservice") & f.first_source_size.ge(rule["k"])
        np.testing.assert_array_equal(self.rows.flag_Rule, expected)
        for name, choice in spec["best"].items():
            np.testing.assert_array_equal(self.rows["flag_" + name], self.rows[name] >= choice["threshold"])
        np.testing.assert_array_equal(self.rows["flag_" + ev.FINAL], self.rows.cluster >= 0)
        self.assertTrue((self.rows.flag_LR >= self.rows["flag_" + ev.FINAL]).all())

    def test_metrics_on_all_addresses(self):
        for name, m in self.result["metrics"].items():
            self.assertEqual(sum(m[key] for key in ["tp", "fp", "fn", "tn"]), len(self.truth))
            for key, metric in [("precision", precision_score), ("recall", recall_score), ("f1", f1_score)]:
                self.assertAlmostEqual(m[key], metric(self.truth.label, self.rows["flag_" + name]))

    def test_full_pair_denominator_and_noise(self):
        def pairs(s):
            return {p for _, g in s.groupby(s) for p in itertools.combinations(sorted(g.index), 2)}
        actual = pairs(self.truth.true_group_id)
        found = pairs(self.rows.cluster.loc[self.rows.cluster >= 0])
        m = self.result["grouping"]
        self.assertEqual((len(actual), len(found), len(actual & found)),
                         (m["true_pairs"], m["pred_pairs"], m["correct_pairs"]))
        self.assertAlmostEqual(m["pair_f1"], 2 * len(actual & found)/(len(actual) + len(found)))

    def test_control_and_error_totals(self):
        demo = self.truth.scenario.eq("demo30")
        self.assertEqual(demo.sum(), 30)
        by_source = pd.read_csv(ev.OUTPUT / "errors.csv")
        for name, value in self.result["demo30"].items():
            self.assertEqual(self.rows.loc[demo, "flag_" + name].sum(), value)
        for name, g in by_source.groupby("method"):
            for key in ["tp", "fp", "fn", "tn"]:
                self.assertEqual(g[key].sum(), self.result["metrics"][name][key])

    def test_plots_and_learning_endpoint(self):
        self.assertEqual(len(list((ev.OUTPUT / "figures").glob("*.png"))), 8)
        curve = pd.read_csv(ev.OUTPUT / "learning.csv")
        self.assertTrue(curve.rows.is_monotonic_increasing)
        self.assertEqual(curve.rows.iloc[-1], 3600)
        self.assertAlmostEqual(curve.validation.iloc[-1], self.result["validation"]["best"]["LR"]["f05"])
