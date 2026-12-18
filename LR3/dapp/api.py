"""Local teaching API. Only named files and the temporary Anvil node are exposed."""
import json
import math
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pandas as pd
from web3 import Web3
from eth_utils import function_abi_to_4byte_selector

from oracle.decision import ROOT, LR2, prepare, sha, version

STATIC = Path(__file__).parent / "static"
ETHERS = ROOT / "node_modules/ethers/dist/ethers.umd.min.js"
ASSETS = {"/": STATIC / "index.html", "/app.js": STATIC / "app.js",
          "/style.css": STATIC / "style.css", "/ethers.js": ETHERS,
          "/api/docs": STATIC / "api.txt"}
READS = {"eth_call", "eth_chainId", "eth_blockNumber", "eth_getLogs", "eth_getTransactionReceipt",
         "eth_getBlockByNumber"}
WRITE = {"dao": {"propose", "commitVote", "revealVote", "finalize", "execute"}, "treasury": {"claim"}}


class Error(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message


def background(model):
    path = prepare.OUTPUT / "X_train.csv"
    summary = prepare.OUTPUT / "summary.json"
    if not path.exists() or not summary.exists():
        prepare.prepare()
    expected = version.read(summary)["splits"]["train"]["sha256"]
    if sha(path.read_bytes()) != "0x" + expected:
        raise ValueError("Training background mismatch. Run python -m ml.prepare")
    x = pd.read_csv(path)
    if list(x) != model["features"] or len(x) != 3600 or not x.notna().all().all():
        raise ValueError("Run python -m ml.prepare to rebuild X_train.csv")
    return x.mean().to_dict()


def explain(report, model, means):
    """Exact interventional SHAP for an additive linear logit, training background."""
    offset = {k: w * means[k] for k, w in zip(model["features"], model["lr"]["coef"], strict=True)}
    base = model["lr"]["intercept"] + sum(offset.values())
    rows = []
    for r in report["scores"]:
        phi = {k: r["contributions"][k] - value for k, value in offset.items()}
        prob = 1 / (1 + math.exp(-(base + sum(phi.values()))))
        if abs(prob - r["score"]) > 1e-9:
            raise Error(409, "Порушено адитивність SHAP")
        rows.append(dict(voter=r["voter"], profile=r["profile"], score=r["score"],
                         group=r["groupId"], candidate=r["candidate"], shap=phi))
    return dict(base=base, threshold=report["threshold"], voters=rows)


def artifacts(folder, data_hash, report_hash):
    with closing(sqlite3.connect(folder / "oracle.sqlite")) as db:
        row = db.execute("SELECT snapshot, report FROM jobs WHERE data_hash=? AND report_hash=?",
                         (data_hash, report_hash)).fetchone()
    if not row:
        raise Error(404, "Знімок оракула відсутній")
    if sha(row[0]) != data_hash or sha(row[1]) != report_hash:
        raise Error(409, "SHA-256 файлу не збігається із записом DAO")
    return row


class App:
    def __init__(self, web3, dao, registry, folder, accounts):
        self.w, self.dao, self.registry, self.folder = web3, dao, registry, folder
        self.model = version.load_model(version.MODEL, version.release_hash())
        self.means = background(self.model)
        cfg = version.read(folder / "contracts.json")
        names = dict(dao="DAOGovernance", registry="SybilRegistry", treasury="Treasury")
        cfg["abi"] = {k: version.read(LR2 / "out" / (n + ".sol") / (n + ".json"))["abi"]
                      for k, n in names.items()}
        self.cfg = dict(cfg, accounts=accounts, rpc=web3.provider.endpoint_uri,
                        run=folder.name, trainSize=3600)
        self.senders = {a["address"].lower() for a in accounts}
        self.allowed = {}
        for key, methods in WRITE.items():
            f = web3.eth.contract(abi=cfg["abi"][key]).functions
            self.allowed[cfg[key].lower()] = {Web3.to_hex(function_abi_to_4byte_selector(getattr(f, name).abi)) for name in methods}

    def get(self, path):
        if path == "/api/config":
            return self.cfg
        m = re.fullmatch(r"/api/(decisions|input|report|model)/([1-9][0-9]{0,8})", path)
        if not m:
            raise Error(404, "Ресурс не знайдено")
        kind, pid = m[1], int(m[2])
        dao = self.dao.functions
        if pid > dao.proposalCount().call():
            raise Error(404, "Пропозицію не знайдено")
        p = dao.getProposal(pid).call()
        if not p.analysis.completed:
            raise Error(409, "Аналіз ще не завершено")
        model_hash = self.registry.functions.modelHash(p.modelVersion).call()
        raw = version.MODEL.read_bytes()
        if Web3.to_hex(p.modelVersion) != version.VERSION_ID or sha(raw) != Web3.to_hex(model_hash):
            raise Error(409, "Версія або хеш моделі не збігаються з реєстром")
        if kind == "model":
            return raw
        data, report = artifacts(self.folder, Web3.to_hex(p.analysis.dataHash),
                                 Web3.to_hex(p.analysis.reportHash))
        if kind != "decisions":
            return data if kind == "input" else report
        obj = json.loads(report)
        if (obj["proposalId"], obj["dao"], obj["chainId"], obj["modelHash"], obj["dataHash"]) != (
                pid, self.dao.address.lower(), 31337, sha(raw), sha(data)):
            raise Error(409, "Звіт належить іншому голосуванню")
        return explain(obj, self.model, self.means)

    def post(self, path, obj):
        if path == "/api/advance":
            pid = obj["id"]
            if type(pid) is not int or pid != self.dao.functions.proposalCount().call():
                raise Error(400, "Оберіть останню пропозицію")
            p = self.dao.functions.getProposal(pid).call()
            state = self.dao.functions.state(pid).call()
            target = {0: p.commitEnd, 1: p.revealEnd, 4: p.readyAt}.get(state)
            if not target or target <= self.w.eth.get_block("latest").timestamp:
                raise Error(409, "Немає періоду очікування")
            self.w.manager.request_blocking("evm_setNextBlockTimestamp", [target])
            self.w.manager.request_blocking("evm_mine", [])
            return {"timestamp": target}
        if path != "/api/rpc":
            raise Error(404, "Ресурс не знайдено")
        method, params = obj["method"], obj["params"]
        if not isinstance(params, list):
            raise Error(400, "Некоректні параметри")
        if method == "eth_sendTransaction" and len(params) == 1:
            tx = params[0]
            if (not isinstance(tx, dict) or set(tx) != {"from", "to", "data"}
                    or tx["from"].lower() not in self.senders
                    or tx["data"][:10] not in self.allowed.get(tx["to"].lower(), set())):
                raise Error(403, "Цей виклик недоступний для локального гаманця")
            params = [dict(tx, gas=hex(2000000))]
        elif method not in READS:
            raise Error(403, "Метод RPC заборонено")
        reply = self.w.provider.make_request(method, params)
        if "error" in reply:
            raise Error(409, "Вузол відхилив запит. Перевірте фазу та права гаманця.")
        return {"result": reply["result"]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, obj, mime="application/json"):
        raw = obj if isinstance(obj, bytes) else json.dumps(obj, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def handle_api(self):
        host = "127.0.0.1:" + str(self.server.server_port)
        try:
            if self.headers.get("Host") != host:
                raise Error(403, "Використайте локальну адресу сервера")
            if self.command == "POST":
                if self.headers.get("Origin") != "http://" + host:
                    raise Error(403, "Запит з іншого сайту відхилено")
                n = int(self.headers.get("Content-Length", 0))
                if not 0 < n <= 32768 or self.headers.get_content_type() != "application/json":
                    raise Error(400, "Очікується невеликий JSON")
                obj = self.server.app.post(self.path, json.loads(self.rfile.read(n)))
            elif self.path in ASSETS:
                path = ASSETS[self.path]
                mime = {".js": "text/javascript", ".css": "text/css", ".html": "text/html", ".txt": "text/plain"}
                return self.respond(200, path.read_bytes(), mime[path.suffix])
            else:
                obj = self.server.app.get(self.path)
            self.respond(200, obj)
        except Error as e:
            self.respond(e.status, {"error": e.message})
        except (TypeError, KeyError, AttributeError, ValueError):
            self.respond(400, {"error": "Некоректний формат запиту"})
        except Exception:
            self.respond(503, {"error": "Перевірте доступність Anvil та файлів оракула"})

    do_GET = do_POST = handle_api


def serve(app, port):
    http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    http.app = app
    return http
