import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from ml.prepare import (BASE, DATA, NUMERIC, SOURCE, SPLITS, build_features, check_splits,
                        fit_preprocessor, prepare, transform, verify_files)


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.f = pd.DataFrame({
            "split": SPLITS, "cutoff": [i * 86400 for i in (90, 200, 310)],
            "first_source": ["s1", "s2", "s3"],
        }, index=["a", "b", "c"])
        self.ids = self.f[["split", "cutoff"]].copy()
        self.ids["owner_id"] = ["u1", "u2", "u3"]
        self.ids["true_group_id"] = ["g1", "g2", None]
        self.tx = pd.DataFrame(dict(tx_id=[1], address=["a"], timestamp=[10],
                                    direction=["in"], counterparty=["s1"]))
        self.votes = pd.DataFrame(dict(address=["a"], proposal_id=[1], created=[10]))
        self.proposals = pd.DataFrame(dict(split=["train"], start=[0], end=[30]), index=[1])

    def check(self):
        check_splits(self.f, self.ids, self.tx, self.votes, self.proposals)

    def test_group_isolation(self):
        self.check()
        for frame, field in [(self.ids, "owner_id"), (self.ids, "true_group_id"),
                             (self.f, "first_source")]:
            with self.subTest(field=field):
                old = frame.loc["b", field]
                frame.loc["b", field] = frame.loc["a", field]
                with self.assertRaisesRegex(ValueError, "Cross-split"):
                    self.check()
                frame.loc["b", field] = old

    def test_exclusive_cutoff(self):
        self.tx.loc[0, "timestamp"] = self.f.loc["a", "cutoff"]
        with self.assertRaisesRegex(ValueError, "out-of-window"):
            self.check()

    def test_unfinished_proposal(self):
        self.proposals.loc[1, "end"] = self.f.loc["a", "cutoff"] + 1
        with self.assertRaisesRegex(ValueError, "historical vote"):
            self.check()

    def test_shared_hour_excludes_services_and_unknowns(self):
        f = pd.DataFrame(1, index=list("abcdefg"), columns=BASE)
        f["kind"] = ["nonservice"] * 3 + ["service"] * 2 + [None] * 2
        f["first_source"] = ["p", "p", "p", "s", "s", None, None]
        v = pd.DataFrame({"address": f.index, "proposal_id": 1, "created": [0, 3599, 3600, 1, 2, 1, 2]})
        v["choice"] = 1
        v["delay_hours"] = v.created / 3600
        x = build_features(f, v)
        self.assertEqual(x.shared_hour_rate.tolist(), [1, 1, 0, 0, 0, 0, 0])

    def test_source_pairs_and_delay(self):
        f = pd.DataFrame(1, index=list("abc"), columns=BASE)
        f["kind"] = "nonservice"
        f["first_source"] = "s"
        f["amount_median"] = np.exp([0., 1., 2.])
        v = pd.DataFrame({"address": list("abca"), "proposal_id": [1, 1, 1, 2],
                          "choice": [1, 1, 2, 2], "created": [0, 3600, 7200, 100000],
                          "delay_hours": [0., 1., 2., 28.]})
        x = build_features(f, v)
        # Three unordered pairs, one agreement. The solo vote contributes nothing.
        np.testing.assert_allclose(x.source_vote_agreement, 1/3)
        np.testing.assert_allclose(x.source_delay_std, np.sqrt(2/3))
        np.testing.assert_allclose(x.source_amount_std, 1.)
        self.assertTrue(x.large_nonservice.eq(1).all())

    def test_service_unknown_and_isolated_have_no_group(self):
        f = pd.DataFrame(1, index=list("abcdefghi"), columns=BASE)
        f["kind"] = ["service"] * 3 + ["unknown"] * 3 + ["nonservice"] * 3
        f["first_source"] = ["s"] * 3 + ["u"] * 3 + [None, "p", "q"]
        v = pd.DataFrame({"address": f.index, "proposal_id": 1, "created": 42,
                          "choice": 1, "delay_hours": 1.})
        x = build_features(f, v)
        self.assertTrue(x[SOURCE].isna().all().all())
        self.assertTrue(x.large_nonservice.eq(0).all())
        self.assertTrue(x.shared_hour_rate.eq(0).all())

    def test_separate_windows(self):
        f = pd.DataFrame(1, index=["a", "b"], columns=BASE)
        f["kind"], f["first_source"] = "nonservice", "p"
        f["split"] = ["train", "validation"]
        v = pd.DataFrame({"address": f.index, "proposal_id": 1, "created": 42,
                          "choice": 1, "delay_hours": 1.})
        with self.assertRaisesRegex(ValueError, "one split"):
            build_features(f, v)
        # An unrelated validation vote cannot influence a training address.
        x = build_features(f.iloc[:1], v)
        self.assertTrue(x[SOURCE].isna().all().all())

    def test_train_only_imputation_and_scaling(self):
        train = pd.DataFrame({col: [1., 3., np.nan] for col in NUMERIC})
        params = fit_preprocessor(train)
        held_out = train.copy()
        held_out["age_days"] = [1000., np.nan, 2.]
        x = transform(held_out, params)
        self.assertEqual(x.age_days.iloc[1], 0)
        self.assertGreater(x.age_days.iloc[0], 100)
        self.assertEqual(params, fit_preprocessor(train))

    def test_corrupt_file(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "manifest.json").write_text('{"files":{"features.csv":"bad"}}')
            (folder / "features.csv").write_text("changed")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                verify_files(folder)

    def test_repeated_run_and_output_schema(self):
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stdout(io.StringIO()):
            folder = Path(temp)
            prepare(DATA, folder)
            expected = {p.name: p.read_bytes() for p in folder.iterdir()}
            prepare(DATA, folder)
            self.assertEqual(expected, {p.name: p.read_bytes() for p in folder.iterdir()})
            summary = json.loads((folder / "summary.json").read_bytes())
            self.assertEqual(set(summary["splits"]), {"train", "validation"})
            self.assertEqual(len(expected), 6)
            for name, rows in [("train", 3600), ("validation", 1200)]:
                x = pd.read_csv(folder / f"X_{name}.csv")
                addresses = pd.read_csv(folder / f"addresses_{name}.csv")
                self.assertEqual(x.shape, (rows, 23))
                self.assertEqual(addresses.address.nunique(), rows)
                self.assertTrue(np.isfinite(x.to_numpy()).all())
                self.assertEqual(list(x), summary["columns"])
                forbidden = {"label", "address", "split", "cutoff", "owner_id", "true_group_id",
                             "scenario", "choice", "support", "first_source", "vote_participation"}
                self.assertTrue(forbidden.isdisjoint(x))
                if name == "train":
                    np.testing.assert_allclose(x[NUMERIC].mean(), 0, atol=1e-9)
                    np.testing.assert_allclose(x[NUMERIC].std(ddof=0), 1, atol=1e-9)
