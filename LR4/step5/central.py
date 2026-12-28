"""A single trusted server with a file-backed ledger. Only the controller can run ML."""

import json
import secrets
import sqlite3
import threading
from contextlib import closing, contextmanager

from dapp import api
from eth_abi import encode
from oracle.decision import decide, require, sha, snapshot, version
from web3 import Web3

from step3.common import clock, utc

DGT = 10**18
UNIT = 10**16
ZERO = "0x" + "00" * 32
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE treasury(funds INTEGER NOT NULL);
INSERT INTO treasury VALUES(1000000000000000000);
CREATE TABLE voter(address TEXT PRIMARY KEY,weight INTEGER NOT NULL);
CREATE TABLE proposal(
 id INTEGER PRIMARY KEY, description TEXT, amount INTEGER, recipient TEXT, quorum INTEGER,
 now INTEGER DEFAULT 0, ready INTEGER, outcome INTEGER DEFAULT 0, analyzed INTEGER DEFAULT 0,
 raw_yes INTEGER DEFAULT 0, raw_no INTEGER DEFAULT 0, yes INTEGER DEFAULT 0, no INTEGER DEFAULT 0,
 reserved INTEGER DEFAULT 0, paid INTEGER DEFAULT 0);
CREATE TABLE ballot(pid INTEGER,user TEXT, weight INTEGER, commitment TEXT,
 support INTEGER, flag TEXT, PRIMARY KEY(pid,user));
CREATE TABLE jobs(pid INTEGER PRIMARY KEY, data BLOB, report BLOB,
 data_hash TEXT,report_hash TEXT,model_hash TEXT);
CREATE TABLE receipt(id INTEGER PRIMARY KEY,pid INTEGER,method TEXT,stamp TEXT);
"""


def commitment(domain, pid, user, support, salt):
    return Web3.to_hex(
        Web3.keccak(
            encode(
                ["uint256", "address", "uint256", "address", "bool", "bytes32"],
                [31337, domain, pid, user, support, salt],
            )
        )
    )


def phase(p):
    if p["outcome"]:
        return p["outcome"]
    if p["now"] < 300:
        return 0
    if p["now"] < 600:
        return 1
    if p["analyzed"]:
        return 3
    return 2 if p["now"] < 2400 else 7


def proposal(db, pid):
    p = db.execute("SELECT * FROM proposal WHERE id=?", (pid,)).fetchone()
    require(p is not None, "No proposal")
    return p


class Ledger:
    def __init__(self, path, accounts, domain, mapping):
        self.path = path
        self.accounts = accounts
        self.admin, self.recipient = [a["address"] for a in accounts[:2]]
        self.domain = domain
        self.mapping = mapping
        self.lock = threading.Lock()
        self.model = version.load_model(version.MODEL, version.release_hash())
        self.means = api.background(self.model)
        self.jumps = []
        with self.connect() as db:
            db.executescript(SCHEMA)
            db.executemany(
                "INSERT INTO voter VALUES(?,?)",
                [(a["address"], w) for a, w in zip(accounts[2:], [400, 120] + [16] * 30, strict=True)],
            )

    @contextmanager
    def connect(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=30)) as db:
            db.row_factory = sqlite3.Row
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db

    def apply(self, user, method, args):
        with self.lock, self.connect(True) as db:
            if method == "propose":
                recipient, amount, description = args
                amount = int(amount)
                require(
                    user == self.admin
                    and recipient == self.recipient
                    and 0 < amount <= DGT
                    and 0 < len(description.encode()) <= 256,
                    "Invalid proposal",
                )
                supply = db.execute("SELECT SUM(weight) FROM voter").fetchone()[0]
                pid = db.execute(
                    "INSERT INTO proposal(description,amount,recipient,quorum) VALUES(?,?,?,?)",
                    (description, amount, recipient, (supply + 4) // 5),
                ).lastrowid
            else:
                pid = args[0]
                p = proposal(db, pid)
                state = phase(p)
                if method == "commitVote":
                    digest = args[1]
                    require(
                        state == 0
                        and digest.startswith("0x")
                        and len(digest) == 66
                        and len(bytes.fromhex(digest[2:])) == 32
                        and digest != ZERO,
                        "Invalid commitment",
                    )
                    # The test allocation is frozen before opening each ballot.
                    cur = db.execute(
                        """INSERT OR IGNORE INTO ballot(pid,user,weight,commitment)
                        SELECT ?,address,weight,? FROM voter WHERE address=? AND weight>0""",
                        (pid, digest, user),
                    )
                    require(cur.rowcount == 1, "Duplicate or ineligible voter")
                elif method == "revealVote":
                    _, vote, salt = args
                    require(state == 1 and type(vote) is bool and len(salt) == 66, "Invalid reveal")
                    digest = commitment(self.domain, pid, user, vote, Web3.to_bytes(hexstr=salt))
                    b = db.execute(
                        "SELECT weight FROM ballot WHERE pid=? AND user=? AND commitment=? AND support IS NULL",
                        (pid, user, digest),
                    ).fetchone()
                    require(b is not None, "Missing, repeated or wrong reveal")
                    db.execute("UPDATE ballot SET support=? WHERE pid=? AND user=?", (vote, pid, user))
                    side = "yes" if vote else "no"
                    db.execute(
                        f"UPDATE proposal SET raw_{side}=raw_{side}+?, {side}={side}+? WHERE id=?",
                        (b[0], b[0], pid),
                    )
                elif method == "finalize":
                    require(state == 3, "Not analyzed")
                    passed = p["yes"] + p["no"] >= p["quorum"] and p["yes"] > p["no"]
                    db.execute(
                        "UPDATE proposal SET outcome=?,ready=now+61 WHERE id=?",
                        (4 if passed else 5, pid),
                    )
                elif method == "execute":
                    require(state == 4 and p["now"] >= p["ready"], "Timelock or wrong phase")
                    cur = db.execute(
                        "UPDATE treasury SET funds=funds-? WHERE funds>=?", (p["amount"], p["amount"])
                    )
                    require(cur.rowcount == 1, "Insufficient funds")
                    db.execute("UPDATE proposal SET outcome=6,reserved=amount WHERE id=?", (pid,))
                elif method == "claim":
                    require(user == p["recipient"] and state == 6 and p["reserved"] > 0, "No payment")
                    # paid is the recipient's internal credit for this proposal, in wei-equivalent.
                    db.execute("UPDATE proposal SET paid=reserved,reserved=0 WHERE id=?", (pid,))
                else:
                    raise ValueError("Unsupported action")
                db.execute("UPDATE proposal SET now=now+1 WHERE id=?", (pid,))
            key = db.execute(
                "INSERT INTO receipt(pid,method,stamp) VALUES(?,?,?)", (pid, method, utc())
            ).lastrowid
            return {"id": str(key), "proposal": pid}

    def advance(self, pid):
        with self.lock, self.connect(True) as db:
            p = proposal(db, pid)
            target = {0: 300, 1: 600, 4: p["ready"]}.get(phase(p))
            require(target is not None and target > p["now"], "No pending phase")
            db.execute("UPDATE proposal SET now=? WHERE id=?", (target, pid))
            self.jumps.append(target - p["now"])
            return {"timestamp": target}

    def analyze(self, pid):
        with self.lock, self.connect(True) as db:
            require(phase(proposal(db, pid)) == 2, "Not ready for ML")
            votes = {
                u.lower(): w * DGT
                for u, w in db.execute(
                    "SELECT user,weight FROM ballot WHERE pid=? AND support IS NOT NULL", (pid,)
                )
            }
            meta = dict(
                chainId=31337,
                dao=self.domain.lower(),
                proposalId=pid,
                modelVersion=version.VERSION_ID,
                modelHash=version.release_hash(),
            )
            data = snapshot(self.model, meta, votes, self.mapping)
            start = clock()
            report = decide(self.model, data)
            elapsed = (clock() - start) / 1e9
            for flag in json.loads(report)["flags"]:
                row = db.execute(
                    """UPDATE ballot SET flag=? WHERE pid=? AND lower(user)=?
                    AND support IS NOT NULL AND flag IS NULL RETURNING weight,support""",
                    (flag["groupId"], pid, flag["voter"]),
                ).fetchone()
                require(row is not None, "Unexpected or duplicate mark")
                w, support = row
                # All weights in the 32-person fixture are multiples of four DGT.
                require(w % 4 == 0, "Non-integral adjusted DGT")
                side = "yes" if support else "no"
                db.execute(f"UPDATE proposal SET {side}={side}-? WHERE id=?", (w - w // 4, pid))
            db.execute(
                "INSERT INTO jobs VALUES(?,?,?,?,?,?)",
                (pid, data, report, sha(data), sha(report), meta["modelHash"]),
            )
            db.execute("UPDATE proposal SET analyzed=1,now=now+1 WHERE id=?", (pid,))
            return elapsed

    def artifacts(self, pid):
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE pid=?", (pid,)).fetchone()
        require(
            row
            and sha(version.MODEL.read_bytes()) == row["model_hash"] == version.release_hash()
            and sha(row["data"]) == row["data_hash"]
            and sha(row["report"]) == row["report_hash"],
            "Artifact mismatch",
        )
        obj = json.loads(row["report"])
        require(
            (obj["proposalId"], obj["dataHash"], obj["dao"], obj["modelHash"])
            == (pid, row["data_hash"], self.domain.lower(), row["model_hash"]),
            "Wrong decision",
        )
        return row["data"], row["report"]

    def control(self):
        # Proposal 1, equivalent to LR3 oracle.demo.vote. No records copied from Anvil.
        self.apply(self.admin, "propose", [self.recipient, 10**17, "LR3 local oracle"])
        voters = [
            (a["address"], i == 0, secrets.token_bytes(32)) for i, a in enumerate(self.accounts[2:])
        ]
        for user, v, s in voters:
            self.apply(user, "commitVote", [1, commitment(self.domain, 1, user, v, s)])
        self.advance(1)
        for user, v, s in voters:
            self.apply(user, "revealVote", [1, v, Web3.to_hex(s)])
        self.advance(1)
        self.analyze(1)
        self.apply(self.admin, "finalize", [1])
        self.jumps.clear()
