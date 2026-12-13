"""End-to-end file integrity check using a disposable, loopback-only Anvil."""

import argparse
import json
import secrets
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager

from .chain import ROOT, call, proposal, references, rpc, run
from .storage import get, open_store, put
from .verify import verify_file

CHAIN = 31337
DIR = ROOT / "runtime" / "step3"
DB = DIR / "objects.db"
FILES = {"model": "model.bin", "data": "snapshot.json", "report": "report.json"}
VERSION = "0x" + b"stub-v1".ljust(32, b"\0").hex()
DGT = 10**18


@contextmanager
def local_anvil():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    node = subprocess.Popen(
        ["anvil", "--host", "127.0.0.1", "--port", str(port), "--chain-id", str(CHAIN),
         "--quiet", "--no-cors", "--hardfork", "cancun"],
        cwd=ROOT, stdout=subprocess.DEVNULL,
    )
    try:
        for _ in range(200):
            if node.poll() is not None:
                raise RuntimeError("Anvil stopped during startup")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.05)
        else:
            raise RuntimeError("Anvil did not start")
        if int(rpc(url, "eth_chainId"), 16) != CHAIN or rpc(url, "eth_blockNumber") != "0x0":
            raise RuntimeError("Expected a fresh local Anvil chain")
        rpc(url, "anvil_setBlockTimestampInterval", 1)
        yield url
    finally:
        if node.poll() is None:
            node.terminate()
            try:
                node.wait(timeout=5)
            except subprocess.TimeoutExpired:
                node.kill()
                node.wait()


def deploy(url, sender, name, *args):
    result = run("forge", "create", "--rpc-url", url, "--unlocked", "--from", sender,
                 "--broadcast", "--json", f"src/{name}.sol:{name}", "--constructor-args", *args)
    return json.loads(result)["deployedTo"]


def send(url, sender, target, signature, *args):
    receipt = json.loads(run("cast", "send", "--rpc-url", url, "--unlocked", "--from", sender,
                             "--json", target, signature, *args))
    if int(receipt["status"], 16) != 1:
        raise RuntimeError(f"Reverted transaction: {signature}")
    return receipt


def json_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def prepare_vote(url, model_hash):
    admin, oracle, recipient, alice, bob = rpc(url, "eth_accounts")[:5]
    token = deploy(url, admin, "GovernanceToken", admin, 1000 * DGT)
    treasury = deploy(url, admin, "Treasury", admin, admin)
    registry = deploy(url, admin, "SybilRegistry", admin)
    dao = deploy(url, admin, "DAOGovernance", token, treasury, registry,
                 admin, admin, admin, oracle, 60, 60, 120, 60)
    for target in (treasury, registry):
        send(url, admin, target, "bindGovernance(address)", dao)
    send(url, admin, registry, "registerModel(bytes32,bytes32)", VERSION, model_hash)
    send(url, admin, registry, "setActiveModelVersion(bytes32)", VERSION)
    send(url, admin, token, "transfer(address,uint256)", alice, 400 * DGT)
    send(url, admin, token, "transfer(address,uint256)", bob, 120 * DGT)
    send(url, admin, dao, "propose(address,uint256,string)", recipient, 10**17, "LR2 file check")
    pid = int(call(url, dao, "proposalCount()(uint256)"))
    p = proposal(url, dao, pid)
    votes = [(alice, "true", "0x" + secrets.token_hex(32)),
             (bob, "false", "0x" + secrets.token_hex(32))]
    for voter, choice, salt in votes:
        commitment = call(url, dao, "commitmentHash(uint256,address,bool,bytes32)(bytes32)",
                          pid, voter, choice, salt)
        send(url, voter, dao, "commitVote(uint256,bytes32)", pid, commitment)
    rpc(url, "evm_setNextBlockTimestamp", p["commitEnd"])
    for voter, choice, salt in votes:
        send(url, voter, dao, "revealVote(uint256,bool,bytes32)", pid, choice, salt)
    cutoff = rpc(url, "eth_getBlockByNumber", "latest", "false")
    meta = {"chainId": CHAIN, "dao": dao.lower(), "proposalId": pid, "modelVersion": "stub-v1",
            "cutoffBlock": int(cutoff["number"], 16), "cutoffHash": cutoff["hash"],
            "cutoffTime": int(cutoff["timestamp"], 16)}
    if meta["cutoffTime"] >= int(p["revealEnd"]):
        raise RuntimeError("The snapshot must precede revealEnd")
    at_cutoff = proposal(url, dao, pid, block=meta["cutoffBlock"])
    if at_cutoff["modelVersion"] != VERSION or int(at_cutoff["revealedCount"]) != len(votes):
        raise RuntimeError("Unexpected model or number of revealed votes")
    rows = []
    for voter in sorted([alice, bob], key=lambda address: int(address, 16)):
        ballot = call(url, dao, "getBallot(uint256,address)((bytes32,bool,bool,uint256))",
                      pid, voter, block=meta["cutoffBlock"])
        if ballot[1] is not True:
            raise RuntimeError("Expected a revealed vote")
        rows.append({"voter": voter.lower(), "weight": str(ballot[3])})
    rpc(url, "evm_setNextBlockTimestamp", p["revealEnd"])
    return dao, oracle, meta, rows


def demo(url):
    with open_store(DB) as db:
        model_hash = put(db, b"stub-model-artifact")
    dao, oracle, meta, rows = prepare_vote(url, model_hash)
    pid = meta["proposalId"]
    with open_store(DB) as db:
        data_hash = put(db, json_bytes({**meta, "voters": rows}))
        report_hash = put(db, json_bytes({**meta, "dataHash": data_hash, "mode": "integrity-test",
                                          "scores": [], "factors": [], "flags": []}))

    # Test fixture with zero marks. No classifier and no changes to vote weights.
    encoded = run("cast", "abi-encode", "f(uint256,address,uint256,bytes32,bytes32,bytes32,uint256)",
                  CHAIN, dao, pid, VERSION, data_hash, report_hash, 0)
    marks_hash = run("cast", "keccak", encoded)
    send(url, oracle, dao, "beginAnalysis(uint256,bytes32,bytes32,bytes32,bytes32,uint256)",
         pid, VERSION, data_hash, report_hash, marks_hash, 0)
    send(url, oracle, dao, "completeAnalysis(uint256)", pid)

    # Read the references back from the contracts, independently of the write inputs.
    block, expected = references(url, CHAIN, dao, pid)
    print(f"Anvil chain={CHAIN}  proposal={pid}  block={block}  model=stub-v1")
    print(f"DAO {dao}")
    with open_store(DB) as db:
        for kind, name in FILES.items():
            (DIR / name).write_bytes(get(db, expected[kind]))
    print("SQLite WAL: runtime/step3/objects.db  (3 objects exported)")
    labels = {"model": "SybilRegistry.modelHash", "data": "DAO.analysis.dataHash",
              "report": "DAO.analysis.reportHash"}
    for kind, name in FILES.items():
        print(f"{labels[kind]}\n  on-chain      {expected[kind]}")
        if not verify_file(DIR / name, expected[kind]):
            raise ValueError(f"Original rejected: {name}")

    # Keep the original intact. Modify one digit of a weight in a separate valid JSON file.
    original = (DIR / "snapshot.json").read_bytes()
    modified = original.replace(b'"weight":"400', b'"weight":"900', 1)
    if modified == original:
        raise ValueError("Test mutation did not change the file")
    copy = DIR / "tampered.json"
    copy.write_bytes(modified)
    print("One byte changed: 400 -> 900 DGT (same dataHash reference)")
    if verify_file(copy, expected["data"]):
        raise ValueError("Modified copy unexpectedly passed")
    print("PASS: 3 originals accepted, 1 modified copy rejected.")
    return dao, pid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hold", action="store_true", help="Keep Anvil running until Enter")
    args = parser.parse_args()
    print("LR2 step 3 | Building contracts and starting local Anvil...", flush=True)
    run("forge", "build", "--quiet")
    with local_anvil() as url:
        dao, pid = demo(url)
        if args.hold:
            print("\nRun in a second terminal from LR2:")
            print(f"python -m offchain.verify --rpc-url {url} --chain-id {CHAIN} --dao {dao} "
                  f"--proposal {pid} data runtime/step3/snapshot.json")
            input("Press Enter to stop this Anvil instance. ")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error, subprocess.TimeoutExpired) as exc:
        sys.exit(f"Step 3 error: {exc}")
