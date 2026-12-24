"""E01. Measure the client interval, retain the exact intent across a restart."""

import time
from pathlib import Path
from tempfile import TemporaryDirectory

from eth_account import Account
from offchain.oracle import require
from offchain.step3 import local_anvil
from step8 import deploy, rpc, scenario, seed
from step8 import network as net
from web3 import Web3
from web3.logs import DISCARD

from . import METHODS, POLL, PUBLIC, REPS
from .common import csv_file, metadata, utc
from .visibility import snapshot

BUDGET = 15_000_000_000_000_000  # 0.015 test ETH, all signers, including treasury deposit
CAP = 250_000_000
FIELDS = (
    "experiment",
    "network",
    "repeat",
    "proposal",
    "label",
    "method",
    "role",
    "metric",
    "unit",
    "seconds",
    "status",
    "sentUTC",
    "receiptUTC",
    "hash",
    "block",
    "blockHash",
    "gasUsed",
    "feeWei",
    "valueWei",
    "pollSeconds",
)
ERRORS = ("experiment", "network", "repeat", "proposal", "label", "method", "utc", "status", "hash", "error")


def describe(network, rep, pid, label):
    op = label.split(".", 1)[1] if pid and label.startswith(f"p{pid}.") else label
    method = METHODS.get(op, {"commit": "commitVote", "reveal": "revealVote"}.get(op.split(".")[0], op))
    return dict(
        experiment="E01",
        network=network,
        repeat=rep,
        proposal=pid,
        label=label,
        method=method,
        metric="confirmation" if op in METHODS else "auxiliary",
        unit="s",
        pollSeconds=POLL,
    )


class Benchmark(net.Chain):
    def export(self):
        done = [t for t in self.tx.values() if t.get("block")]
        for metric in ("confirmation", "auxiliary"):
            csv_file(
                PUBLIC / f"E01_{self.network}_{metric}.csv",
                [r for r in done if r["metric"] == metric],
                FIELDS,
            )
        csv_file(PUBLIC / f"E01_{self.network}_errors.csv", self.state.get("errors", []), ERRORS)

    def issue(self, label, error):
        record = describe(self.network, self.rep, self.pid, label)
        record.update(utc=utc(), status="error", hash=self.tx.get(label, {}).get("hash", ""), error=error)
        self.state.setdefault("errors", []).append(record)
        self.save()
        self.export()

    def send(self, label, role, fn, value=0):
        self.label = label
        w = self.w
        rpc.stage(w, label)
        sender = self.roles[role]
        params = {"from": sender, "value": value}
        skeleton = fn.build_transaction({**params, "gas": 1, "gasPrice": 1, "chainId": self.chain})
        params["data"] = skeleton["data"]
        if skeleton.get("to"):
            params["to"] = skeleton["to"]
        intent = net.sha256(net.json_bytes(params))
        entry = self.tx.get(label)
        receipt = None
        mode = "NEW"
        if entry:
            require(entry["intent"] == intent and entry["role"] == role, "Changed transaction intent")
            if entry.get("block"):
                require(entry["status"] != "reverted", f"Reverted transaction {label}")
                return entry
            mode, receipt = rpc.probe(w, entry, sender, label)
            print(f"RECOVER {label} | {mode}", flush=True)
        else:
            # Estimate at the current head. A prior view may refer to the preceding phase.
            if not self.local:
                w.eth.default_block = "latest"
            limit = net.gas_limit(w, params, label)
            base = w.eth.get_block("latest").baseFeePerGas
            require(base < self.cap, "Base fee above cap. Resume later.")
            floor = max(
                (r["nonce"] + 1 for r in self.tx.values() if r["role"] == role and r.get("block")), default=0
            )
            nonce = rpc.next_nonce(w, sender, floor, role)
            entry = dict(
                **describe(self.network, self.rep, self.pid, label),
                role=role,
                intent=intent,
                limit=limit,
                nonce=nonce,
                tip=min(50_000_000, self.cap - base),
                valueWei=value,
            )
        elapsed = None
        if mode in ("NEW", "UNSEEN"):
            cost = entry["limit"] * self.cap + value
            spent = sum(r["feeWei"] + r["valueWei"] for r in self.tx.values() if r.get("block"))
            require(self.local or spent + cost <= BUDGET, "Sepolia run budget exceeded")
            require(w.eth.get_balance(sender) >= cost, f"Insufficient test ETH for {role} ({sender})")
            require(w.eth.chain_id == self.chain, "RPC chain changed")
            signed = self.keys[role].sign_transaction(
                dict(
                    **params,
                    gas=entry["limit"],
                    chainId=self.chain,
                    nonce=entry["nonce"],
                    maxFeePerGas=self.cap,
                    maxPriorityFeePerGas=entry["tip"],
                    type=2,
                )
            )
            txid = Web3.to_hex(signed.hash)
            require(entry.setdefault("hash", txid) == txid, "Saved transaction hash changed")
            self.tx[label] = entry
            entry["status"] = "sending"
            self.save()
            # No signing, file I/O, phase changes or extra confirmations inside the timer.
            entry["sentUTC"] = utc()
            start = time.perf_counter_ns()
            response = w.eth.send_raw_transaction(signed.raw_transaction)
            receipt = w.eth.wait_for_transaction_receipt(response, timeout=180, poll_latency=POLL)
            end = time.perf_counter_ns()
            require(response == signed.hash, "Unexpected broadcast hash")
            if mode == "NEW":
                elapsed = (end - start) / 1e9
        elif receipt is None:
            receipt = w.eth.wait_for_transaction_receipt(entry["hash"], timeout=180, poll_latency=POLL)
        require(
            receipt["to"] == params.get("to")
            and receipt["from"] == sender
            and Web3.to_hex(receipt.transactionHash) == entry["hash"],
            "Receipt mismatch",
        )
        entry.update(
            receiptUTC=utc(),
            block=receipt.blockNumber,
            blockHash=Web3.to_hex(receipt.blockHash),
            gasUsed=receipt.gasUsed,
            feeWei=receipt.gasUsed * receipt.effectiveGasPrice,
            status=("ok" if elapsed is not None else "recovered") if receipt.status == 1 else "reverted",
            seconds=elapsed if receipt.status == 1 else None,
        )
        if receipt.contractAddress:
            entry["address"] = receipt.contractAddress
        self.save()
        rpc.check_receipt(receipt, entry, sender, label)
        if not self.local or entry["metric"] == "confirmation":
            timing = f"{elapsed:.4f}s" if elapsed is not None else "excluded (recovered)"
            print(f"{label} | {timing} | {entry['hash']}", flush=True)
        if not self.local:
            # Contract reads after a write must see at least its receipt block.
            # Nonce checks and block-clock polling still request latest explicitly.
            w.eth.default_block = receipt.blockNumber
            self.label = label + ".readback"
            rpc.stage(w, self.label)
            for delay in (1, 2, 3, 5, 8):
                time.sleep(delay)
                if w.eth.get_transaction_count(sender, "latest") > entry["nonce"]:
                    break
            else:
                raise ValueError("RPC state behind receipt. Resume in a moment.")
        return entry

    def cycle(self, pid):
        dao = self.dao.functions
        alice = self.roles["alice"]

        def key(op):
            return scenario.key(pid, op)

        self.send(key("propose"), "admin", dao.propose(alice, net.PAYMENT, "LR4 compact demo2"))
        self.label = key("proposalRead")
        height, reason = snapshot(self.w, self.dao, self.roles, self.tx, pid)
        if not self.local:
            self.w.eth.default_block = height
        if reason:
            return reason
        rpc.stage(self.w, key("getProposal"))
        scenario.vote(self, pid)
        scenario.oracle(self, pid)
        self.send(key("finalize"), "admin", dao.finalize(pid))
        p = dao.getProposal(pid).call()
        require(p.outcome in (4, 6) and p.readyAt, "Unexpected proposal state")
        self.wait(p.readyAt, "execution")
        self.send(key("execute"), "admin", dao.execute(pid))
        treasury = self.treasury.functions
        if key("claim") not in self.tx:
            require(treasury.claimable(alice).call() == net.PAYMENT, "Unexpected claimable balance")
        tx = self.send(key("claim"), "alice", treasury.claim())
        paid = self.treasury.events.PaymentClaimed().process_receipt(
            self.w.eth.get_transaction_receipt(tx["hash"]), errors=DISCARD
        )
        require(
            len(paid) == 1
            and paid[0].address == self.treasury.address
            and paid[0].args.recipient == alice
            and paid[0].args.amount == net.PAYMENT
            and dao.state(pid).call() == 6
            and treasury.totalClaimable().call() == 0,
            "Settlement mismatch",
        )
        print(f"E01 | {self.network} | proposal {pid} Executed | claim 0.0001 ETH", flush=True)

    def run(self, info, replace=False):
        self.network = "Anvil" if self.local else "Sepolia"
        self.pid = self.rep = 0
        self.label = "setup"
        rounds = self.state.setdefault("rounds", [])
        try:
            if self.local:
                self.times = (180, 180, 600, 60)
                deploy.deploy(self)
                seed.seed(self)
            meta = self.state.setdefault("environment", info)
            if not self.local and info.get("fileSHA256") != meta.get("fileSHA256"):
                meta["resumeFileSHA256"] = info.get("fileSHA256")
            meta.update(
                contracts={k: v.address for k, v in self.contracts.items()},
                modelSHA256=net.sha256((self.work / "model.json").read_bytes()),
            )
            metadata(self.network, meta)
            self.save()
            while True:
                active = rounds[-1] if rounds and rounds[-1]["status"] == "running" else None
                finished = sum(r["status"] == "done" for r in rounds)
                complete = sum(r["status"] in ("done", "incomplete") for r in rounds)
                if not active:
                    if finished >= REPS:
                        break
                    if complete >= REPS:
                        require(replace, "Missing valid timings. Use --replace for one extra proposal.")
                        replace = False
                    self.pid = self.rep = 0
                    target = max(REPS - complete, 1) * net.PAYMENT
                    vault = self.treasury.functions
                    self.label = "treasury.readBalance"
                    rpc.stage(self.w, self.label)
                    require(vault.totalClaimable().call() == 0, "Outstanding treasury reservation")
                    topup = f"treasury.{len(rounds)}"
                    if topup in self.tx:
                        amount = self.tx[topup]["valueWei"]
                    else:
                        amount = max(0, target - vault.availableBalance().call())
                    if amount:
                        require(amount <= target, "Unexpected deposit")
                        self.send(topup, "admin", vault.deposit(), value=amount)
                    require(vault.availableBalance().call() >= target, "Treasury balance not visible")
                    self.label = "dao.proposalCount"
                    rpc.stage(self.w, self.label)
                    pid = self.dao.functions.proposalCount().call() + 1
                    require(not rounds or pid > rounds[-1]["id"], "RPC behind last proposal")
                    active = dict(id=pid, status="running")
                    rounds.append(active)
                    self.save()
                self.rep, self.pid = len(rounds), active["id"]
                reason = self.cycle(self.pid)
                if reason:
                    require(
                        replace, f"Cannot finish p{self.pid} ({reason}). Use sepolia --broadcast --replace."
                    )
                    require(
                        all(t.get("block") for t in self.tx.values()), "Resolve pending transaction first"
                    )
                    active["status"] = reason
                    self.save()
                    self.export()
                    print(f"SKIP p{self.pid} | {reason} | previous results retained", flush=True)
                    replace = False
                    continue
                valid = all(self.tx[scenario.key(self.pid, k)]["status"] == "ok" for k in METHODS)
                active.update(status="done" if valid else "incomplete", hashes=self.state["hashes"])
                self.save()
                self.export()
        except (Exception, KeyboardInterrupt) as exc:
            self.issue(self.label, rpc.details(exc))
            raise
        if not self.local:
            self.w.eth.default_block = "latest"
        meta["rounds"] = rounds
        meta["finishedUTC"] = utc()
        metadata(self.network, meta)
        self.export()


def local(builds, info):
    with local_anvil() as url, TemporaryDirectory() as tmp:
        w = net.connection(url, net.CHAIN)
        keys = {r: Account.create() for r in net.ROLES}
        roles = {r: key.address for r, key in keys.items()}
        for addr in roles.values():
            w.provider.make_request("anvil_setBalance", [addr, hex(100 * 10**18)])
        Benchmark(w, builds, Path(tmp), roles, keys, cap=3_000_000_000).run(info)
