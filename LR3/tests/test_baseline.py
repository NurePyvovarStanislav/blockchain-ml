import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from ml import baseline


class BaselineTests(unittest.TestCase):
    def test_threshold_includes_equal_size(self):
        x = pd.DataFrame({"kind": ["nonservice"] * 3, "first_source_size": [1, 2, 3]})
        self.assertEqual(baseline.predict(x, 2).tolist(), [0, 1, 1])
        self.assertEqual(baseline.predict(x, 3).tolist(), [0, 0, 1])

    def test_services_and_unknowns(self):
        x = pd.DataFrame({"kind": ["service", None, "nonservice", "nonservice"],
                          "first_source_size": [8, 10, None, 4]})
        self.assertEqual(baseline.predict(x, 3).tolist(), [0, 0, 0, 1])
        self.assertEqual(baseline.predict(x, 3, include_services=True).tolist(), [1, 0, 0, 1])

    def test_metrics(self):
        y = pd.Series([1, 1, 1, 0, 0])
        m = baseline.metrics(y, pd.Series([1, 0, 0, 1, 0]))
        self.assertEqual((m["tp"], m["fp"], m["fn"], m["tn"]), (1, 1, 2, 1))
        self.assertEqual((m["precision"], m["recall"], m["f1"]), (0.5, 1/3, 0.4))

    def test_no_candidates(self):
        m = baseline.metrics(pd.Series([1, 0]), pd.Series([0, 0]))
        self.assertEqual((m["precision"], m["recall"], m["f1"]), (0, 0, 0))

    def test_address_alignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = baseline.STEP1 / "addresses_validation.csv"
            path = folder / source.name
            reversed_rows = pd.read_csv(source).iloc[::-1]
            reversed_rows.to_csv(path, index=False)
            x, y = baseline.validation_data(step1=folder)
            self.assertEqual(x.index.tolist(), reversed_rows.address.tolist())
            self.assertTrue(x.index.equals(y.index))
            self.assertEqual((len(y), int(y.sum())), (1200, 240))
            m = baseline.metrics(y, baseline.predict(x, 3))
            self.assertEqual((m["tp"], m["fp"]), (94, 233))
            reversed_rows.iloc[1:].to_csv(path, index=False)
            with self.assertRaisesRegex(ValueError, "addresses"):
                baseline.validation_data(step1=folder)

    def test_validation_result(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(baseline, "OUTPUT", Path(tmp)):
            with contextlib.redirect_stdout(io.StringIO()):
                baseline.main()
            report = json.loads((Path(tmp) / "baseline.json").read_bytes())
            self.assertEqual(report["split"], "validation")
            self.assertEqual(len(report["results"]), 4)
            best = report["selected"]
            self.assertEqual((best["k"], best["include_services"]), (3, False))
            self.assertEqual((best["tp"], best["fp"], best["fn"], best["tn"]),
                             (94, 233, 146, 727))
