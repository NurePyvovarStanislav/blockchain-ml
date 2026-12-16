"""Network policy, keystores and resumable transaction receipts for the LR2 demo."""

import getpass
import json
import os
import subprocess
import time
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from eth_account import Account
from web3 import Web3
from web3.exceptions import Web3RPCError
from web3.middleware import ExtraDataToPOAMiddleware

from offchain.chain import ROOT
from offchain.oracle import require
from offchain.step3 import CHAIN, DGT, json_bytes
from offchain.storage import sha256
from . import rpc

SEPOLIA = 11155111
NAMES = ("GovernanceToken", "Treasury", "SybilRegistry", "DAOGovernance")
ROLES = ("admin", "oracle", "alice", "bob", "carol")
VAULT_WEI, PAYMENT = 200_000_000_000_000, 100_000_000_000_000
FUNDS = {"oracle": 550_000, "alice": 360_000, "bob": 270_000, "carol": 270_000}
GAS_BUDGET = 9_000_000
WORK = ROOT / "runtime" / "step8"
EXPLORER = "https://sepolia.etherscan.io"


def write_file(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def write_json(path, data):
    write_file(path, (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode())


def artifacts():
    subprocess.run(["forge", "build", "--quiet"], cwd=ROOT, check=True, timeout=240)
    result = {}
    for name in NAMES:
        obj = json.loads((ROOT / "out" / (name + ".sol") / (name + ".json")).read_bytes())
        settings = obj["metadata"]["settings"]
        require(obj["metadata"]["compiler"]["version"].startswith("0.8.28+")
                and settings["evmVersion"] == "cancun" and settings["optimizer"]["enabled"]
                and settings["optimizer"]["runs"] == 200 and not settings.get("viaIR"),
                "Use the original LR2 Foundry profile")
        result[name] = obj
    return result


def connection(url, expected):
    parsed = urlsplit(url)
    if expected == SEPOLIA:
        require(parsed.scheme == "https" and parsed.hostname and not parsed.username, "Use an HTTPS Sepolia RPC")
    else:
        require(expected == CHAIN and parsed.scheme == "http" and parsed.hostname == "127.0.0.1",
                "Local runs require loopback Anvil")
    w = Web3(rpc.SepoliaProvider(url) if expected == SEPOLIA else Web3.HTTPProvider(url, request_kwargs={"timeout": 45}))
    if expected == SEPOLIA:
        w.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
    require(w.eth.chain_id == expected, f"Wrong RPC network. Expected chain {expected}.")
    if expected == CHAIN:
        require(w.client_version.lower().startswith("anvil"), "Expected Anvil")
    return w


def unlocked(file, password):
    try:
        return Account.from_key(Account.decrypt(json.loads(file.read_bytes()), password))
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("Cannot unlock the selected keystore. Check the local password.") from exc


def admin_file():
    path = Path(os.environ.get("LR2_KEYSTORE", "~/.foundry/keystores/pz2-sepolia")).expanduser()
    require(path.is_file(), "Missing keystore. Set LR2_KEYSTORE or use cast wallet import pz2-sepolia --interactive")
    return path


def fee_cap():
    n = Decimal(os.environ.get("LR2_MAX_GWEI", "2"))
    require(n.is_finite() and Decimal("0.01") <= n <= 10, "LR2_MAX_GWEI must be in 0.01..10")
    return int(n * 10**9)


def signing_cap(cap):
    # Keep the original aggregate ceiling (including any prior fees) and funding intents.
    # Reserve 8x as much gas per unit of budget for Sepolia after EIP-8037.
    return cap // 8


def admin_budget(cap):
    return GAS_BUDGET * cap + VAULT_WEI


def admin_spent(txs):
    return sum(t["feeWei"] + t["valueWei"] for t in txs.values()
               if t["role"] == "admin" and t.get("block"))


def gas_limit(w, params, label):
    estimate = w.eth.estimate_gas(params)
    # A transfer estimated at the previous block can overwrite a checkpoint there,
    # while mining it in the next block needs NEW storage slots. Empty accounts
    # also incur a state charge. These floors apply only to the known LR2 calls.
    floor = 0
    if label.startswith("transfer."):
        floor = 700_000
    elif label.startswith("fund."):
        floor = 300_000
    return max(floor, estimate * 5 // 4 + 5000)


def check_admin_cost(txs, cap, label, limit, value):
    spent = admin_spent(txs)
    remaining = admin_budget(cap) - spent
    cost = limit * signing_cap(cap) + value
    if label.startswith("deploy.") or cost > remaining:
        print(f"{label} | limit {limit:,} gas | max debit {Web3.from_wei(cost, 'ether')} ETH"
              f" | budget left {Web3.from_wei(remaining, 'ether')} ETH", flush=True)
    require(cost <= remaining, f"Admin budget exceeded before {label}. No new transaction signed")
    return cost


def visible_code(w, addr, name, block):
    # Public RPCs may serve receipts and 'latest' state from different replicas.
    # Read-only retries only. Never redeploy on an empty eth_getCode response.
    for delay in (0, 1, 2, 3, 5, 8, 12):
        if delay:
            print(f"Waiting for RPC code at {name}, block {block} or later", flush=True)
            time.sleep(delay)
        try:
            if w.eth.block_number >= block:
                code = w.eth.get_code(addr)
                if code:
                    return code
        except Web3RPCError:
            continue
    raise ValueError(f"RPC still has no code for {name} {addr} (block {block}). Retry with the same progress")


def validate_receipt(w, tx, sender, label):
    r = w.eth.get_transaction_receipt(tx["hash"])
    require(r.status == 1 and r["from"] == sender and Web3.to_hex(r.transactionHash) == tx["hash"]
            and r.blockNumber == tx["block"] and Web3.to_hex(r.blockHash) == tx["blockHash"]
            and r.contractAddress == tx["address"] and tx["valueWei"] == 0
            and r.gasUsed == tx["gasUsed"] and r.gasUsed * r.effectiveGasPrice == tx["feeWei"],
            f"Saved deployment receipt mismatch for {label}")


def check(w, admin, cap, fresh):
    base = w.eth.get_block("latest").baseFeePerGas
    amount = w.eth.get_balance(admin)
    budget = admin_budget(cap)
    print(f"Sepolia {SEPOLIA} | deployer {admin}")
    print(f"Balance {Web3.from_wei(amount, 'ether')} ETH | total admin budget {Web3.from_wei(budget, 'ether')} ETH")
    print(f"Base fee {Web3.from_wei(base, 'gwei')} gwei | new tx max fee {Web3.from_wei(signing_cap(cap), 'gwei')} gwei")
    require(base < signing_cap(cap), "Base fee too high for new transactions. Wait and retry.")
    if fresh:
        require(amount >= budget, "Insufficient test ETH for the total admin budget. See README.")


def accounts(w, state, cap):
    """Only the user unlocks the local Foundry file. Auxiliary wallets never enter the repository."""
    primary = unlocked(admin_file(), getpass.getpass("Foundry keystore password: "))
    check(w, primary.address, cap, not state.get("tx"))
    if state:
        require(primary.address == state["roles"]["admin"] and cap == state["capWei"],
                "Use the original deployer and fee cap to resume")
    vault = Path.home() / ".lr2-demo" / str(SEPOLIA) / primary.address
    vault.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(not vault.resolve().is_relative_to(ROOT.parent.resolve()), "Store keystores outside the project")
    new = not any((vault / (r + ".json")).exists() for r in FUNDS)
    password = getpass.getpass("New password for 4 demo wallets: " if new else "Demo wallets password: ")
    if new:
        require(len(password) >= 8 and getpass.getpass("Repeat demo password: ") == password,
                "Use matching demo passwords (8+ characters)")
    keys = {"admin": primary}
    for role in FUNDS:
        path = vault / (role + ".json")
        if not path.exists():
            require(not state, f"Restore the original encrypted {role} wallet before resuming")
            write_json(path, Account.encrypt(Account.create().key, password))
        keys[role] = unlocked(path, password)
    return keys, vault


class Chain:
    def __init__(self, web3, builds, work, roles, keys=None, vault=None, cap=0):
        self.w, self.builds, self.work, self.roles = web3, builds, work, roles
        self.chain = web3.eth.chain_id
        self.local = self.chain == CHAIN
        self.keys, self.vault, self.cap = keys, vault or work, cap
        require(len(set(roles.values())) == 5 and set(roles) == set(ROLES), "Expected five distinct roles")
        require(self.local or (self.chain == SEPOLIA and keys and cap), "Unsupported network or missing signers")
        self.path = work / "progress.json"
        config = dict(chainId=self.chain, roles=roles, capWei=cap,
                      build={n: sha256(bytes.fromhex(b["bytecode"]["object"].removeprefix("0x")))
                             for n, b in builds.items()})
        if self.path.exists():
            self.state = json.loads(self.path.read_bytes())
            require(all(self.state.get(k) == v for k, v in config.items()),
                    "Wallet, network, fee cap or bytecode differs from the saved deployment")
        else:
            self.state = dict(**config, tx={}, contracts={})
            self.save()
        self.tx = self.state["tx"]
        self.contracts = {}
        self.times = (60, 60, 120, 60) if self.local else (180, 180, 600, 60)

    def save(self):
        write_json(self.path, self.state)

    def wait(self, deadline, label):
        if self.local:
            now = self.w.eth.get_block("latest").timestamp
            if now < deadline:
                self.w.provider.make_request("evm_setNextBlockTimestamp", [deadline])
                self.w.provider.make_request("evm_mine", [])
                require(self.w.eth.get_block("latest").timestamp >= deadline, "Anvil clock did not advance")
            return
        stop = time.monotonic() + 1200
        while True:
            left = deadline - self.w.eth.get_block("latest").timestamp
            if left <= 0:
                return
            require(time.monotonic() < stop, "Block clock stalled. Resume with the same command.")
            print(f"Waiting for {label}, {left}s of chain time remaining", flush=True)
            time.sleep(min(20, max(4, left)))

    def send(self, label, role, fn=None, value=0, to=None):
        w = self.w
        rpc.stage(w, label)
        sender = self.roles[role]
        params = dict(value=value, **{"from": sender})
        if fn is None:
            require(to in self.roles.values() and role == "admin", "Unexpected transfer")
            params["to"] = to
        # Rebuild the intended payload without estimation, including on resume.
        if fn is not None:
            skeleton = fn.build_transaction({**params, "gas": 1, "gasPrice": 1, "chainId": self.chain})
            params["data"] = skeleton["data"]
            if skeleton.get("to"):
                params["to"] = skeleton["to"]
        intent = sha256(json_bytes(params))
        entry = self.tx.get(label)
        fresh = entry is None
        if entry:
            require(entry["intent"] == intent and entry["role"] == role, f"Saved calldata does not match {label}")
            if entry.get("block"):
                if not self.local and label.startswith("deploy."):
                    validate_receipt(w, entry, sender, label)
                    print(f"REUSE {label} | block {entry['block']} | {entry['address']}", flush=True)
                return entry
        if not entry:
            require(w.eth.chain_id == self.chain, "Network changed")
            limit = (int(w.eth.estimate_gas(params) * 1.25) + 5000 if self.local
                     else gas_limit(w, params, label))
            if self.local:
                txid = Web3.to_hex(w.eth.send_transaction({**params, "gas": limit}))
                entry = dict(hash=txid, intent=intent, role=role)
            else:
                base = w.eth.get_block("latest").baseFeePerGas
                rate = signing_cap(self.cap)
                require(base < rate, "Base fee above cap. Resume later.")
                tip = min(rate - base, rate // 5)
                # Ensure even a lagging RPC cannot make us use an older sender nonce.
                floor = max((t["nonce"] + 1 for t in self.tx.values()
                             if t["role"] == role and t.get("block")), default=0)
                nonce = rpc.next_nonce(w, sender, floor, role)
                cost = limit * rate + value
                if role == "admin":
                    check_admin_cost(self.tx, self.cap, label, limit, value)
                require(w.eth.get_balance(sender) >= cost, f"Insufficient Sepolia ETH for {role} ({sender})")
                tx = {**params, "gas": limit, "chainId": self.chain, "nonce": nonce,
                      "maxFeePerGas": rate, "maxPriorityFeePerGas": tip, "type": 2}
                signed = self.keys[role].sign_transaction(tx)
                txid = Web3.to_hex(signed.hash)
                # Save only the public hash and gas/nonce before the network call.
                entry = dict(hash=txid, intent=intent, role=role, nonce=nonce, limit=limit, tip=tip, maxFeeWei=rate)
            self.tx[label] = entry
            self.save()
        txid = entry["hash"]
        receipt = None
        if self.local:
            print(f"{label:29} {txid}", flush=True)
        else:
            status = "NEW"
            if not fresh:
                status, receipt = rpc.probe(w, entry, sender, label)
                print(f"RECOVER {label} | {status} | {txid}", flush=True)
            if status in ("NEW", "UNSEEN"):
                if not fresh:
                    # Never change fee fields, nonce or calldata of a saved transaction.
                    rate = entry.get("maxFeeWei", self.cap)
                    cost = entry["limit"] * rate + value
                    require(0 < rate <= self.cap and w.eth.get_balance(sender) >= cost,
                            f"Saved cost above cap or balance for {label}")
                    if role == "admin":
                        require(admin_spent(self.tx) + cost <= admin_budget(self.cap),
                                f"Saved cost above remaining budget for {label}")
                    tx = {**params, "gas": entry["limit"], "chainId": self.chain, "nonce": entry["nonce"],
                          "maxFeePerGas": rate, "maxPriorityFeePerGas": entry["tip"], "type": 2}
                    signed = self.keys[role].sign_transaction(tx)
                require(Web3.to_hex(signed.hash) == txid and w.eth.chain_id == SEPOLIA,
                        "Unexpected transaction hash or chain")
                receipt = rpc.submit_once(w, signed, label)
        if receipt is None:
            receipt = rpc.wait_receipt(w, txid, label, self.local)
        rpc.check_receipt(receipt, entry, sender, label)
        require(receipt["to"] == params.get("to"), f"Wrong transaction target for {label}")
        entry.update(block=receipt.blockNumber, blockHash=Web3.to_hex(receipt.blockHash),
                     gasUsed=receipt.gasUsed, feeWei=receipt.gasUsed * receipt.effectiveGasPrice,
                     valueWei=value)
        if receipt.contractAddress:
            entry["address"] = receipt.contractAddress
        self.save()
        if not self.local:
            print(f"MINED {label} | block {receipt.blockNumber} | gas {receipt.gasUsed:,}", flush=True)
            # A receipt may be visible before its state changes are available.
            for delay in (1, 2, 3, 5, 8):
                time.sleep(delay)
                if w.eth.get_transaction_count(sender, "latest") > entry["nonce"]:
                    break
            else:
                raise ValueError(f"RPC state is behind the saved receipt for {label}. Resume in a moment")
        return entry
