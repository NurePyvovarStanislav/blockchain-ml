"""One proposal, three commit/reveal ballots and a live, separate test oracle."""

import json
import secrets

from web3 import Web3
from web3.logs import DISCARD

from offchain.oracle import require
from offchain.storage import get, open_store, put, sha256
from .network import DGT, PAYMENT, VAULT_WEI, json_bytes, write_file
from .seed import VERSION, GROUP, WEIGHTS, hex32


def key(pid, op):
    return f"p{pid}.{op}"


def vote(c, pid):
    dao = c.dao.functions
    owner = c.roles["alice"]
    p = dao.getProposal(pid).call()
    require(p.recipient == owner and p.amount == PAYMENT and p.modelVersion == VERSION
            and p.quorum == 200 * DGT, "Proposal mismatch")
    salts = {}
    for role in WEIGHTS:
        voter = c.roles[role]
        label = key(pid, "commit." + role)
        # Private until reveal. Persist outside Git so a restart preserves the ballot.
        path = c.vault / f"{c.dao.address}-{pid}-{role}.salt"
        if not path.exists():
            require(label not in c.tx, "Missing salt for an existing vote. Restore the local demo directory.")
            write_file(path, secrets.token_bytes(32))
            path.chmod(0o600)
        salts[role] = path.read_bytes()
        require(len(salts[role]) == 32, "Damaged local salt")
        encoded = c.w.codec.encode(["uint256", "address", "uint256", "address", "bool", "bytes32"],
                                   [c.chain, c.dao.address, pid, voter, role == "alice", salts[role]])
        # Do not send a secret salt to an RPC provider during the Commit phase.
        c.send(label, role, dao.commitVote(pid, Web3.keccak(encoded)))
    c.wait(p.commitEnd, "Reveal")
    for role in WEIGHTS:
        c.send(key(pid, "reveal." + role), role, dao.revealVote(pid, role == "alice", salts[role]))
    p = dao.getProposal(pid).call()
    require((p.rawFor, p.rawAgainst, p.revealedCount) == (400 * DGT, 600 * DGT, 3), "Wrong raw vote")
    print("REVEAL OK | 400 FOR / 600 AGAINST | quorum 200 DGT", flush=True)
    c.wait(p.revealEnd, "AwaitingAnalysis")


def oracle(c, pid):
    """Rebuild the snapshot from real reveal receipts and publish a deterministic demo classification."""
    dao = c.dao.functions
    p = dao.getProposal(pid).call()
    require(dao.currentOracle().call() == c.roles["oracle"] and p.modelVersion == VERSION, "Wrong oracle/version")
    model = (c.work / "model.json").read_bytes()
    model_hash = hex32(c.registry.functions.modelHash(p.modelVersion).call())
    require(sha256(model) == model_hash, "Model integrity check failed")
    members = set(json.loads(model)["members"])
    weights = {}
    last = 0
    for role in WEIGHTS:
        entry = c.tx[key(pid, "reveal." + role)]
        receipt = c.w.eth.get_transaction_receipt(entry["hash"])
        events = c.dao.events.VoteRevealed().process_receipt(receipt)
        require(len(events) == 1 and events[0].address == c.dao.address, "Wrong reveal event")
        args = events[0].args
        require(args.id == pid and args.voter == c.roles[role] and args.weight == WEIGHTS[role] * DGT,
                "Wrong on-chain voter")
        weights[args.voter.lower()] = str(args.weight)
        last = max(last, receipt.blockNumber)
    block = c.w.eth.get_block(last)
    require(block.timestamp < p.revealEnd and len(weights) == p.revealedCount, "Incomplete snapshot")
    meta = dict(chainId=c.chain, dao=c.dao.address.lower(), proposalId=pid, modelVersion="stub-compact-v1",
                cutoffBlock=last, cutoffHash=Web3.to_hex(block.hash), cutoffTime=block.timestamp)
    voters = [dict(voter=v, weight=weights[v]) for v in sorted(weights)]
    who = sorted(set(weights) & members)
    require(len(who) == 2, "Expected two demo2 members")
    labels = [dict(voter=v, groupId=hex32(GROUP)) for v in who]
    with open_store(c.work / "objects.db") as db:
        data_hash = put(db, json_bytes({**meta, "voters": voters}))
        report_hash = put(db, json_bytes({**meta, "dataHash": data_hash, "modelHash": model_hash,
                                          "mode": "stub", "flags": labels, "scores": []}))
    digest = Web3.keccak(c.w.codec.encode(
        ["uint256", "address", "uint256", "bytes32", "bytes32", "bytes32", "uint256"],
        [c.chain, c.dao.address, pid, VERSION, bytes.fromhex(data_hash[2:]), bytes.fromhex(report_hash[2:]), len(who)]))
    addresses = [Web3.to_checksum_address(v) for v in who]
    for addr in addresses:
        digest = Web3.keccak(c.w.codec.encode(["bytes32", "address", "bytes32"], [digest, addr, GROUP]))
    c.send(key(pid, "beginAnalysis"), "oracle",
           dao.beginAnalysis(pid, VERSION, data_hash, report_hash, digest, len(who)))
    c.send(key(pid, "submitMarks"), "oracle", dao.submitMarks(pid, addresses, [GROUP] * len(who)))
    analysis = dao.getProposal(pid).call().analysis
    require(analysis.appliedCount == analysis.expectedCount == 2 and analysis.rollingHash == digest
            and analysis.marksHash == digest, "Wrong mark count or digest")
    for addr in addresses:
        require(c.registry.functions.getGroup(pid, addr).call() == GROUP, "Missing registry mark")
    c.send(key(pid, "completeAnalysis"), "oracle", dao.completeAnalysis(pid))
    p = dao.getProposal(pid).call()
    require(p.analysis.completed and p.adjustedFor == 400 * DGT and p.adjustedAgainst == 150 * DGT,
            "Incorrect adjustment")
    refs = dict(model=model_hash, snapshot=hex32(p.analysis.dataHash), report=hex32(p.analysis.reportHash))
    require(refs["snapshot"] == data_hash and refs["report"] == report_hash, "On-chain hash mismatch")
    with open_store(c.work / "objects.db") as db:
        for name, ref in refs.items():
            payload = get(db, ref)
            write_file(c.work / (name + ".json"), payload)
            require(sha256(payload) == ref and sha256(payload + b" ") != ref, "Integrity check failed")
    c.state["hashes"] = {**refs, "marks": hex32(digest)}
    c.save()
    print("ORACLE OK | 2/2 marks | 400 FOR / 150 AGAINST | all SHA-256 match | tampered copy rejected", flush=True)


def run(c, retry=False):
    dao = c.dao.functions
    pid = c.state.get("proposalId")
    if retry:
        require(pid and dao.state(pid).call() == 7, "Only an expired proposal can be replaced")
        pid = None
    if not pid:
        pid = dao.proposalCount().call() + 1
        c.state["proposalId"] = pid
        c.save()
    c.send(key(pid, "propose"), "admin", dao.propose(c.roles["alice"], PAYMENT, "LR2 compact demo2"))
    require(dao.state(pid).call() != 7, "Expired. Use --new-proposal after checking the balances.")
    vote(c, pid)
    oracle(c, pid)
    c.send(key(pid, "finalize"), "admin", dao.finalize(pid))
    p = dao.getProposal(pid).call()
    require(p.outcome in (4, 6) and p.readyAt, "Proposal was not queued")
    c.wait(p.readyAt, "execution")
    c.send(key(pid, "execute"), "admin", dao.execute(pid))
    receipt = c.send(key(pid, "claim"), "alice", c.treasury.functions.claim())
    # Sepolia may additionally log the native ETH transfer. Decode PaymentClaimed only.
    paid = c.treasury.events.PaymentClaimed().process_receipt(
        c.w.eth.get_transaction_receipt(receipt["hash"]), errors=DISCARD)
    require(len(paid) == 1 and paid[0].address == c.treasury.address
            and paid[0].args.recipient == c.roles["alice"] and paid[0].args.amount == PAYMENT, "Payment mismatch")
    require(dao.state(pid).call() == 6 and c.treasury.functions.reservedProposal(pid).call()
            and c.treasury.functions.totalClaimable().call() == 0
            and c.treasury.functions.claimable(c.roles["alice"]).call() == 0
            and c.w.eth.get_balance(c.treasury.address) == VAULT_WEI - PAYMENT, "Wrong final state")
    p = dao.getProposal(pid).call()
    c.state["result"] = dict(state="Executed", rawFor=p.rawFor // DGT, rawAgainst=p.rawAgainst // DGT,
                             adjustedFor=p.adjustedFor // DGT, adjustedAgainst=p.adjustedAgainst // DGT,
                             marks=p.analysis.appliedCount, paymentWei=paid[0].args.amount,
                             treasuryWei=c.w.eth.get_balance(c.treasury.address), readyAt=p.readyAt)
    c.save()
    print(f"PASS | proposal {pid} Executed | claimed 0.0001 ETH | treasury 0.0001 ETH | reserved balance 0")


if __name__ == "__main__":
    from .cli import main
    main("scenario")
