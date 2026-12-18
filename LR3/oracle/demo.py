"""Private Anvil integration test. Only the fixture builder knows the LR2 demo roster."""
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from eth_abi import encode
from eth_account import Account
from web3 import Web3

from . import chain, store
from .decision import LR2, OUTPUT, ROOT, Refused, decide, pack, prepare, require, sha, version

DGT = 10**18


@contextmanager
def anvil():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    node = subprocess.Popen(["anvil", "--host", "127.0.0.1", "--port", str(port), "--no-cors",
                             "--chain-id", "31337", "--accounts", "35", "--hardfork", "cancun",
                             "--silent"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        w = Web3(Web3.HTTPProvider(f"http://127.0.0.1:{port}", exception_retry_configuration=None))
        for _ in range(160):
            require(node.poll() is None, "Anvil startup failed")
            if w.is_connected():
                break
            time.sleep(0.1)
        require(w.eth.chain_id == 31337 and w.eth.block_number == 0 and
                w.client_version.lower().startswith("anvil/"), "Need fresh Anvil")
        yield w
    finally:
        if node.poll() is None:
            node.terminate()
            try:
                node.wait(timeout=5)
            except subprocess.TimeoutExpired:
                node.kill()
                node.wait()


def send(w, fn, sender, value=0):
    tx = fn.transact({"from": sender, "value": value, "gas": 10_000_000})
    receipt = w.eth.wait_for_transaction_receipt(tx, timeout=20)
    require(receipt.status == 1, "Anvil setup transaction reverted")
    return receipt


def setup(w, folder):
    admin, recipient, *accounts = w.eth.accounts
    voters = accounts[:32]
    oracle = Account.create()
    w.eth.wait_for_transaction_receipt(w.eth.send_transaction(
        {"from": admin, "to": oracle.address, "value": 10**18}))

    def deploy(name, *args):
        tx = send(w, chain.contract(w, name).constructor(*args), admin)
        return chain.contract(w, name, tx.contractAddress)

    token = deploy("GovernanceToken", admin, 1000 * DGT)
    treasury = deploy("Treasury", admin, admin)
    reg = deploy("SybilRegistry", admin)
    dao = deploy("DAOGovernance", token.address, treasury.address, reg.address,
                 admin, admin, admin, oracle.address, 300, 300, 1800, 60)
    start = w.eth.block_number
    for obj in [treasury, reg]:
        send(w, obj.functions.bindGovernance(dao.address), admin)
    send(w, reg.functions.registerModel(version.VERSION_ID, version.release_hash()), admin)
    send(w, reg.functions.setActiveModelVersion(version.VERSION_ID), admin)
    send(w, treasury.functions.deposit(), admin, 10**18)
    # The first two profiles in lexicographic order outside demo30 are controls.
    roster = sorted(version.read(LR2 / "offchain" / "demo30.json")["members"])
    ids = prepare.subset(prepare.DATA / "features.csv", "split", ["test"]).address
    profiles = sorted(set(ids) - set(roster))[:2] + roster
    require(len(set(profiles)) == len(voters) == 32, "Invalid test roster")
    (folder / "wallets.json").write_text(json.dumps(dict(zip(voters, profiles)), indent=2))
    for voter, units in zip(voters, [400, 120] + [16]*30):
        send(w, token.functions.transfer(voter, units*DGT), admin)
    public = dict(chainId=31337, dao=dao.address, registry=reg.address, token=token.address,
                  treasury=treasury.address, oracle=oracle.address, startBlock=start)
    (folder / "contracts.json").write_bytes(pack(public))
    with os.fdopen(os.open(folder / ".env", os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "w") as fh:
        fh.write(f"ORACLE_CHAIN_ID=31337\nORACLE_DAO={dao.address}\nORACLE_START_BLOCK={start}\n"
                 f"ORACLE_RPC_URL={w.provider.endpoint_uri}\nORACLE_PRIVATE_KEY={Web3.to_hex(oracle.key)}\n")
    print(f"ANVIL | 31337 | DAO {dao.address} | {version.VERSION}", flush=True)
    return dao, reg, voters, admin, recipient, oracle.address


def vote(w, dao, admin, recipient, voters, reveal_count):
    fn = dao.functions
    send(w, fn.propose(recipient, 10**17, "LR3 local oracle"), admin)
    pid = fn.proposalCount().call()
    p = fn.getProposal(pid).call()
    salts = [secrets.token_bytes(32) for _ in voters]
    for i, voter in enumerate(voters):
        commitment = Web3.keccak(encode(["uint256", "address", "uint256", "address", "bool", "bytes32"],
                                      [31337, dao.address, pid, voter, i == 0, salts[i]]))
        send(w, fn.commitVote(pid, commitment), voter)
    w.manager.request_blocking("evm_setNextBlockTimestamp", [p.commitEnd])
    for i, voter in enumerate(voters[:reveal_count]):
        send(w, fn.revealVote(pid, i == 0, salts[i]), voter)
    w.manager.request_blocking("evm_setNextBlockTimestamp", [p.revealEnd])
    w.manager.request_blocking("evm_mine", [])
    p = fn.getProposal(pid).call()
    require(fn.state(pid).call() == 2 and p.revealedCount == reveal_count, "Wrong reveal count")
    print(f"VOTE | id={pid} | commit={len(voters)} | reveal={p.revealedCount} | "
          f"{p.rawFor//DGT} FOR / {p.rawAgainst//DGT} AGAINST", flush=True)
    return pid


def verify_bytes(data, report, a):
    require(sha(data) == Web3.to_hex(a.dataHash) and sha(report) == Web3.to_hex(a.reportHash),
            "On-chain SHA-256 mismatch")


def audit(w, folder, dao, reg, pid):
    p = dao.functions.getProposal(pid).call()
    a = p.analysis
    require(a.completed and a.rollingHash == a.marksHash, "Incomplete result")
    model = version.load_model(version.MODEL, Web3.to_hex(reg.functions.modelHash(p.modelVersion).call()))
    db = store.connect(folder)
    try:
        row = db.execute("SELECT * FROM jobs WHERE data_hash=?", (Web3.to_hex(a.dataHash),)).fetchone()
        data, report = row["snapshot"], row["report"]
        verify_bytes(data, report, a)
        require(decide(model, data) == report, "Inference replay mismatch")
        try:
            verify_bytes(data[:-1] + b" ", report, a)
        except Refused:
            pass
        else:
            raise Refused("Modified input accepted")
        txs = [dict(r) for r in db.execute("SELECT op,tx_hash,mined_block FROM txs WHERE job=? ORDER BY nonce",
                                           (row["job"],))]
        require(all(w.eth.get_transaction_receipt(t["tx_hash"]).status == 1 for t in txs), "Missing receipt")
        (folder / f"p{pid}-tx.json").write_text(json.dumps(txs, indent=2))
        (folder / f"p{pid}-input.json").write_bytes(data)
        (folder / f"p{pid}-report.json").write_bytes(report)
    finally:
        db.close()
    flags = json.loads(report)["flags"]
    require(len(flags) == a.appliedCount and len(json.loads(report)["scores"]) == p.revealedCount,
            "Unexpected output")
    for flag in flags:
        group = reg.functions.getGroup(pid, Web3.to_checksum_address(flag["voter"])).call()
        require(Web3.to_hex(group) == flag["groupId"], "Incorrect registry mark")
    events = {}
    for name in ("AnalysisStarted", "VoteAdjusted", "AnalysisCompleted"):
        records = chain.logs(getattr(dao.events, name)(), 0, w.eth.block_number, pid)
        events[name] = [Web3.to_hex(e.transactionHash) for e in records]
    require(len(events["AnalysisStarted"]) == len(events["AnalysisCompleted"]) == 1
            and len(events["VoteAdjusted"]) == len(flags), "Wrong event counts")
    proof = dict(events=events, applied=a.appliedCount, rollingHash=Web3.to_hex(a.rollingHash),
                 marksHash=Web3.to_hex(a.marksHash), dataHash=Web3.to_hex(a.dataHash),
                 reportHash=Web3.to_hex(a.reportHash), version=Web3.to_hex(p.modelVersion),
                 raw=[str(p.rawFor), str(p.rawAgainst)], adjusted=[str(p.adjustedFor), str(p.adjustedAgainst)])
    (folder / f"p{pid}-proof.json").write_text(json.dumps(proof, indent=2))
    print(f"AUDIT OK | id={pid} | model, input, report, replay, groups | modified copy rejected", flush=True)
    return flags


def run():
    subprocess.run(["forge", "build", "src", "--quiet"], cwd=LR2, check=True)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=OUTPUT, prefix="demo-"))
    print("RUN |", folder.relative_to(ROOT), flush=True)

    def worker(pid, *args):
        subprocess.run([sys.executable, "-m", "oracle", "once", "--local-run", folder.name,
                        "--proposal", str(pid), *args], cwd=ROOT, check=True)

    try:
        with anvil() as w:
            dao, reg, voters, admin, recipient, signer = setup(w, folder)
            pid = vote(w, dao, admin, recipient, voters, 32)
            worker(pid, "--limit", "2")
            a = dao.functions.getProposal(pid).call().analysis
            require(a.started and a.appliedCount == 5 and not a.completed, "Expected checkpoint")
            print("RESTART | new Python process, same SQLite and chain", flush=True)
            worker(pid)
            before = w.eth.get_transaction_count(signer)
            worker(pid)
            require(before == 4 == w.eth.get_transaction_count(signer), "Duplicate transaction")
            flags = audit(w, folder, dao, reg, pid)
            send(w, dao.functions.finalize(pid), admin)
            p = dao.functions.getProposal(pid).call()
            require((p.rawFor, p.rawAgainst, p.adjustedFor, p.adjustedAgainst) ==
                    (400*DGT, 600*DGT, 400*DGT, 480*DGT) and p.analysis.appliedCount == 10
                    and dao.functions.state(pid).call() == 5, "Unexpected demo30 result")
            print("RESULT | 10/30 | 400 FOR / 480 AGAINST | Rejected | 4 oracle tx | duplicates 0", flush=True)
            # A marked voter from proposal 1 commits but does not reveal on proposal 2.
            hidden = Web3.to_checksum_address(flags[0]["voter"])
            pid = vote(w, dao, admin, recipient, voters[:2] + [hidden], 2)
            worker(pid)
            audit(w, folder, dao, reg, pid)
            require(dao.functions.getProposal(pid).call().analysis.expectedCount == 0
                    and w.eth.get_transaction_count(signer) == before + 2
                    and not dao.functions.getBallot(pid, hidden).call().revealed
                    and reg.functions.getGroup(pid, hidden).call() == bytes(32), "Unexpected empty result")
            print("EMPTY OK | 1 unrevealed excluded | 0 marks | begin + complete")
            print("PASS | step 6 | Anvil")
    finally:
        (folder / ".env").unlink(missing_ok=True)
