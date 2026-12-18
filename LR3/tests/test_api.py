"""HTTP tests against a new Anvil chain, independent of other runs."""
import hashlib
import json
import math
import shutil
import sqlite3
from contextlib import closing
import threading
import unittest
from http.client import HTTPConnection

from dapp.__main__ import sandbox
from dapp.api import ETHERS, serve
from oracle.decision import version


@unittest.skipUnless(shutil.which("anvil") and shutil.which("forge") and ETHERS.exists(),
                     "Install Anvil, Forge and run npm ci")
class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = cls.enterClassContext(sandbox())
        cls.http = cls.enterClassContext(serve(cls.app, 0))
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.http.shutdown)

    def req(self, path, payload=None, status=200, *, origin=None, raw=False):
        port = self.http.server_port
        c = HTTPConnection("127.0.0.1", port, timeout=20)
        try:
            if payload is None:
                c.request("GET", path)
            else:
                c.request("POST", path, json.dumps(payload),
                          {"Origin": origin or f"http://127.0.0.1:{port}", "Content-Type": "application/json"})
            r = c.getresponse()
            content = r.read()
            self.assertEqual(r.status, status, content[:200])
            return content if raw else json.loads(content)
        finally:
            c.close()

    def test_config(self):
        cfg = self.req("/api/config")
        self.assertEqual(cfg["chainId"], 31337)
        self.assertNotIn("PRIVATE_KEY", json.dumps(cfg))
        self.assertEqual(cfg["dao"], self.app.dao.address)

    def test_docs(self):
        self.assertIn(b"/api/decisions", self.req("/api/docs", raw=True))

    def test_decisions(self):
        rows = self.req("/api/decisions/1")["voters"]
        self.assertEqual(len(rows), 32)
        self.assertEqual(sum(bool(v["group"]) for v in rows), 10)

    def test_shap_all(self):
        d = self.req("/api/decisions/1")
        for r in d["voters"]:
            self.assertEqual(len(r["shap"]), 23)
            z = math.log(r["score"] / (1 - r["score"]))
            self.assertAlmostEqual(d["base"] + sum(r["shap"].values()), z, places=9)

    def test_shap_reference(self):
        d = self.req("/api/decisions/1")
        history = self.req("/api/input/1")["history"]
        r = d["voters"][0]
        x = history["matrix"][history["profiles"].index(r["profile"])]
        for i, k in enumerate(history["features"]):
            want = self.app.model["lr"]["coef"][i] * (x[i] - self.app.means[k])
            self.assertAlmostEqual(r["shap"][k], want)

    def test_input(self):
        p = self.app.dao.functions.getProposal(1).call()
        self.assertEqual(hashlib.sha256(self.req("/api/input/1", raw=True)).digest(), p.analysis.dataHash)

    def test_report(self):
        p = self.app.dao.functions.getProposal(1).call()
        self.assertEqual(hashlib.sha256(self.req("/api/report/1", raw=True)).digest(), p.analysis.reportHash)

    def test_model(self):
        self.assertEqual(self.req("/api/model/1", raw=True), version.MODEL.read_bytes())

    def test_altered_report(self):
        with closing(sqlite3.connect(self.app.folder / "oracle.sqlite")) as db:
            orig = db.execute("SELECT report FROM jobs").fetchone()[0]
            try:
                db.execute("UPDATE jobs SET report=?", (orig + b" ",))
                db.commit()
                self.req("/api/decisions/1", status=409)
            finally:
                db.execute("UPDATE jobs SET report=?", (orig,))
                db.commit()

    def test_rpc(self):
        out = self.req("/api/rpc", {"method": "eth_chainId", "params": []})
        self.assertEqual(int(out["result"], 16), 31337)

    def test_unknown(self):
        self.req("/api/report/456", status=404)

    def test_empty(self):
        self.req("/api/rpc", {}, 400)

    def test_refuse_arbitrary_method(self):
        self.req("/api/rpc", {"method": "anvil_reset", "params": []}, 403)

    def test_refuse_transfer(self):
        self.req("/api/rpc", {"method": "eth_sendTransaction", "params": [{"value": "0x1"}]}, 403)

    def test_origin(self):
        self.req("/api/advance", {"id": 1}, 403, origin="https://example.org")

    def test_wrong_phase(self):
        self.req("/api/advance", {"id": 1}, 409)

    def test_traversal(self):
        for name in ("/.env", "/../.env", "/api/input/../.env", "/oracle.sqlite"):
            self.req(name, status=404)
