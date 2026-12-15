"""Anvil-only replay of the LR2 vote, with deterministic benchmark inputs."""

from collections import Counter
from hashlib import sha256

from web3 import Web3

from offchain.oracle import GROUP, MODEL, VERSION, classify, members, require
from offchain.step3 import CHAIN, DGT, json_bytes, local_anvil
from offchain.step4 import ETH, PAYMENT

TOKEN, VAULT, REG, DAO = "GovernanceToken", "Treasury", "SybilRegistry", "DAOGovernance"


def digest(obj):
    return sha256(json_bytes(obj)).digest()


class Trial:
    def __init__(self, url, builds):
        self.w = Web3(Web3.HTTPProvider(url))
        require(self.w.eth.chain_id == CHAIN and self.w.eth.block_number == 0
                and self.w.client_version.lower().startswith("anvil"), "Expected fresh Anvil")
        self.builds = builds
        self.contracts = {}
        self.rows = []
        self.admin, self.oracle, self.recipient, self.alice, self.bob, self.other = self.w.eth.accounts[:6]
        self.rpc("evm_setNextBlockTimestamp", 2_000_000_000)

    def rpc(self, method, *args):
        reply = self.w.provider.make_request(method, list(args))
        require("result" in reply, f"{method}: {reply.get('error')}")
        return reply["result"]

    def send(self, phase, name, method, *args, actor=None, value=0):
        sender = actor or self.admin
        params = {"from": sender, "gas": 8_000_000, "value": value}
        if method == "constructor":
            factory = self.w.eth.contract(**self.builds[name])
            tx = factory.constructor(*args).transact(params)
        elif method == "receive":
            tx = self.w.eth.send_transaction({**params, "to": self.contracts[name].address})
        else:
            tx = getattr(self.contracts[name].functions, method)(*args).transact(params)
        receipt = self.w.eth.wait_for_transaction_receipt(tx, timeout=15, poll_latency=0.05)
        require(receipt.status == 1, f"{name}.{method} failed")
        if method == "constructor":
            self.contracts[name] = self.w.eth.contract(address=receipt.contractAddress,
                                                      abi=self.builds[name]["abi"], decode_tuples=True)
        # Compare every non-creation call and every emitted log between runs.
        call = self.w.eth.get_transaction(tx)
        payload = "" if method == "constructor" else call.input.hex()
        logs = [(e.address, [t.hex() for t in e.topics], e.data.hex()) for e in receipt.logs]
        fingerprint = digest([sender, self.contracts[name].address, value, payload, logs]).hex()
        self.rows.append(dict(phase=phase, contract=name, method=method, gas=receipt.gasUsed,
                              tx=Web3.to_hex(tx), fingerprint=fingerprint))
        return receipt

    def trace(self, receipt, target, method, count):
        # Child frames are a breakdown of the outer receipt, never added to it.
        tx = Web3.to_hex(receipt.transactionHash)
        trace = self.rpc("debug_traceTransaction", tx, {"tracer": "callTracer"})
        contract = self.contracts[target]
        abi = contract.get_function_by_name(method).abi
        signature = method + "(" + ",".join(p["type"] for p in abi["inputs"]) + ")"
        selector = Web3.to_hex(Web3.keccak(text=signature)[:4])
        calls = [f for f in trace["calls"] if f["to"].lower() == contract.address.lower()
                 and f["input"].startswith(selector) and f["type"] == "CALL" and not f.get("error")]
        require(len(calls) == count, f"Incomplete trace for {method}")
        for f in calls:
            self.rows.append(dict(phase="nested", contract=target, method=method,
                                  gas=int(f["gasUsed"], 16), tx=tx,
                                  fingerprint=digest([f["from"], f["to"], f["input"]]).hex()))

    def setup(self, extras):
        a = self.admin
        self.send("deploy", TOKEN, "constructor", a, 1000 * DGT)
        self.send("deploy", VAULT, "constructor", a, a)
        self.send("deploy", REG, "constructor", a)
        self.send("deploy", DAO, "constructor", self.contracts[TOKEN].address, self.contracts[VAULT].address,
                  self.contracts[REG].address, a, a, a, self.oracle, 60, 60, 120, 60)
        self.dao = self.contracts[DAO]
        self.vault = self.contracts[VAULT]
        for name in (VAULT, REG):
            self.send("setup", name, "bindGovernance", self.dao.address)
        artifact = MODEL.read_bytes()
        self.send("setup", REG, "registerModel", VERSION, sha256(artifact).digest())
        self.send("setup", REG, "setActiveModelVersion", VERSION)
        self.send("setup", VAULT, "deposit", value=ETH)
        # Extra ballots split the independent 120 DGT without changing the tally.
        voters = [(self.alice, 400, True), (self.bob, 120 - extras, False)]
        voters += [(Web3.to_checksum_address(v), 16, False) for v in sorted(members(artifact))]
        voters += [(Web3.to_checksum_address(Web3.keccak(text=f"extra-{i}")[-20:]), 1, False)
                   for i in range(extras)]
        for addr, _, _ in voters[2:]:
            self.rpc("anvil_setBalance", addr, hex(ETH))
            self.rpc("anvil_impersonateAccount", addr)
        for addr, units, _ in voters:
            self.send("setup", TOKEN, "transfer", addr, units * DGT)
        return voters

    def proposal(self):
        return self.dao.functions.getProposal(1).call()

    def vote(self, voters):
        self.send("vote", DAO, "propose", self.recipient, PAYMENT, "LR2 demo30")
        p = self.proposal()
        ballots = []
        for voter, _, support in voters:
            # Public, repeatable salts only for this isolated gas experiment.
            salt = Web3.keccak(text="LR2-gas-only-" + voter.lower())
            commitment = self.dao.functions.commitmentHash(1, voter, support, salt).call()
            self.send("vote", DAO, "commitVote", 1, commitment, actor=voter)
            ballots.append((voter, support, salt))
        self.rpc("evm_setNextBlockTimestamp", p.commitEnd)
        for voter, support, salt in ballots:
            self.send("vote", DAO, "revealVote", 1, support, salt, actor=voter)
        p = self.proposal()
        require((p.rawFor, p.rawAgainst, p.quorum, p.revealedCount) ==
                (400 * DGT, 600 * DGT, 200 * DGT, len(voters)), "Unexpected raw totals")
        self.rpc("evm_setNextBlockTimestamp", p.revealEnd)

    def analyze(self, voters):
        # Stable input bytes isolate execution cost from block hashes and random salt bytes.
        weights = [{"voter": v.lower(), "weight": str(n * DGT)} for v, n, _ in voters]
        flags = classify(weights, members(MODEL.read_bytes()))
        require(len(flags) == 30, "Invalid demo group")
        data = digest({"proposal": 1, "voters": weights})
        report = digest({"dataHash": data.hex(), "flags": flags})
        who = [Web3.to_checksum_address(f["voter"]) for f in flags]
        groups = [Web3.to_bytes(hexstr=GROUP)] * len(flags)
        seed = self.w.codec.encode(["uint256", "address", "uint256", "bytes32", "bytes32", "bytes32", "uint256"],
                                   [CHAIN, self.dao.address, 1, Web3.to_bytes(hexstr=VERSION), data, report, len(flags)])
        hashes = [Web3.keccak(seed)]
        for voter, group in zip(who, groups):
            hashes.append(Web3.keccak(self.w.codec.encode(["bytes32", "address", "bytes32"],
                                                         [hashes[-1], voter, group])))
        self.send("vote", DAO, "beginAnalysis", 1, VERSION, data, report, hashes[-1], 30, actor=self.oracle)
        for size in (1, 10, 30):
            checkpoint = self.rpc("evm_snapshot")
            phase = "probe" if size < 30 else "vote"
            receipt = self.send(phase, DAO, "submitMarks", 1, who[:size], groups[:size], actor=self.oracle)
            p = self.proposal()
            require(p.analysis.rollingHash == hashes[size] and p.analysis.appliedCount == size
                    and p.adjustedAgainst == (600 - 12 * size) * DGT, "Wrong batch prefix")
            if size < 30:
                require(self.rpc("evm_revert", checkpoint), "Snapshot rollback failed")
            else:
                require(receipt.gasUsed <= 3_000_000, "NFR-05 submitMarks limit exceeded")
                self.trace(receipt, REG, "recordFlag", size)
        self.send("vote", DAO, "completeAnalysis", 1, actor=self.oracle)
        p = self.proposal()
        require(p.analysis.completed and p.analysis.marksHash == p.analysis.rollingHash
                and (p.rawFor, p.rawAgainst, p.adjustedFor, p.adjustedAgainst) ==
                (400 * DGT, 600 * DGT, 400 * DGT, 240 * DGT), "Wrong analysis result")

    def settle(self):
        receipt = self.send("vote", DAO, "finalize", 1)
        require(receipt.gasUsed <= 200_000, "NFR-05 finalize limit exceeded")
        self.rpc("evm_setNextBlockTimestamp", self.proposal().readyAt)
        receipt = self.send("vote", DAO, "execute", 1)
        self.trace(receipt, VAULT, "reservePayment", 1)
        require(self.vault.functions.claimable(self.recipient).call() == PAYMENT, "Reserve mismatch")
        before = self.w.eth.get_balance(self.recipient)
        receipt = self.send("vote", VAULT, "claim", actor=self.recipient)
        paid = self.w.eth.get_balance(self.recipient) - before + receipt.gasUsed * receipt.effectiveGasPrice
        require(paid == PAYMENT and self.dao.functions.state(1).call() == 6
                and self.vault.functions.totalClaimable().call() == 0
                and self.w.eth.get_balance(self.vault.address) == ETH - PAYMENT, "Settlement failed")

    def controls(self):
        # Additional successful entry points, run after the measured lifecycle.
        self.send("other", VAULT, "receive", value=1)
        self.send("other", TOKEN, "approve", self.other, 2 * DGT, actor=self.alice)
        self.send("other", TOKEN, "transferFrom", self.alice, self.bob, DGT, actor=self.other)
        self.send("other", DAO, "replaceOracle", self.other)
        for name in (VAULT, DAO):
            self.send("other", name, "pause")
            self.send("other", name, "unpause")
        for name in (REG, VAULT, DAO):
            role = bytes(32)  # DEFAULT_ADMIN_ROLE on disposable Anvil only
            for op in ("grantRole", "revokeRole", "grantRole", "renounceRole"):
                self.send("other", name, op, role, self.other,
                          actor=self.other if op == "renounceRole" else self.admin)

    def validate(self, voters):
        expected = [(contract, item.get("name", item["type"]))
                    for contract, obj in self.builds.items() for item in obj["abi"]
                    if item.get("stateMutability") in ("nonpayable", "payable")]
        measured = {(r["contract"], r["method"]) for r in self.rows}
        require(len(expected) == len(measured) and set(expected) == measured, "Incomplete ABI coverage")
        counts = Counter(r["phase"] for r in self.rows)
        require(counts == {"vote": 2 * voters + 7, "setup": voters + 5, "deploy": 4,
                           "nested": 31, "probe": 2, "other": 20}, f"Unexpected counts {counts}")


def replay(build, voters):
    with local_anvil() as url:
        trial = Trial(url, build)
        electorate = trial.setup(voters - 32)
        trial.vote(electorate)
        trial.analyze(electorate)
        trial.settle()
        trial.controls()
        trial.validate(voters)
        return trial.rows
