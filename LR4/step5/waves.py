"""E03 paired waves. No externally supplied host, signer, RPC or URL."""

import http.client
import json
import random
import secrets
import time
from urllib.parse import urlparse

from oracle import demo
from oracle.decision import require, sha
from web3 import Web3

from step3 import load
from step3.common import clock, csv_save, fixture, server

from . import OUT, REPEATS, order
from .central import UNIT, commitment
from .service import central, roster


def read_query(expected):
    def get(c, i, row, sent):
        c.request("GET", load.URL)
        r = c.getresponse()
        body = r.read()
        end = clock()
        require(r.status == 200 and body == expected, "Invalid decision")
        return end

    return get


def prepared(app, voter, pid):
    digest = commitment(app.dao.address, pid, voter.address, True, secrets.token_bytes(32))
    data = app.dao.encode_abi("commitVote", args=[pid, digest])
    tx = voter.sign_transaction(
        dict(
            to=app.dao.address,
            chainId=31337,
            gas=150000,
            gasPrice=3 * 10**9,
            nonce=app.w.eth.get_transaction_count(voter.address),
            data=data,
        )
    )
    return digest, Web3.to_hex(tx.hash), Web3.to_hex(tx.raw_transaction)


def chain_write(inputs):
    def send(c, i, row, sent):
        _, tx, raw = inputs[i]
        row.update(method="commitVote", tx_hash=tx)
        require(load.rpc(c, "eth_sendRawTransaction", raw) == tx, "Unexpected transaction")
        while True:
            receipt = load.rpc(c, "eth_getTransactionReceipt", tx)
            if receipt:
                break
            if clock() - sent > 30 * 10**9:
                raise TimeoutError()
            time.sleep(0.01)
        end = clock()
        row.update(block=int(receipt["blockNumber"], 16), gasUsed=int(receipt["gasUsed"], 16))
        require(receipt["transactionHash"] == tx and int(receipt["status"], 16) == 1, "Missing commit")
        return end

    return send


def sql_write(inputs, tokens, pid, port):
    headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}"}

    def post(c, path, obj):
        c.request("POST", path, body=json.dumps(obj), headers=headers)
        r = c.getresponse()
        response = json.loads(r.read())
        require(r.status == 200, "SQLite rejected the request")
        return response

    def send(c, i, row, sent):
        row["method"] = "commitVote"
        obj = post(
            c, "/api/command", dict(session=tokens[i], method="commitVote", args=[pid, inputs[i][0]])
        )
        row["record"] = obj["id"]
        receipt = post(c, "/api/rpc", dict(method="eth_getTransactionReceipt", params=[obj["id"]]))
        end = clock()
        require(
            obj["proposal"] == pid and receipt["result"]["method"] == "commitVote", "Missing receipt"
        )
        return end

    return send


def verify_commits(app, sql, people, inputs, pid, block, system, rows):
    if system == "Anvil":
        logs = app.dao.events.VoteCommitted().get_logs(from_block=block, argument_filters={"id": pid})
        actual = {x.args.voter: Web3.to_hex(x.transactionHash) for x in logs}
    else:
        with sql.db.connect() as db:
            actual = dict(db.execute("SELECT user,commitment FROM ballot WHERE pid=?", (pid,)))
    for i, row in enumerate(rows):
        value = inputs[i][1 if system == "Anvil" else 0]
        if row["status"] == "OK" and actual.get(people[i].address) != value:
            row.update(status="ERROR", error="MissingCommit")


def run():
    result = []

    def save(rows, system, pos, identity):
        for row in rows:
            for field in load.PARTS:
                row.pop(field)
            row.update(
                experiment="E10",
                system=system,
                network=system if system == "Anvil" else "local",
                position=pos,
                input_sha256=identity,
                record=row.get("record", ""),
            )
        result.extend(rows)
        print(
            "E10 |",
            system,
            rows[0]["condition"],
            "repeat",
            rows[0]["repeat"],
            "|",
            sum(r["status"] == "OK" for r in rows),
            "/",
            len(rows),
            flush=True,
        )

    with fixture() as app, central(roster(app)) as sql, server(app) as ap, server(sql) as sp:
        body = json.dumps(app.get(load.URL), allow_nan=False).encode()
        require(
            json.dumps(sql.get(load.URL), allow_nan=False).encode() == body, "Different SHAP responses"
        )
        query = read_query(body)
        ports = {"Anvil": ap, "SQLite": sp}
        for port in ports.values():
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
            try:
                query(c, -1, {}, clock())
            finally:
                c.close()
        for rep in REPEATS:
            levels = list(load.LEVELS)
            random.Random(20261209 + rep).shuffle(levels)
            for n in levels:
                for pos, system in enumerate(order(rep), 1):
                    rows = load.parallel(ports[system], "read", n, rep, query)
                    save(rows, system, pos, sha(body))
            csv_save(OUT / "operations.csv", result)
        people = load.wallets(app)
        tokens = [sql.session(person.address) for person in people]
        with sql.db.connect(True) as db:
            db.execute(
                "UPDATE voter SET weight=weight-? WHERE address=?",
                (len(people), app.cfg["accounts"][2]["address"]),
            )
            db.executemany("INSERT INTO voter VALUES(?,1)", [(p.address,) for p in people])
        chainport = urlparse(app.w.provider.endpoint_uri).port
        for rep in REPEATS:
            levels = list(load.LEVELS)
            random.Random(20261209 + rep).shuffle(levels)
            for n in levels:
                fn = app.dao.functions
                rc = demo.send(app.w, fn.propose(sql.db.recipient, UNIT, "LR4 E10"), sql.db.admin)
                pid = sql.db.apply(sql.db.admin, "propose", [sql.db.recipient, UNIT, "LR4 E10"])[
                    "proposal"
                ]
                require(pid == fn.proposalCount().call(), "Different proposal IDs")
                inputs = [prepared(app, p, pid) for p in people[:n]]
                identity = sha("".join(t[0] for t in inputs).encode())
                for pos, system in enumerate(order(rep), 1):
                    port, task = (
                        (chainport, chain_write(inputs))
                        if system == "Anvil"
                        else (sp, sql_write(inputs, tokens, pid, sp))
                    )
                    rows = load.parallel(port, "write", n, rep, task, pid)
                    verify_commits(app, sql, people, inputs, pid, rc.blockNumber, system, rows)
                    save(rows, system, pos, identity)
            csv_save(OUT / "operations.csv", result)
