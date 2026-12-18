"""Offline checks. The real Anvil round trip is run by python -m ml.register."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from scipy.special import expit

from ml import register, train, version


class VersionTests(unittest.TestCase):
    def test_exact_bytes_and_version_id(self):
        model = version.load_model(version.MODEL, version.release_hash())
        key = bytes.fromhex(version.VERSION_ID[2:])
        self.assertEqual(len(key), 32)
        self.assertEqual(key.rstrip(b"\0").decode("ascii"), model["version"])
        self.assertEqual(len(model["features"]), len(model["lr"]["coef"]))
        self.assertEqual(len(set(model["features"])), 23)

    def test_changed_byte_and_windows_newlines(self):
        data = version.MODEL.read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "copy.json"
            for modified in (data[:-1] + b" ", data.replace(b"\n", b"\r\n")):
                path.write_bytes(modified)
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    version.load_model(path, version.release_hash())

    def test_other_version_rejected_even_with_its_own_digest(self):
        model = version.read(version.MODEL)
        model["version"] = "other"
        data = json.dumps(model).encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "other.json"
            path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "version"):
                version.load_model(path, hashlib.sha256(data).hexdigest())

    def test_validation_matches_step3(self):
        model = version.load_model(version.MODEL, version.release_hash())
        x, _ = train.load_split("validation")
        self.assertEqual(list(x), model["features"])
        lr = model["lr"]
        scores = expit(x.to_numpy() @ lr["coef"] + lr["intercept"])
        expected = pd.read_csv(train.OUTPUT / "scores.csv").LR
        np.testing.assert_allclose(scores, expected, atol=1e-7, rtol=0)
        self.assertEqual(int((scores >= lr["threshold"]).sum()), 83)

    def test_settings_match_selection(self):
        model = version.read(version.MODEL)
        spec = version.read(train.OUTPUT / "selection.json")
        for key in ("threshold", "params"):
            self.assertEqual(model["lr"][key], spec["best"]["LR"][key])
        for key in ("method", "params"):
            self.assertEqual(model["grouping"][key], spec["grouping"][key])
        self.assertTrue(model["grouping"]["shared_only"])
        np.testing.assert_allclose(model["grouping"]["weights"], spec["weights"])
        self.assertAlmostEqual(model["grouping"]["scale"], spec["scale"])

    def test_reject_other_chain_and_other_client(self):
        for values in (["0xaa36a7"], ["0x7a69", "OtherClient"]):
            with patch.object(register, "rpc", side_effect=values), self.assertRaises(ValueError):
                register.check_network()

    def test_check_never_deploys(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(register, "check_network"), \
                patch.object(register, "STATE", Path(folder) / "missing.json"), \
                patch.object(register, "send") as send:
            with self.assertRaisesRegex(ValueError, "No local registry"):
                register.run(check=True)
            send.assert_not_called()
