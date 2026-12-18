"""Register the pinned model with LR2 SybilRegistry on local Anvil only."""
import argparse
import json
import subprocess

from .version import MODEL, OUTPUT, VERSION, VERSION_ID, load_model, read, release_hash

LR2 = MODEL.parents[2] / "LR2"
RPC = "http://127.0.0.1:8545"
STATE = OUTPUT / "registry.json"
ZERO = "0x" + "00" * 32


def cast(command, *args):
    result = subprocess.run(["cast", command, "--rpc-url", RPC, *args], cwd=LR2,
                            check=True, stdout=subprocess.PIPE, text=True, timeout=60)
    return result.stdout.strip()


def rpc(method, *args):
    return json.loads(cast("rpc", method, *args))


def check_network():
    if int(rpc("eth_chainId"), 16) != 31337 or not rpc("web3_clientVersion").lower().startswith("anvil/"):
        raise ValueError("Expected local Anvil on chain 31337")


def send(state, name, *args):
    receipt = json.loads(cast("send", "--unlocked", "--from", state["admin"], "--json", *args))
    if int(receipt["status"], 16) != 1:
        raise ValueError(f"Failed transaction: {name}")
    if name == "deploy":
        state["registry"] = receipt["contractAddress"]
    state["transactions"][name] = {"hash": receipt["transactionHash"],
                                   "block": int(receipt["blockNumber"], 16),
                                   "gas": int(receipt["gasUsed"], 16)}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE)
    print(f"{name} | {receipt['transactionHash']}")


def registered(address):
    return cast("call", address, "modelHash(bytes32)(bytes32)", VERSION_ID).lower()


def active(address):
    return cast("call", address, "activeModelVersion()(bytes32)").lower()


def run(check=False):
    digest = release_hash()
    load_model(MODEL, digest)
    check_network()
    state = read(STATE) if STATE.exists() else None
    code = cast("code", state["registry"]) if state else "0x"
    if check and code == "0x":
        raise ValueError("No local registry. Start Anvil and run python -m ml.register")
    if not check:
        subprocess.run(["forge", "build", "src/SybilRegistry.sol", "--quiet"], cwd=LR2, check=True)
    artifact = read(LR2 / "out/SybilRegistry.sol/SybilRegistry.json")
    if code == "0x":
        admin = rpc("eth_accounts")[0]
        state = dict(chainId=31337, admin=admin, version=VERSION, versionId=VERSION_ID,
                     sha256=digest, transactions={})
        # One static ABI argument, constructor(address admin).
        init = artifact["bytecode"]["object"] + admin[2:].zfill(64)
        send(state, "deploy", "--create", init)
        code = cast("code", state["registry"])
    address = state["registry"]
    if code.lower() != artifact["deployedBytecode"]["object"].lower():
        raise ValueError("Registry code mismatch. Use a separate Anvil instance")
    if state["versionId"] != VERSION_ID or state["sha256"] != digest:
        raise ValueError("Local record belongs to another release")
    print(f"ANVIL | 31337 | SybilRegistry {address}")
    stored = registered(address)
    if stored == ZERO and not check:
        send(state, "registerModel", address, "registerModel(bytes32,bytes32)", VERSION_ID, digest)
        stored = registered(address)
    if stored != digest:
        raise ValueError("Registry hash differs from the release")
    current = active(address)
    if current == ZERO and not check:
        send(state, "setActiveModelVersion", address, "setActiveModelVersion(bytes32)", VERSION_ID)
        current = active(address)
    if current != VERSION_ID:
        raise ValueError("Another version is active or activation is missing")
    load_model(MODEL, stored)
    print(f"modelHash | {stored}")
    print(f"activeModelVersion | {VERSION}")
    print("PASS | step 5 | registry and file match" + (" | read only" if check else ""))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="read only, no deployment or writes")
    try:
        run(parser.parse_args().check)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        raise SystemExit(f"Registration stopped: {error}") from error
