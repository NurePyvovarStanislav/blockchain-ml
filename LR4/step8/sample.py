"""E14. Read-only quotes. No private keys, signing, broadcasting or mainnet deployment."""

import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import requests
from eth_abi import decode, encode
from web3 import Web3

DIR = Path(__file__).resolve().parent
LR2 = DIR.parents[1] / "LR2"
L1 = "https://ethereum-rpc.publicnode.com"
L2 = "https://arb1.arbitrum.io/rpc"
NODE = "0x00000000000000000000000000000000000000C8"
SRC = LR2 / "deployments/31337.json"
D = json.loads(SRC.read_text(encoding="utf-8-sig"))


def now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def selector(s):
    return bytes(Web3.keccak(text=s)[:4])


def payloads():
    a = D["roles"]["admin"]
    t, v, r, g = [
        D["contracts"][n]["address"]
        for n in ("GovernanceToken", "Treasury", "SybilRegistry", "DAOGovernance")
    ]
    # ABI size of commitVote is constant. This dummy commitment contains no voting secret.
    data = selector("commitVote(uint256,bytes32)") + encode(
        ["uint256", "bytes32"], [1, bytes.fromhex(D["hashes"]["report"][2:])]
    )
    out = {"commitVote": (g, False, data)}
    for k, args in [
        ("GovernanceToken", (a, 1000 * 10**18)),
        ("Treasury", (a, a)),
        ("SybilRegistry", (a,)),
        ("DAOGovernance", (t, v, r, a, a, a, D["roles"]["oracle"], 60, 60, 120, 60)),
    ]:
        obj = json.loads(
            (LR2 / "out" / f"{k}.sol" / f"{k}.json").read_text(encoding="utf-8")
        )
        f = Web3().eth.contract(abi=obj["abi"], bytecode=obj["bytecode"]["object"])
        out[k] = (
            "0x" + "00" * 20,
            True,
            bytes.fromhex(f.constructor(*args).data_in_transaction[2:]),
        )
    return out


def rpc(url, method, params=()):
    if method not in (
        "eth_chainId",
        "eth_call",
        "eth_getBlockByNumber",
        "eth_gasPrice",
    ):
        raise ValueError(method)
    response = requests.post(
        url,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)},
        timeout=18,
    )
    response.raise_for_status()
    result = response.json()
    if "result" not in result:
        raise ValueError(str(result.get("error"))[:160])
    return result["result"]


def block(url):
    b = rpc(url, "eth_getBlockByNumber", ["latest", False])
    return dict(
        height=int(b["number"], 16),
        hash=b["hash"],
        utc=datetime.fromtimestamp(int(b["timestamp"], 16), UTC).isoformat(),
    )


def quote(item, height):
    addr, create, data = item
    arg = selector("gasEstimateL1Component(address,bool,bytes)") + encode(
        ["address", "bool", "bytes"], [addr, create, data]
    )
    obj = {
        "from": D["roles"]["admin" if create else "alice"],
        "to": NODE,
        "data": "0x" + arg.hex(),
    }
    result = rpc(L2, "eth_call", [obj, hex(height)])
    b, p, estimate = decode(["uint64", "uint256", "uint256"], bytes.fromhex(result[2:]))
    return dict(
        bytes=len(data),
        payload_sha256=hashlib.sha256(data).hexdigest(),
        l1_gas=b,
        base_wei=p,
        parent_estimate_wei=estimate,
        raw=result,
    )


def collect(n, payload):
    with ThreadPoolExecutor(5) as pool:
        start = now()
        l1 = pool.submit(rpc, L1, "eth_gasPrice")
        eth = pool.submit(block, L1)
        arb = pool.submit(block, L2)
        b1, b2 = eth.result(), arb.result()
        prices = pool.map(lambda x: quote(x, b2["height"]), payload.values())
        items = dict(zip(payload, prices))
        raw = l1.result()
    return dict(
        experiment="E14",
        repeat=n,
        status="OK",
        utc=start,
        end=now(),
        ethereum=b1,
        arbitrum=b2,
        eth_gasPrice=raw,
        price_wei=int(raw, 16),
        components=items,
    )


def run(dest, interval=60):
    payload = payloads()
    if (int(rpc(L1, "eth_chainId"), 16), int(rpc(L2, "eth_chainId"), 16)) != (1, 42161):
        raise ValueError("Chain ID")
    capture = {
        "networks": {"ethereum": L1, "arbitrum": L2},
        "nodeInterface": NODE,
        "samples": [],
        "errors": [],
    }
    dest.mkdir(exist_ok=False, parents=True)

    def save():
        (dest / "quotes.json").write_text(
            json.dumps(capture, indent=2), encoding="utf-8"
        )

    for n in range(1, 6):
        for attempt in range(4):
            try:
                rec = collect(n, payload)
                if capture["samples"] and any(
                    rec[k]["height"] <= capture["samples"][-1][k]["height"]
                    for k in ("ethereum", "arbitrum")
                ):
                    raise ValueError("Block not advanced")
                break
            except Exception as err:
                capture["errors"].append(
                    dict(
                        repeat=n,
                        utc=now(),
                        error=type(err).__name__,
                        message=str(err)[:175],
                    )
                )
                save()
                if attempt == 3:
                    raise
                time.sleep(15)
        capture["samples"].append(rec)
        save()
        print(
            n,
            rec["utc"],
            rec["price_wei"],
            rec["components"]["commitVote"]["base_wei"],
            flush=True,
        )
        if n != 5:
            time.sleep(interval)
