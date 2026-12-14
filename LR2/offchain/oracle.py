"""Deterministic LR2 oracle for an already deployed DAO on local Anvil."""

import argparse
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

from .chain import ROOT, call, proposal, references, rpc, run
from .step3 import CHAIN, json_bytes, send
from .storage import get, open_store, put, sha256

DIR = ROOT / "runtime" / "step4"
MODEL = Path(__file__).with_name("demo30.json")
NAME = "stub-demo30-v1"
VERSION = "0x" + NAME.encode().ljust(32, b"\0").hex()
GROUP = "0x" + b"demo30".ljust(32, b"\0").hex()
ADDRESS = re.compile(r"0x[0-9a-f]{40}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def members(artifact):
    spec = json.loads(artifact)
    group = spec["members"]
    require(spec["modelVersion"] == NAME and spec["group"] == "demo30", "Wrong stub")
    require(len(group) == len(set(group)) == 30, "Expected 30 distinct addresses")
    require(all(ADDRESS.fullmatch(v) and int(v, 16) for v in group), "Invalid member")
    return set(group)


def classify(voters, group):
    """Test fixture only. A future model can replace this decision function."""
    selected = {row["voter"] for row in voters} & group
    ordered = sorted(selected, key=lambda voter: int(voter, 16))
    return [{"voter": voter, "groupId": GROUP} for voter in ordered]


def logs_for(url, contract, event, pid, first, last):
    topic = run("cast", "keccak", event)
    query = {"address": contract, "fromBlock": hex(first), "toBlock": hex(last),
             "topics": [topic, f"0x{pid:064x}"]}
    return rpc(url, "eth_getLogs", json.dumps(query))


def snapshot(url, dao, pid, p, last):
    """Reconstruct a repeatable cutoff. Discard support, never export salts."""
    first = int(p["snapshotBlock"]) + 1
    logs = logs_for(url, dao, "VoteRevealed(uint256,address,bool,uint256)", pid, first, last)
    weights = {}
    cutoff = first
    for log in logs:
        voter = "0x" + log["topics"][2][-40:].lower()
        require(not log.get("removed") and voter not in weights, "Inconsistent reveal log")
        # Event data contains two ABI words: support and original weight.
        require(len(log["data"]) == 130, "Invalid VoteRevealed data")
        weights[voter] = str(int(log["data"][-64:], 16))
        cutoff = max(cutoff, int(log["blockNumber"], 16))
    require(len(weights) == int(p["revealedCount"]), "Incomplete reveal history")
    block = rpc(url, "eth_getBlockByNumber", hex(cutoff), "false")
    timestamp = int(block["timestamp"], 16)
    require(timestamp < int(p["revealEnd"]), "Cutoff outside voting window")
    meta = {"chainId": CHAIN, "dao": dao.lower(), "proposalId": pid, "modelVersion": NAME,
            "cutoffBlock": cutoff, "cutoffHash": block["hash"], "cutoffTime": timestamp}
    return meta, [{"voter": v, "weight": weights[v]} for v in sorted(weights)]


def hash_chain(dao, pid, data_hash, report_hash, flags):
    """Return h0 and every prefix for comparison with the DAO's rollingHash."""
    seed = run("cast", "abi-encode", "f(uint256,address,uint256,bytes32,bytes32,bytes32,uint256)",
               CHAIN, dao, pid, VERSION, data_hash, report_hash, len(flags))
    hashes = [run("cast", "keccak", seed)]
    for mark in flags:
        encoded = run("cast", "abi-encode", "f(bytes32,address,bytes32)",
                      hashes[-1], mark["voter"], mark["groupId"])
        hashes.append(run("cast", "keccak", encoded))
    return hashes


def checked_progress(analysis, data_hash, report_hash, hashes):
    """Refuse a new header or a mismatched prefix after an interruption."""
    count = len(hashes) - 1
    done = int(analysis["appliedCount"])
    require(analysis["dataHash"] == data_hash and analysis["reportHash"] == report_hash
            and analysis["marksHash"] == hashes[-1] and int(analysis["expectedCount"]) == count,
            "Analysis header differs from the local report")
    require(0 <= done <= count and analysis["rollingHash"] == hashes[done],
            "Applied marks do not match the expected prefix")
    require(not analysis["completed"] or done == count, "Incomplete result")
    return done


def submit(url, dao, pid, oracle, batch_size=30):
    """Send only the remaining oracle calls. The caller never needs a private key."""
    endpoint = urlsplit(url)
    require(endpoint.scheme == "http" and endpoint.hostname in {"127.0.0.1", "localhost", "::1"}
            and endpoint.username is None, "Use local Anvil only")
    require(ADDRESS.fullmatch(dao.lower()) and ADDRESS.fullmatch(oracle.lower()) and pid > 0,
            "Invalid address or proposal ID")
    require(int(rpc(url, "eth_chainId"), 16) == CHAIN
            and rpc(url, "web3_clientVersion").lower().startswith("anvil"), "Wrong network")
    current = call(url, dao, "currentOracle()(address)")
    role = call(url, dao, "ORACLE_ROLE()(bytes32)")
    require(current.lower() == oracle.lower()
            and call(url, dao, "hasRole(bytes32,address)(bool)", role, oracle), "Wrong oracle")
    limit = int(call(url, dao, "MAX_MARKS_BATCH()(uint256)"))
    require(1 <= batch_size <= limit, f"Batch size must be 1..{limit}")
    last = int(rpc(url, "eth_blockNumber"), 16)
    p = proposal(url, dao, pid, last)
    require(p["modelVersion"] == VERSION, "Unsupported proposal version")
    registry = call(url, dao, "registry()(address)", block=last)
    artifact = MODEL.read_bytes()
    registered = call(url, registry, "modelHash(bytes32)(bytes32)", VERSION, block=last)
    require(registered == sha256(artifact), "Model artifact hash mismatch")
    meta, voters = snapshot(url, dao, pid, p, last)
    flags = classify(voters, members(artifact))
    with open_store(DIR / "objects.db") as db:
        put(db, artifact)
        data_hash = put(db, json_bytes({**meta, "voters": voters}))
        report = {**meta, "dataHash": data_hash, "mode": "stub", "modelHash": registered,
                  "scores": [], "factors": ["demo30 membership"], "flags": flags}
        report_hash = put(db, json_bytes(report))
    hashes = hash_chain(dao, pid, data_hash, report_hash, flags)
    sent = []

    def publish(method, *args):
        block = rpc(url, "eth_getBlockByNumber", hex(meta["cutoffBlock"]), "false")
        require(block["hash"] == meta["cutoffHash"], "Cutoff block changed")
        require(int(call(url, dao, "state(uint256)(uint8)", pid)) == 2, "Not AwaitingAnalysis")
        require(not call(url, dao, "paused()(bool)"), "DAO paused")
        receipt = send(url, oracle, dao, method, pid, *args)
        tx = receipt["transactionHash"]
        sent.append(tx)
        print(f"{method.split('(')[0]:17s} {tx}", flush=True)

    a = proposal(url, dao, pid)["analysis"]
    if not a["started"]:
        publish("beginAnalysis(uint256,bytes32,bytes32,bytes32,bytes32,uint256)",
                VERSION, data_hash, report_hash, hashes[-1], len(flags))
        a = proposal(url, dao, pid)["analysis"]
    done = checked_progress(a, data_hash, report_hash, hashes)
    while done < len(flags):
        batch = flags[done:done + batch_size]
        addresses = "[" + ",".join(m["voter"] for m in batch) + "]"
        groups = "[" + ",".join(m["groupId"] for m in batch) + "]"
        publish("submitMarks(uint256,address[],bytes32[])", addresses, groups)
        a = proposal(url, dao, pid)["analysis"]
        new_done = checked_progress(a, data_hash, report_hash, hashes)
        require(new_done == done + len(batch), "Unexpected batch progress")
        done = new_done
    if not a["completed"]:
        publish("completeAnalysis(uint256)")
    final = proposal(url, dao, pid)["analysis"]
    checked_progress(final, data_hash, report_hash, hashes)
    block, expected = references(url, CHAIN, dao, pid)
    with open_store(DIR / "objects.db") as db:
        for kind, name in [("data", "snapshot.json"), ("report", "report.json"), ("model", "model.json")]:
            (DIR / name).write_bytes(get(db, expected[kind]))
    print(f"Oracle OK: {done}/{len(flags)} marks, {len(sent)} tx, rollingHash = marksHash, block {block}")
    return sent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rpc-url", required=True)
    parser.add_argument("--dao", required=True)
    parser.add_argument("--proposal", type=int, required=True)
    parser.add_argument("--oracle", required=True)
    parser.add_argument("--batch-size", type=int, default=30)
    args = parser.parse_args()
    submit(args.rpc_url, args.dao, args.proposal, args.oracle, args.batch_size)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error, subprocess.TimeoutExpired) as exc:
        sys.exit(f"Oracle error: {exc}")
