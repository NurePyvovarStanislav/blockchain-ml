"""Reuse the four LR2 contracts. No deployment or wallet creation here."""

import getpass
import json
import os
from hashlib import sha256
from pathlib import Path

from offchain.oracle import require
from offchain.storage import open_store, put
from step8 import network as net
from step8 import seed
from web3 import Web3

from . import LR2, PUBLIC, REPS, RUNTIME
from .common import environment
from .latency import BUDGET, CAP, Benchmark
from .visibility import snapshot

MANIFEST = "13ac1336407c8e30bd4f103df8e1155e22d846e849f053edbe661888735cea17"
WORK = RUNTIME / "sepolia"


def manifest():
    raw = (LR2 / "deployments" / "11155111.json").read_bytes().replace(b"\r\n", b"\n")
    require(
        sha256(raw).hexdigest() == MANIFEST, "LR2 public manifest changed. Check addresses before signing."
    )
    return json.loads(raw)


def attach(w, builds, data):
    contracts = {}
    roles = data["roles"]
    for name in net.NAMES:
        record = data["contracts"][name]
        address = record["address"]
        require(
            Web3.to_hex(Web3.keccak(w.eth.get_code(address))) == record["runtimeHash"],
            f"Sepolia code mismatch for {name}",
        )
        contracts[name] = w.eth.contract(address=address, abi=builds[name]["abi"], decode_tuples=True)
    token, treasury, reg, dao = [contracts[k].functions for k in net.NAMES]
    address = contracts["DAOGovernance"].address
    require(
        treasury.governance().call() == reg.governance().call() == address
        and dao.currentOracle().call() == roles["oracle"]
        and dao.hasRole(dao.PROPOSER_ROLE().call(), roles["admin"]).call()
        and not dao.paused().call()
        and not treasury.paused().call(),
        "Invalid DAO wiring, roles or pause",
    )
    for role, amount in seed.WEIGHTS.items():
        require(token.balanceOf(roles[role]).call() == amount * net.DGT, f"Wrong DGT balance for {role}")
    model = net.json_bytes(
        dict(
            version="stub-compact-v1",
            group="demo2",
            members=sorted(roles[r].lower() for r in ("bob", "carol")),
        )
    )
    require(
        reg.activeModelVersion().call() == seed.VERSION
        and seed.hex32(reg.modelHash(seed.VERSION).call()) == net.sha256(model) == data["hashes"]["model"],
        "Expected the LR2 compact model",
    )
    return contracts, model


def run(builds, broadcast=False, replace=False):
    data = manifest()
    roles = data["roles"]
    url = os.environ.get("SEPOLIA_RPC_URL", "https://ethereum-sepolia-rpc.publicnode.com")
    w = net.connection(url, net.SEPOLIA)
    contracts, model = attach(w, builds, data)
    treasury = contracts["Treasury"].functions
    progress = WORK / "progress.json"
    state = json.loads(progress.read_bytes()) if progress.exists() else {}
    rounds = state.get("rounds", [])
    done = sum(r["status"] == "done" for r in rounds)
    completed = sum(r["status"] in ("done", "incomplete") for r in rounds)
    print(f"Sepolia {net.SEPOLIA} | DAO {contracts['DAOGovernance'].address} | {done}/{REPS} complete")
    if not state and (PUBLIC / "E01_Sepolia_confirmation.csv").exists():
        raise ValueError("Existing Sepolia results without local progress. Restore your original journal.")
    vault = Path.home() / ".lr2-demo" / str(net.SEPOLIA) / roles["admin"]
    files = {"admin": net.admin_file(), **{r: vault / f"{r}.json" for r in net.FUNDS}}
    require(
        not vault.resolve().is_relative_to(LR2.parent.resolve()), "Use the original external wallet folder"
    )
    base = w.eth.get_block("latest").baseFeePerGas
    due = max(0, (REPS - completed) * net.PAYMENT - w.eth.get_balance(contracts["Treasury"].address))
    print(
        f"Base {Web3.from_wei(base, 'gwei')} gwei | cap 0.25 gwei | budget {Web3.from_wei(BUDGET, 'ether')} test ETH"
    )
    print(f"Treasury | initial shortfall for remaining payouts {Web3.from_wei(due, 'ether')} test ETH")
    for r, addr in roles.items():
        balance = w.eth.get_balance(addr)
        print(f"{r} | {addr} | {Web3.from_wei(balance, 'ether')} test ETH")
        require(files[r].is_file(), f"Missing original encrypted {r} file. Restore the LR2 wallets.")
        if done < REPS:
            require(balance > (due if r == "admin" else 0), f"No funds for {r}")
    if done < REPS:
        require(base < CAP, "Base fee above cap. Try again later.")
    if not rounds:
        require(treasury.totalClaimable().call() == 0, "Outstanding treasury reservation")
    if rounds and rounds[-1]["status"] == "running":
        pid = rounds[-1]["id"]
        entry = state["tx"].get(f"p{pid}.propose")
        if entry and entry.get("block"):
            _, reason = snapshot(w, contracts["DAOGovernance"], roles, state["tx"], pid)
            if reason:
                print("NEXT | python -m step2 sepolia --broadcast --replace", flush=True)
                require(not broadcast or replace, f"p{pid} {reason}. Add --replace to continue.")
            elif not broadcast:
                print("NEXT | python -m step2 sepolia --broadcast", flush=True)
        else:
            print(f"p{pid} | initial receipt not saved yet. Resume with the same journal.")
    if not broadcast:
        print("CHECK OK | no passwords requested, no transactions sent")
        return
    if done >= REPS:
        print("Sepolia already complete. No transactions sent.")
        return
    backup = WORK / "progress.before-read-fix.json"
    if progress.exists() and not backup.exists():
        net.write_file(backup, progress.read_bytes())
    keys = {"admin": net.unlocked(files["admin"], getpass.getpass("Foundry keystore password: "))}
    pwd = getpass.getpass("Demo wallets password: ")
    keys.update({r: net.unlocked(files[r], pwd) for r in net.FUNDS})
    del pwd
    require({r: k.address for r, k in keys.items()} == roles, "Wallet addresses differ from LR2")
    with open_store(WORK / "objects.db") as db:
        put(db, model)
    net.write_file(WORK / "model.json", model)
    c = Benchmark(w, builds, WORK, roles, keys, vault / "lr4", CAP)
    c.contracts = contracts
    c.token, c.treasury, c.registry, c.dao = [contracts[n] for n in net.NAMES]
    c.run(environment("Sepolia", builds), replace)
