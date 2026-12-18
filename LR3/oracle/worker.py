"""Poll ProposalCreated and VoteRevealed, resume from the DAO's committed prefix."""
import json
import os
import time

from dotenv import load_dotenv
from eth_account import Account
from web3 import Web3

from . import chain, store
from .decision import (ROOT, OUTPUT, Refused, decide, load_wallets, prefixes, require,
                       snapshot, version)

BATCH = 5  # Small enough to demonstrate restarting between batches in demo30.


def read_voters(dao, pid, start, end, expected):
    voters = {}
    for event in chain.logs(dao.events.VoteRevealed(), start, end, pid):
        addr = event.args.voter
        ballot = dao.functions.getBallot(pid, addr).call(block_identifier=end)
        require(ballot.revealed and ballot.weight == event.args.weight,
                "VoteRevealed does not match ballot")
        require(addr.lower() not in voters, "Duplicate reveal")
        voters[addr.lower()] = ballot.weight
    require(len(voters) == expected, "Incomplete reveal history")
    return voters


def checked_progress(a, row, hashes):
    n = a.appliedCount
    require(Web3.to_hex(a.dataHash) == row["data_hash"] and Web3.to_hex(a.reportHash) == row["report_hash"]
            and a.expectedCount == len(hashes) - 1 and a.marksHash == hashes[-1], "Analysis header mismatch")
    require(0 <= n <= a.expectedCount and a.rollingHash == hashes[n], "Rolling hash mismatch")
    require(not a.completed or n == a.expectedCount, "Incomplete analysis")
    return n


def next_call(dao, pid, a, row, hashes, flags):
    if not a.started:
        return "beginAnalysis", dao.beginAnalysis(
            pid, version.VERSION_ID, row["data_hash"], row["report_hash"], hashes[-1], len(flags))
    n = checked_progress(a, row, hashes)
    if n == len(flags):
        return "completeAnalysis", dao.completeAnalysis(pid)
    batch = flags[n:n+BATCH]
    voters = [Web3.to_checksum_address(m["voter"]) for m in batch]
    groups = [m["groupId"] for m in batch]
    return f"submitMarks[{n}:{n+len(batch)}]", dao.submitMarks(pid, voters, groups)


class Worker:
    def __init__(self, folder, db, sepolia=False):
        # Never load a parent's .env implicitly or interpolate other variables.
        path = (ROOT if folder == OUTPUT else folder) / ".env"
        require(path.is_file(), "Missing oracle .env")
        # A missing key must not fall back to a wallet inherited from the shell.
        os.environ.pop("ORACLE_PRIVATE_KEY", None)
        load_dotenv(path, override=True, interpolate=False, encoding="utf-8-sig")
        cfg = os.environ
        self.chain = 11155111 if sepolia else 31337
        require(cfg.get("ORACLE_CHAIN_ID") == str(self.chain), "Missing .env or wrong chain ID")
        try:
            self.signer = Account.from_key(cfg.pop("ORACLE_PRIVATE_KEY"))
            self.start = int(cfg["ORACLE_START_BLOCK"])
            self.w = Web3(Web3.HTTPProvider(cfg["ORACLE_RPC_URL"], request_kwargs={"timeout": 15},
                                            exception_retry_configuration=None))
            self.dao = chain.contract(self.w, "DAOGovernance", Web3.to_checksum_address(cfg["ORACLE_DAO"]))
        except (ValueError, TypeError, KeyError):
            raise Refused("Check .env fields and local ABI") from None
        require(self.start >= 0 and cfg.get("ORACLE_RPC_URL"), "Invalid RPC or start block")
        self.db, self.folder = db, folder

    def process(self, event, limit=None):
        w, db, dao = self.w, self.db, self.dao.functions
        pid = event.args.id
        origin = Web3.to_hex(event.blockHash)
        key = f"{self.chain}:{self.dao.address.lower()}:{pid}:{origin}"

        def log(message):
            store.log(db, key, message)

        require(w.eth.chain_id == self.chain and w.eth.get_block(event.blockNumber).hash == event.blockHash,
                "Wrong chain or replaced creation block")
        height = w.eth.block_number
        phase = dao.state(pid).call(block_identifier=height)
        if phase in (0, 1):
            return False
        p = dao.getProposal(pid).call(block_identifier=height)
        if phase == 7:
            log(f"EXPIRED | proposal={pid} | no transaction")
            return True
        row = store.load(db, key)
        if p.analysis.completed and row is None:
            log(f"ALREADY COMPLETED | proposal={pid} | no local job")
            return True
        require(Web3.to_hex(p.modelVersion) == version.VERSION_ID and event.args.modelVersion == p.modelVersion,
                "Unsupported proposal model version")
        registry = chain.contract(w, "SybilRegistry", dao.registry().call()).functions
        require(registry.governance().call() == self.dao.address, "Wrong registry binding")
        digest = Web3.to_hex(registry.modelHash(p.modelVersion).call())
        require(digest == version.release_hash(), "Wrong registered model hash")
        model = version.load_model(version.MODEL, digest)
        if not p.analysis.completed:
            require(dao.currentOracle().call() == self.signer.address, "Not current oracle")
            if dao.paused().call():
                return False
        if row is None:
            voters = read_voters(self.dao, pid, event.blockNumber, height, p.revealedCount)
            meta = dict(chainId=self.chain, dao=self.dao.address.lower(), proposalId=pid,
                        creationBlock=event.blockNumber, creationBlockHash=origin, revealEnd=p.revealEnd,
                        modelVersion=version.VERSION_ID, modelHash=digest)
            data = snapshot(model, meta, voters, load_wallets(self.folder / "wallets.json"))
            report = decide(model, data)
            store.save(db, key, data, report)
            row = store.load(db, key)
            size = len(json.loads(data)["history"]["profiles"])
            log(f"INPUT | proposal={pid} | revealed={len(voters)} | profiles={size} | {version.VERSION}")
            log("dataHash   " + row["data_hash"])
            log("reportHash " + row["report_hash"])
        report = json.loads(row["report"])
        require((report["chainId"], report["dao"], report["proposalId"], report["modelHash"],
                 report["modelVersion"]) == (self.chain, self.dao.address.lower(), pid, digest,
                                             version.VERSION_ID), "Local job mismatch")
        flags, hashes = report["flags"], prefixes(row["report"])
        chain.reconcile(w, db, key)
        count = 0
        while True:
            p = dao.getProposal(pid).call()
            a = p.analysis
            if a.started:
                n = checked_progress(a, row, hashes)
                store.progress(db, key, n, a.completed)
                if not count:
                    log(f"RESUME | proposal={pid} | {n}/{len(flags)} | rollingHash OK")
                if a.completed:
                    log(f"DONE | proposal={pid} | {n} marks | new tx={count}")
                    return True
            if limit is not None and count >= limit:
                log(f"CHECKPOINT | {a.appliedCount}/{len(flags)} | stopping worker")
                return False
            if dao.state(pid).call() != 2 or dao.paused().call():
                return False
            op, fn = next_call(dao, pid, a, row, hashes, flags)
            chain.transmit(w, db, key, op, fn, self.signer, self.chain)
            count += 1

    def run(self, watch, pid=None, limit=None):
        def notify(message):
            store.log(self.db, "worker", message)

        cursor, pending = self.start, {}
        notify(f"LISTEN | chain={self.chain} | ProposalCreated, VoteRevealed | from={cursor}")
        while True:
            def scan():
                require(self.w.eth.chain_id == self.chain, "RPC chain ID mismatch")
                end = self.w.eth.block_number
                return end, list(chain.logs(self.dao.events.ProposalCreated(), cursor, end, pid))
            end, events = chain.retry(scan, notify)
            for event in events:
                pending[event.args.id] = event
                notify(f"EVENT | ProposalCreated | id={event.args.id} | block={event.blockNumber}")
            cursor = end + 1
            for key, event in list(pending.items()):
                if chain.retry(lambda: self.process(event, limit), notify):
                    del pending[key]
                    if watch and pid is not None:
                        return
            if not watch:
                if not events:
                    notify("IDLE | no matching ProposalCreated")
                elif pending and not limit:
                    notify("WAIT | proposal not ready, run again or use watch")
                return
            time.sleep(3)
