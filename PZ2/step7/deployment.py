"""Read confirmed Forge deployment receipts; optionally verify existing Sepolia contracts.

Run immediately after deployment, with ETH_RPC_URL in the environment.
The JSON output contains public data only. This script never signs or sends a transaction.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
CONSTRUCTORS = {
    "GovernanceToken": "constructor(address,uint256)",
    "Treasury": "constructor(address,address)",
    "DAOGovernance": "constructor(address,address,address,address,address,uint256,uint256,uint256)",
}


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def rpc(method, *params):
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
    request = Request(os.environ["ETH_RPC_URL"], data=body, headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=40) as resp:
            data = json.load(resp)
    except Exception as exc:
        raise SystemExit(f"RPC request {method} failed ({type(exc).__name__}). Check ETH_RPC_URL.") from None
    require("error" not in data, f"RPC rejected {method}. Check endpoint and deployment.")
    return data["result"]


def cast(*args):
    return subprocess.check_output(["cast", *args], cwd=ROOT, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chain", type=int, choices=(31337, 11155111))
    parser.add_argument("--verify", action="store_true", help="verify existing contracts; never redeploy")
    args = parser.parse_args()
    require(not args.verify or args.chain == 11155111, "Verification is for Sepolia only.")
    require(os.environ.get("ETH_RPC_URL"), "Set ETH_RPC_URL in this terminal.")
    require(int(rpc("eth_chainId"), 16) == args.chain, "RPC chain ID does not match requested chain.")

    path = ROOT / "broadcast" / "Deploy.s.sol" / str(args.chain) / "run-latest.json"
    require(path.is_file(), f"Missing confirmed deployment artifact: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    require(int(data["chain"]) == args.chain and not data.get("pending"), "Incomplete or wrong-chain broadcast.")
    txs = data["transactions"]
    require(len(txs) == 6, "Expected three deployments and three initialization transactions.")
    creates = {t["contractName"]: t for t in txs if t["transactionType"] == "CREATE"}
    require(set(creates) == set(CONSTRUCTORS), "Unexpected deployed contracts.")
    calls = {t["function"]: t for t in txs if t["transactionType"] == "CALL"}
    require(set(calls) == {"bindGovernance(address)", "transfer(address,uint256)", "deposit()"},
            "Unexpected initialization transactions.")
    addresses = {name: t["contractAddress"].lower() for name, t in creates.items()}
    receipts = []
    for t in txs:
        require(t.get("hash"), "Missing transaction hash.")
        r = rpc("eth_getTransactionReceipt", t["hash"])
        require(r and int(r["status"], 16) == 1, f"Missing or failed receipt: {t['hash']}")
        if t["transactionType"] == "CREATE":
            require(r["contractAddress"].lower() == addresses[t["contractName"]], "Receipt address mismatch.")
        receipts.append({
            "operation": t["function"] or t["contractName"],
            "hash": t["hash"], "block": int(r["blockNumber"], 16),
            "gasUsed": int(r["gasUsed"], 16),
            "gasPriceWei": str(int(r["effectiveGasPrice"], 16)),
        })
    block = hex(max(r["block"] for r in receipts))
    token, treasury, dao = (addresses[name] for name in CONSTRUCTORS)
    for name, address in addresses.items():
        require(rpc("eth_getCode", address, block) != "0x", f"No deployed code: {name}")

    def read(address, signature, *values):
        calldata = cast("calldata", signature, *values)
        result = rpc("eth_call", {"to": address, "data": calldata}, block)
        require(isinstance(result, str) and len(result) == 66, f"Unexpected result: {signature}")
        return result.lower()

    def num(address, signature, *values):
        return int(read(address, signature, *values), 16)

    def addr(address, signature):
        return "0x" + read(address, signature)[-40:]

    deployer, supply = creates["GovernanceToken"]["arguments"]
    voter, voter_tokens = calls["transfer(address,uint256)"]["arguments"]
    supply, voter_tokens = int(supply), int(voter_tokens)
    funding = int(calls["deposit()"]["transaction"]["value"], 16)
    durations = list(map(int, creates["DAOGovernance"]["arguments"][-3:]))
    require(addr(treasury, "governance()") == dao, "Treasury binding mismatch.")
    require(addr(dao, "token()") == token and addr(dao, "treasury()") == treasury, "DAO references mismatch.")
    require(num(token, "totalSupply()") == supply, "Token supply mismatch.")
    require(num(token, "balanceOf(address)", deployer) == supply - voter_tokens, "Deployer balance mismatch.")
    require(num(token, "balanceOf(address)", voter) == voter_tokens, "Voter balance mismatch.")
    require(int(rpc("eth_getBalance", treasury, block), 16) == funding, "Treasury balance mismatch.")
    require(num(treasury, "availableBalance()") == funding and num(treasury, "totalClaimable()") == 0,
            "Treasury accounting mismatch.")
    require([num(dao, s) for s in ("commitDuration()", "revealDuration()", "timelock()")] == durations,
            "Phase duration mismatch.")
    for contract, roles in ((dao, ("DEFAULT_ADMIN_ROLE()", "PROPOSER_ROLE()", "PAUSER_ROLE()")),
                            (treasury, ("DEFAULT_ADMIN_ROLE()", "PAUSER_ROLE()"))):
        for role in roles:
            require(num(contract, "hasRole(bytes32,address)", read(contract, role), deployer) == 1,
                    f"Deployer role missing: {role}")

    manifest = {
        "chainId": args.chain, "deploymentBlock": int(block, 16), "contracts": addresses,
        "deployer": deployer, "secondVoter": voter, "supply": str(supply),
        "deployerTokens": str(supply - voter_tokens), "voterTokens": str(voter_tokens),
        "treasuryWei": str(funding), "commitSeconds": durations[0], "revealSeconds": durations[1],
        "timelockSeconds": durations[2], "transactions": receipts,
        "totalGasUsed": sum(r["gasUsed"] for r in receipts),
        "transactionFeesWei": str(sum(r["gasUsed"] * int(r["gasPriceWei"]) for r in receipts)),
    }
    if args.chain == 11155111:
        manifest["explorer"] = {
            name: f"https://sepolia.etherscan.io/address/{address}#code"
            for name, address in addresses.items()
        }
    out = ROOT / "deployments" / f"{args.chain}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2), flush=True)
    print(f"All six receipts and initialization checks passed. Saved {out.relative_to(ROOT)}.", flush=True)

    if args.verify:
        require(os.environ.get("ETHERSCAN_API_KEY"), "Set ETHERSCAN_API_KEY in this terminal.")
        failed = []
        for name, signature in CONSTRUCTORS.items():
            encoded = cast("abi-encode", signature, *creates[name]["arguments"])
            print(f"Verifying {name}: {addresses[name]}", flush=True)
            result = subprocess.run([
                "forge", "verify-contract", addresses[name], f"src/{name}.sol:{name}",
                "--chain", "11155111", "--constructor-args", encoded, "--watch"
            ], cwd=ROOT)
            if result.returncode:
                failed.append(name)
        require(not failed, "Verification not confirmed for: " + ", ".join(failed)
                + ". Retry --verify; do not deploy again.")
        print("All three verifier commands succeeded. Check the Code tabs in the explorer.", flush=True)


if __name__ == "__main__":
    main()
