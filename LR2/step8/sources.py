"""Read verification results per address. No wallet API or transaction submission."""
import json
import os
import subprocess
import time
from urllib import request, error

from web3 import Web3

from offchain.oracle import require
from .deploy import constructor, runtime
from .network import EXPLORER, NAMES, ROOT, SEPOLIA, artifacts
from .rpc import stage

API = "https://sourcify.dev/server/v2/contract"
MATCHES = ("match", "exact_match")


def rebuild(w, state):
    """Compare *complete* deployment input, including metadata and constructor arguments."""
    builds = artifacts()
    addresses = []
    for name in NAMES:
        stage(w, "rebuild " + name)
        info = state["contracts"][name]
        rec = state["tx"]["deploy." + name]
        require((info["address"], info["tx"], info["block"]) ==
                (rec["address"], rec["hash"], rec["block"]), name + ": deployment record mismatch")
        artifact = builds[name]
        init, args = constructor(w, artifact, name, state["roles"], addresses, (180, 180, 600, 60))
        inputs = next(t["inputs"] for t in artifact["abi"] if t["type"] == "constructor")
        encoded = w.codec.encode([i["type"] for i in inputs], args)
        tx = w.eth.get_transaction(info["tx"])
        require(not tx.get("to") and tx["from"] == state["roles"]["admin"] and tx["value"] == 0
                and Web3.to_hex(tx["hash"]) == info["tx"] and tx["blockNumber"] == info["block"]
                and Web3.to_hex(tx["blockHash"]) == rec["blockHash"]
                and Web3.to_hex(encoded).lower() == info["constructorArgs"].lower()
                and bytes(tx["input"]) == Web3.to_bytes(hexstr=init.data_in_transaction),
                f"{name}: deployment input mismatch. Restore the original sources and settings")
        code = runtime(w, name, artifact, rec)
        require(Web3.to_hex(Web3.keccak(code)) == info["runtimeHash"], name + ": runtime hash mismatch")
        addresses.append(info["address"])
        print("BUILD OK |", name, "| creation + constructor + runtime", flush=True)


def etherscan_kind(src, name, address):
    if not (src.get("SourceCode") or "").strip():
        return "unverified"
    if (src.get("ContractName") != name or "0.8.28+" not in str(src.get("CompilerVersion"))
            or str(src.get("OptimizationUsed")) != "1" or str(src.get("Runs")) != "200"):
        return "metadata_mismatch"
    if "SimilarMatch" not in src:
        return "unknown_match"
    similar = str(src.get("SimilarMatch") or "").strip().lower()
    if similar in ("", "0x", "0x" + "0" * 40, address.lower()):
        return "verified"
    return "similar" if Web3.is_address(similar) else "unknown_match"


def lookup(address):
    url = (f"{API}/{SEPOLIA}/{address}"
           "?fields=compilation.name,deployment.transactionHash")
    req = request.Request(url, headers={"Accept": "application/json", "User-Agent": "LR2-source-check/1.0"})
    for delay in (0, 2, 5):
        if delay:
            time.sleep(delay)
        try:
            with request.urlopen(req, timeout=22) as res:
                obj = json.load(res)
            if isinstance(obj, dict) and "match" in obj:
                return obj
        except error.HTTPError as exc:
            if exc.code == 404:
                return None
            if exc.code not in (408, 429, 500, 502, 503, 504):
                raise ValueError(f"Sourcify returned HTTP {exc.code}") from None
        except (OSError, ValueError):
            pass
    raise ValueError("Sourcify API unavailable. Retry verification only")


def check_sourcify(obj, name, info):
    if obj is None:
        return None
    require(str(obj.get("chainId")) == str(SEPOLIA)
            and str(obj.get("address")).lower() == info["address"].lower(),
            f"{name}: Sourcify address or network mismatch")
    if obj.get("match") is None and obj.get("runtimeMatch") is None:
        return None
    comp, deployment = obj.get("compilation") or {}, obj.get("deployment") or {}
    require(isinstance(comp, dict) and isinstance(deployment, dict)
            and comp.get("name") == name, f"{name}: unexpected Sourcify compilation")
    creation_tx = deployment.get("transactionHash")
    require(not creation_tx or str(creation_tx).lower() == info["tx"].lower(),
            f"{name}: Sourcify deployment transaction mismatch")
    require(obj.get("match") in MATCHES and obj.get("runtimeMatch") in MATCHES
            and obj.get("creationMatch") in (*MATCHES, None), f"{name}: no confirmed runtime match")
    return obj["runtimeMatch"], obj.get("creationMatch")


def run_forge(command, key=None):
    env = os.environ.copy()
    for field in ("ETHERSCAN_API_KEY", "VERIFIER_API_KEY", "VERIFIER_URL"):
        env.pop(field, None)
    if key:
        env["ETHERSCAN_API_KEY"] = key
    try:
        result = subprocess.run(command + ["--watch"], cwd=ROOT, env=env, timeout=150,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        print("Forge source submission exit", result.returncode, "| checking public status", flush=True)
    except subprocess.TimeoutExpired:
        print("Forge timeout | checking public status", flush=True)


def sourcify(name, info):
    result = check_sourcify(lookup(info["address"]), name, info)
    if result is not None:
        return result
    print(f"{name} | no record yet, submitting sources to Sourcify via Forge", flush=True)
    run_forge(["forge", "verify-contract", info["address"], f"src/{name}.sol:{name}",
               "--chain", str(SEPOLIA), "--verifier", "sourcify",
               "--creation-transaction-hash", info["tx"]])
    for delay in (2, 4, 6, 10, 12):
        time.sleep(delay)
        result = check_sourcify(lookup(info["address"]), name, info)
        if result:
            return result
    raise ValueError(name + ": no confirmed Sourcify record yet")


def source_url(address, method):
    if method == "Sourcify":
        return f"https://repo.sourcify.dev/{SEPOLIA}/{address}"
    return f"{EXPLORER}/address/{address}#code"


def label(proof):
    if proof["provider"] == "Etherscan":
        return "Etherscan"
    return "Sourcify · " + ("Exact Match" if proof["runtimeMatch"] == "exact_match" else "Match")


def confirm(name, info, key, explorer_source, verify_command):
    address = info["address"]
    kind = "not_checked"
    if key:
        try:
            kind = etherscan_kind(explorer_source(address, key), name, address)
            if kind == "unverified":
                # Check once more before submitting. A queued job is not a successful result.
                time.sleep(3)
                kind = etherscan_kind(explorer_source(address, key), name, address)
                if kind == "unverified":
                    run_forge(verify_command(name, info), key)
                    for _ in range(6):
                        time.sleep(5)
                        kind = etherscan_kind(explorer_source(address, key), name, address)
                        if kind != "unverified":
                            break
        except ValueError:
            kind = "unavailable"
        print(f"{name} | Etherscan: {kind}", flush=True)
    proof = dict(etherscan=kind, creationInputChecked=True, runtimeChecked=True)
    if kind == "verified":
        proof.update(provider="Etherscan")
    else:
        # SimilarMatch is never accepted as independent confirmation for this address.
        runtime_match, creation_match = sourcify(name, info)
        proof.update(provider="Sourcify", runtimeMatch=runtime_match, creationMatch=creation_match)
    proof["sourceUrl"] = source_url(address, proof["provider"])
    return proof
