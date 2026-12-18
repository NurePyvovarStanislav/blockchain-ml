"""Frozen synthetic history -> deterministic snapshot, decisions and ordered hashes."""
import hashlib
import json

import pandas as pd
from eth_abi import encode
from web3 import Web3

from ml import prepare, version

ROOT = prepare.ROOT
LR2 = ROOT.parent / "LR2"
OUTPUT = ROOT / "runtime" / "step6"


class Refused(Exception):
    """Only fixed, non-secret messages may reach the operator."""


def require(ok, message):
    if not ok:
        raise Refused(message)


def pack(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def sha(data):
    return "0x" + hashlib.sha256(data).hexdigest()


def load_wallets(path):
    # Read pairs before converting to a dict to catch duplicate JSON keys.
    pairs = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=lambda p: p)
    require(isinstance(pairs, list) and pairs and all(isinstance(p, tuple) for p in pairs), "Invalid wallet map")
    require(all(Web3.is_address(a) and Web3.is_address(b) for a, b in pairs), "Invalid wallet address")
    mapping = {a.lower(): b.lower() for a, b in pairs}
    require(len(set(mapping.values())) == len(mapping) == len(pairs), "Duplicate wallet or profile")
    return mapping


def history(model):
    # No labels, predictions, owners, scenario lists or current voting choices.
    data = prepare.DATA
    files = version.read(data / "manifest.json")["files"]
    for name in ("features.csv", "proposals.csv", "votes.csv", "funding_links.csv"):
        raw = (data / name).read_bytes().replace(b"\r\n", b"\n")
        require(sha(raw)[2:] == files[name], "History SHA-256 mismatch")
    f = prepare.subset(data / "features.csv", "split", ["test"]).set_index(
        "address", verify_integrity=True).sort_index()
    polls = prepare.subset(data / "proposals.csv", "split", ["test"]).set_index("proposal_id")
    votes = prepare.subset(data / "votes.csv", "address", f.index)
    links = prepare.subset(data / "funding_links.csv", "address", f.index)
    start = votes.proposal_id.map(polls.start)
    end = votes.proposal_id.map(polls.end)
    require(f.cutoff.nunique() == 1 and (votes.created.ge(start) & votes.created.lt(end)
            & end.le(votes.address.map(f.cutoff))).all(), "Invalid history window")
    votes["delay_hours"] = (votes.created - start) / 3600
    x = version.matrix(model, prepare.build_features(f, votes))
    return dict(cutoff=int(f.cutoff.iloc[0]), features=list(x), profiles=x.index.tolist(),
                matrix=x.to_numpy().tolist(), links=links[["address", "source"]].values.tolist(),
                votes=votes[["address", "proposal_id", "choice"]].values.tolist())


def snapshot(model, meta, voters, mapping):
    window = history(model)
    ids = set(window["profiles"])
    require(set(mapping.values()) <= ids, "Only test profiles are allowed")
    require(voters.keys() <= mapping.keys(), "Missing voter profile in wallets.json")
    rows = [dict(voter=a, profile=mapping[a], weight=str(voters[a])) for a in sorted(voters)]
    return pack(dict(**meta, mode="synthetic-test", voters=rows, history=window))


def decide(model, data):
    """Replay uses the exact bytes committed by dataHash, not a second CSV read."""
    doc = json.loads(data)
    h = doc["history"]
    x = pd.DataFrame(h["matrix"], index=h["profiles"], columns=h["features"])
    links = pd.DataFrame(h["links"], columns=["address", "source"])
    votes = pd.DataFrame(h["votes"], columns=["address", "proposal_id", "choice"])
    result = version.predict_matrix(model, x, links, votes)
    groups = {int(k): sha(pack(sorted(part.index))) for k, part in
              result[result.cluster >= 0].groupby("cluster")}
    decisions, flags = [], []
    for voter in doc["voters"]:
        addr, profile = voter["voter"], voter["profile"]
        cluster = int(result.loc[profile, "cluster"])
        score = float(result.loc[profile, "LR"])
        # Additive terms of the LR logit. DBSCAN is a separate decision.
        terms = x.loc[profile].to_numpy() * model["lr"]["coef"]
        decisions.append(dict(voter=addr, profile=profile, score=score, groupId=groups.get(cluster),
                              candidate=score >= model["lr"]["threshold"],
                              contributions=dict(zip(x.columns, terms.tolist()))))
        if cluster >= 0:
            flags.append(dict(voter=addr, groupId=groups[cluster]))
    return pack(dict(chainId=doc["chainId"], dao=doc["dao"], proposalId=doc["proposalId"],
                     modelVersion=doc["modelVersion"], modelHash=doc["modelHash"], dataHash=sha(data),
                     threshold=model["lr"]["threshold"], intercept=model["lr"]["intercept"],
                     scores=decisions, flags=flags))


def prefixes(report):
    """Exactly keccak256(abi.encode(...)) as in DAOGovernance.sol."""
    r = json.loads(report)
    flags = r["flags"]
    addresses = [m["voter"] for m in flags]
    require(addresses == sorted(set(addresses)), "Unsorted or duplicate flags")
    seed = encode(["uint256", "address", "uint256", "bytes32", "bytes32", "bytes32", "uint256"],
                  [r["chainId"], r["dao"], r["proposalId"], Web3.to_bytes(hexstr=r["modelVersion"]),
                   Web3.to_bytes(hexstr=r["dataHash"]), hashlib.sha256(report).digest(),
                   len(flags)])
    hashes = [Web3.keccak(seed)]
    for mark in flags:
        hashes.append(Web3.keccak(encode(["bytes32", "address", "bytes32"],
            [hashes[-1], mark["voter"], Web3.to_bytes(hexstr=mark["groupId"])])))
    return hashes
