import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from ml.prepare import (BASE, DATA, NUMERIC, SPLITS, build_features, check_splits,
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
        x = build_features(f, v)
        self.assertEqual(x.shared_hour_rate.tolist(), [1, 1, 0, 0, 0, 0, 0])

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
            for name, rows in zip(SPLITS, [3600, 1200, 1200]):
                x = pd.read_csv(folder / f"X_{name}.csv")
                addresses = pd.read_csv(folder / f"addresses_{name}.csv")
                self.assertEqual(x.shape, (rows, 19))
                self.assertEqual(addresses.address.nunique(), rows)
                self.assertTrue(np.isfinite(x.to_numpy()).all())
                self.assertEqual(list(x), summary["columns"])
                forbidden = {"label", "address", "split", "cutoff", "owner_id", "true_group_id",
                             "scenario", "choice", "support", "first_source", "vote_participation"}
                self.assertTrue(forbidden.isdisjoint(x))
                if name == "train":
                    np.testing.assert_allclose(x[NUMERIC].mean(), 0, atol=1e-9)
                    np.testing.assert_allclose(x[NUMERIC].std(ddof=0), 1, atol=1e-9)
