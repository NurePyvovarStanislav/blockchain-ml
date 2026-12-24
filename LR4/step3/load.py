"""E03. Every connection targets the two loopback ports owned by this process."""

import copy
import http.client
import json
import random
import secrets
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse

from eth_abi import encode
from eth_account import Account
from web3 import Web3

from dapp import api
from oracle import chain, demo
from oracle.decision import require
from . import OUTPUT
from .common import clock, fixture, server, from_ns, csv_save, environment

LEVELS = (10, 50, 100, 200)
URL = "/api/decisions/1"
LOCAL = threading.local()
MS = 1_000_000
PARTS = (
    "dispatch_ms",
    "queue_ms",
    "web3_ms",
    "sql_ms",
    "api_ms",
    "return_ms",
    "submit_ms",
    "receipt_ms",
)


def parallel(port, mode, n, rep, fn, pid=1):
    anchor = time.time() - clock() / 1e9

    def begin():
        nonlocal start
        start = clock()

    start = 0
    barrier = threading.Barrier(n, action=begin, timeout=60)

    def client(i):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        row = dict(
            experiment="E03",
            condition=mode,
            clients=n,
            repeat=rep,
            client=i,
            proposal=pid,
            metric="latency",
            unit="ms",
            status="OK",
            error="",
            network="Anvil",
            method="GET",
            tx_hash="",
            block="",
            gasUsed="",
            **dict.fromkeys(PARTS, 0.0),
        )
        barrier.wait()
        sent = clock()
        try:
            end = fn(c, i, row, sent)
        except Exception as error:
            end = clock()
            row.update(status="ERROR", error=type(error).__name__)
        finally:
            c.close()
        row.update(
            utc=from_ns(start, anchor),
            sent_utc=from_ns(sent, anchor),
            end_utc=from_ns(end, anchor),
            value=(end - start) / MS,
            dispatch_ms=(sent - start) / MS,
        )
        return row

    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(client, range(n)))


def web3_call(obj, method, cache=None):
    def build(*args):
        def call():
            if cache is not None:
                return cache
            t = clock()
            result = getattr(obj.functions, method)(*args).call()
            LOCAL.web3 += clock() - t
            return result

        return SimpleNamespace(call=call)

    return build


def connect(*args, **kwargs):
    # Includes opening, selecting, fetching and closing, excludes SHA and JSON.
    t = clock()

    class SQL(sqlite3.Connection):
        def close(self):
            super().close()
            LOCAL.sql += clock() - t

    return sqlite3.connect(*args, factory=SQL, **kwargs)


@contextmanager
def reader(original, mode, body):
    app = copy.copy(original)
    cached = mode == "cache"
    dao, reg = app.dao, app.registry
    proposal = dao.functions.getProposal(1).call()

    def field(obj, name, *args):
        saved = getattr(obj.functions, name)(*args).call() if cached else None
        return web3_call(obj, name, saved)

    app.dao = SimpleNamespace(
        address=dao.address,
        functions=SimpleNamespace(
            proposalCount=field(dao, "proposalCount"),
            getProposal=field(dao, "getProposal", 1),
        ),
    )
    app.registry = SimpleNamespace(
        functions=SimpleNamespace(
            modelHash=field(reg, "modelHash", proposal.modelVersion)
        )
    )
    times = {}

    class Handler(api.Handler):
        def do_GET(self):
            LOCAL.client = int(self.headers["X-Client"])
            LOCAL.start = clock()
            LOCAL.sql = LOCAL.web3 = 0
            super().do_GET()

    def get(path):
        obj = api.App.get(app, path)
        times[LOCAL.client] = (LOCAL.start, clock(), LOCAL.web3, LOCAL.sql)
        return obj

    app.get = get
    backlog = ThreadingHTTPServer.request_queue_size if mode == "read" else 256
    with (
        patch.object(ThreadingHTTPServer, "request_queue_size", backlog),
        patch.object(api, "sqlite3", SimpleNamespace(connect=connect)),
        server(app, Handler) as port,
    ):

        def query(c, i, row, sent):
            c.request("GET", URL, headers={"X-Client": str(i)})
            r = c.getresponse()
            raw = r.read()
            end = clock()
            require(r.status == 200 and raw == body, "Wrong decision bytes")
            a, b, rpc, sql = times[i]
            row.update(
                queue_ms=(a - sent) / MS,
                web3_ms=rpc / MS,
                sql_ms=sql / MS,
                api_ms=(b - a - rpc - sql) / MS,
                return_ms=(end - b) / MS,
            )
            return end

        check = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        try:
            query(check, -1, {}, clock())
        finally:
            check.close()
        yield port, query


def wallets(app):
    w = app.w
    token = chain.contract(w, "GovernanceToken", app.cfg["token"])
    people = [Account.create() for _ in range(max(LEVELS))]
    require(len({p.address for p in people}) == len(people), "Repeated signer")
    for voter in people:
        w.manager.request_blocking("anvil_setBalance", [voter.address, hex(10**18)])
        demo.send(
            w,
            token.functions.transfer(voter.address, demo.DGT),
            app.cfg["accounts"][2]["address"],
        )
    return people


def signed(app, person, pid):
    # No nonce contention: one signed action per distinct funded account.
    commitment = Web3.keccak(
        encode(
            ["uint256", "address", "uint256", "address", "bool", "bytes32"],
            [
                31337,
                app.dao.address,
                pid,
                person.address,
                True,
                secrets.token_bytes(32),
            ],
        )
    )
    data = app.dao.encode_abi("commitVote", args=[pid, commitment])
    tx = person.sign_transaction(
        dict(
            to=app.dao.address,
            chainId=31337,
            gas=150000,
            gasPrice=3 * 10**9,
            nonce=app.w.eth.get_transaction_count(person.address),
            data=data,
        )
    )
    return Web3.to_hex(tx.hash), Web3.to_hex(tx.raw_transaction)


def rpc(c, method, param):
    payload = json.dumps(dict(jsonrpc="2.0", method=method, params=[param], id=1))
    c.request("POST", "/", body=payload, headers={"Content-Type": "application/json"})
    res = c.getresponse()
    result = json.loads(res.read())
    require(res.status == 200 and "result" in result, "RPC refused")
    return result["result"]


def writes(app, people, rep):
    n = len(people)
    fn = app.dao.functions
    admin, recipient = [x["address"] for x in app.cfg["accounts"][:2]]
    rc = demo.send(app.w, fn.propose(recipient, 10**16, "LR4 E03"), admin)
    pid = fn.proposalCount().call()
    inputs = [signed(app, p, pid) for p in people]
    port = urlparse(app.w.provider.endpoint_uri).port

    def send(c, i, row, sent):
        tx, raw = inputs[i]
        row.update(method="commitVote", tx_hash=tx)
        actual = rpc(c, "eth_sendRawTransaction", raw)
        t = clock()
        require(actual == tx, "Unexpected hash")
        while True:
            receipt = rpc(c, "eth_getTransactionReceipt", tx)
            if receipt:
                break
            if clock() - sent > 30 * 10**9:
                raise TimeoutError()
            time.sleep(0.01)
        end = clock()
        row.update(
            submit_ms=(t - sent) / MS,
            receipt_ms=(end - t) / MS,
            block=int(receipt["blockNumber"], 16),
            gasUsed=int(receipt["gasUsed"], 16),
        )
        require(
            int(receipt["status"], 16) == 1 and tx == receipt["transactionHash"],
            "Missing commit",
        )
        return end

    primary = parallel(port, "write", n, rep, send, pid)
    logs = app.dao.events.VoteCommitted().get_logs(
        from_block=rc.blockNumber, argument_filters={"id": pid}
    )
    accepted = {(e.args.voter, Web3.to_hex(e.transactionHash)) for e in logs}
    for client, row in zip(people, primary, strict=True):
        if row["status"] == "OK" and (client.address, row["tx_hash"]) not in accepted:
            row.update(status="ERROR", error="MissingVoteCommitted")

    def replay(c, i, row, sent):
        # Diagnostic only: two read-only calls on the same transport for the same hashes.
        tx = inputs[i][0]
        row.update(method="getTransaction+receipt", tx_hash=tx)
        obj = rpc(c, "eth_getTransactionByHash", tx)
        t = clock()
        receipt = rpc(c, "eth_getTransactionReceipt", tx)
        end = clock()
        require(
            obj["hash"] == tx == receipt["transactionHash"],
            "Not the recorded transaction",
        )
        row.update(
            submit_ms=(t - sent) / MS,
            receipt_ms=(end - t) / MS,
            block=int(receipt["blockNumber"], 16),
            gasUsed=int(receipt["gasUsed"], 16),
        )
        return end

    control = parallel(port, "lookup", n, rep, replay, pid) if n == max(LEVELS) else []
    return primary + control


def run():
    environment(OUTPUT / "environment_e03.json")
    rows = []

    def record(part):
        rows.extend(part)
        item = part[0]
        print(
            "E03 |",
            item["condition"],
            item["clients"],
            item["repeat"],
            "|",
            sum(r["status"] == "OK" for r in part),
            "/",
            len(part),
            flush=True,
        )

    with fixture() as app:
        data = app.get(URL)
        require(len(data["voters"]) == 32, "Incomplete reference")
        body = json.dumps(data, allow_nan=False).encode()
        for rep in range(1, 6):
            order = list(LEVELS)
            rng = random.Random(20261209 + rep)
            rng.shuffle(order)
            modes = ["read", "backlog", "cache"]
            rng.shuffle(modes)
            for mode in modes:
                with reader(app, mode, body) as (port, fn):
                    for n in order if mode == "read" else [200]:
                        record(parallel(port, mode, n, rep, fn))
            csv_save(OUTPUT / "e03_operations.csv", rows)
        people = wallets(app)
        for rep in range(1, 6):
            order = list(LEVELS)
            random.Random(20261209 + rep).shuffle(order)
            for n in order:
                batch = writes(app, people[:n], rep)
                record(batch[:n])
                if len(batch) > n:
                    record(batch[n:])
            csv_save(OUTPUT / "e03_operations.csv", rows)
