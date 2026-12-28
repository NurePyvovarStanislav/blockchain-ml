"""Loopback-only E10 service. Sessions select test identities, never real wallets."""

import json
import secrets
import tempfile
from contextlib import contextmanager
from pathlib import Path

from dapp import api
from oracle.decision import load_wallets, require, version

from step3.common import ROOT

from .central import DGT, ZERO, Ledger, phase, proposal


def roster(app):
    return (app.cfg["accounts"], app.dao.address, load_wallets(app.folder / "wallets.json"))


class Handler(api.Handler):
    def do_GET(self):
        if self.path != "/app.js":
            return super().do_GET()
        # Only in memory, for the SQLite backend. Leave LR3 untouched.
        source = (api.STATIC / "app.js").read_text(encoding="utf-8")
        marker = "init().catch(problem);"
        now = 'Number((await rpc("eth_getBlockByNumber","latest",false)).timestamp)'
        require(source.count(marker) == source.count(now) == 1, "LR3 UI changed")
        adapter = Path(__file__).with_name("sqlite.js").read_text(encoding="utf-8")
        script = source.replace(now, "view.now").replace("Anvil", "SQLite").replace(marker, adapter)
        self.respond(200, script.encode(), "text/javascript")


class App:
    def __init__(self, ledger):
        self.db = ledger
        self.sessions = {}
        self.cfg = dict(
            dao=ledger.domain, run=secrets.token_hex(8), rpc="локальний сервер", accounts=[]
        )
        for a in ledger.accounts:
            self.cfg["accounts"].append(dict(**a, session=self.session(a["address"])))
        self.receipts = {}

    def session(self, address):
        token = secrets.token_hex(16)
        self.sessions[token] = address
        return token

    def get(self, path):
        if path == "/api/config":
            return self.cfg
        if path == "/api/decisions/1":
            _, report = self.db.artifacts(1)
            return api.explain(json.loads(report), self.db.model, self.db.means)
        raise api.Error(404, "Unknown resource")

    def post(self, path, obj):
        if path == "/api/command":
            user = self.sessions.get(obj["session"])
            if not user:
                raise api.Error(403, "Unknown demo session")
            return self.db.apply(user, obj["method"], obj["args"])
        if path == "/api/advance":
            return self.db.advance(obj["id"])
        if path == "/api/view":
            return self.view(obj["id"], obj["user"])
        if path == "/api/rpc" and obj["method"] == "eth_getTransactionReceipt":
            key = obj["params"][0]
            with self.db.connect() as db:
                row = db.execute("SELECT method FROM receipt WHERE id=?", (key,)).fetchone()
            require(row, "No such SQLite receipt")
            self.receipts[key] = row[0]
            return {"result": {"method": row[0]}}
        raise api.Error(404, "Unknown action")

    def view(self, pid, user):
        with self.db.connect() as db:
            db.execute("BEGIN")
            p = proposal(db, pid)
            latest = db.execute("SELECT MAX(id) FROM proposal").fetchone()[0]
            weight = db.execute("SELECT weight FROM voter WHERE address=?", (user,)).fetchone()
            rows = db.execute("SELECT * FROM ballot WHERE pid=?", (pid,)).fetchall()
        own = next((b for b in rows if b["user"] == user), None)
        shown = [b for b in rows if b["support"] is not None]
        marks = [b for b in shown if b["flag"]]
        events = []

        def event(name, **args):
            events.append(dict(name=name, id=pid, args=args))

        event("ProposalCreated")
        if p["analyzed"]:
            event("AnalysisCompleted")
        if not user:
            for b in shown:
                event("VoteRevealed", voter=b["user"], weight=str(b["weight"] * DGT))
            for b in marks:
                event("VoteAdjusted", voter=b["user"], newWeight=str(b["weight"] * DGT // 4))
        q = dict(
            description=p["description"],
            quorum=str(p["quorum"] * DGT),
            amount=str(p["amount"]),
            recipient=p["recipient"],
            rawFor=str(p["raw_yes"] * DGT),
            rawAgainst=str(p["raw_no"] * DGT),
            adjustedFor=str(p["yes"] * DGT),
            adjustedAgainst=str(p["no"] * DGT),
            revealedCount=len(shown),
            analysis=dict(completed=bool(p["analyzed"]), appliedCount=len(marks)),
            readyAt=p["ready"],
            modelVersion=version.VERSION_ID,
        )
        return dict(
            latest=latest,
            now=p["now"],
            state=phase(p),
            getProposal=q,
            events=events,
            hasRole=user == self.db.admin,
            claimable=str(p["reserved"] if user == p["recipient"] else 0),
            votingWeight=str(weight[0] * DGT if weight else 0),
            getBallot=dict(
                commitment=own["commitment"] if own else ZERO,
                revealed=bool(own and own["support"] is not None),
            ),
        )


@contextmanager
def central(inputs):
    parent = ROOT / "runtime" / "step5"
    parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=parent) as name:
        ledger = Ledger(Path(name) / "e10.sqlite", *inputs)
        with ledger.connect():  # keep the WAL open between requests
            ledger.control()
            yield App(ledger)
