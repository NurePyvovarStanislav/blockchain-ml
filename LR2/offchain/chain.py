"""Foundry bindings used by the LR2 file verifier and local demonstration."""

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*args) -> str:
    """Pass arguments without a shell, including on Windows PowerShell."""
    proc = subprocess.run([str(arg) for arg in args], cwd=ROOT, capture_output=True,
                          timeout=120, encoding="utf-8", errors="replace")
    if proc.returncode:
        details = proc.stderr.strip() or proc.stdout.strip()
        raise RuntimeError(f"{args[0]} {args[1]} failed: {details}")
    return proc.stdout.strip()


def rpc(url, method, *params):
    return json.loads(run("cast", "rpc", "--rpc-url", url, method, *params))


def call(url, address, signature, *args, block="latest"):
    values = json.loads(run("cast", "call", "--rpc-url", url, "--block", block,
                            "--json", address, signature, *args))
    return values[0]


def _abi_type(field):
    if field["type"] == "tuple":
        return "(" + ",".join(map(_abi_type, field["components"])) + ")"
    return field["type"]


def _named(field, value):
    if field["type"] != "tuple":
        return value
    fields = field["components"]
    if not isinstance(value, list) or len(value) != len(fields):
        raise ValueError("Unexpected tuple returned by cast")
    return {f["name"]: _named(f, v) for f, v in zip(fields, value)}


def proposal(url, dao, proposal_id, block="latest"):
    """Read both nested structs using the actual ABI, without raw storage offsets."""
    artifact = ROOT / "out" / "DAOGovernance.sol" / "DAOGovernance.json"
    if not artifact.is_file():
        raise RuntimeError("Missing DAO ABI. Run forge build in LR2 first.")
    abi = json.loads(artifact.read_bytes())["abi"]
    output = next(f for f in abi if f.get("name") == "getProposal")["outputs"][0]
    signature = f"getProposal(uint256)({_abi_type(output)})"
    result = call(url, dao, signature, proposal_id, block=block)
    return _named(output, result)


def references(url, chain_id, dao, proposal_id):
    """All reads use one block height. No hashes come from local metadata."""
    if int(rpc(url, "eth_chainId"), 16) != chain_id:
        raise ValueError("Wrong chain ID")
    block = int(rpc(url, "eth_blockNumber"), 16)
    p = proposal(url, dao, proposal_id, block)
    analysis = p["analysis"]
    if analysis["completed"] is not True:
        raise ValueError("Analysis is not complete")
    registry = call(url, dao, "registry()(address)", block=block)
    model = call(url, registry, "modelHash(bytes32)(bytes32)", p["modelVersion"], block=block)
    expected = {"data": analysis["dataHash"], "report": analysis["reportHash"], "model": model}
    for digest in expected.values():
        if not digest.startswith("0x") or len(digest) != 66 or int(digest, 16) == 0:
            raise ValueError("Invalid or missing on-chain hash")
    return block, expected
