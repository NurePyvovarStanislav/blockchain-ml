"""Run the LR1 demo30 vote on a fresh local Anvil with the LR2 oracle stub."""

import argparse
import json
import secrets
import sqlite3
import subprocess
import sys
from decimal import Decimal

from .chain import call, proposal, rpc, run
from .oracle import GROUP, MODEL, NAME, VERSION, logs_for, members, require, submit
from .step3 import CHAIN, DGT, deploy, local_anvil, send
from .storage import sha256

ETH = 10**18
PAYMENT = ETH // 10


def prepare(url):
    admin, oracle, recipient, alice, bob = rpc(url, "eth_accounts")[:5]
    artifact = MODEL.read_bytes()
    group = sorted(members(artifact))
    require(not set(group).intersection([admin, oracle, recipient, alice, bob]), "Address collision")
    token = deploy(url, admin, "GovernanceToken", admin, 1000 * DGT)
    treasury = deploy(url, admin, "Treasury", admin, admin)
    registry = deploy(url, admin, "SybilRegistry", admin)
    dao = deploy(url, admin, "DAOGovernance", token, treasury, registry,
                 admin, admin, admin, oracle, 60, 60, 120, 60)
    for target in (treasury, registry):
        send(url, admin, target, "bindGovernance(address)", dao)
    send(url, admin, registry, "registerModel(bytes32,bytes32)", VERSION, sha256(artifact))
    send(url, admin, registry, "setActiveModelVersion(bytes32)", VERSION)
    receipt = json.loads(run("cast", "send", "--rpc-url", url, "--unlocked", "--from", admin,
                             "--value", ETH, "--json", treasury, "deposit()"))
    require(int(receipt["status"], 16) == 1, "Treasury deposit failed")
    voters = [(alice, 400, "true"), (bob, 120, "false")] + [(v, 16, "false") for v in group]
    for voter, amount, _ in voters:
        send(url, admin, token, "transfer(address,uint256)", voter, amount * DGT)
    send(url, admin, dao, "propose(address,uint256,string)", recipient, PAYMENT, "LR2 demo30")
    pid = int(call(url, dao, "proposalCount()(uint256)"))
    p = proposal(url, dao, pid)
    print(f"Anvil {CHAIN}  proposal {pid}  version {NAME}  group demo30")
    print(f"DAO    {dao}\nOracle {oracle}", flush=True)

    # These synthetic addresses exist only in the LR1 dataset. No keys are needed.
    salts = {}
    for voter in group:
        rpc(url, "anvil_setBalance", voter, hex(ETH))
        rpc(url, "anvil_impersonateAccount", voter)
    for voter, _, choice in voters:
        salt = salts[voter] = "0x" + secrets.token_hex(32)
        digest = call(url, dao, "commitmentHash(uint256,address,bool,bytes32)(bytes32)",
                      pid, voter, choice, salt)
        send(url, voter, dao, "commitVote(uint256,bytes32)", pid, digest)
    rpc(url, "evm_setNextBlockTimestamp", p["commitEnd"])
    for voter, _, choice in voters:
        send(url, voter, dao, "revealVote(uint256,bool,bytes32)", pid, choice, salts[voter])
    for voter in group:
        rpc(url, "anvil_stopImpersonatingAccount", voter)
    rpc(url, "evm_setNextBlockTimestamp", p["revealEnd"])
    rpc(url, "evm_mine")
    p = proposal(url, dao, pid)
    require(int(p["revealedCount"]) == 32 and int(p["quorum"]) == 200 * DGT, "Vote setup failed")
    require((int(p["rawFor"]), int(p["rawAgainst"])) == (400 * DGT, 600 * DGT), "Wrong raw tally")
    require(int(call(url, dao, "state(uint256)(uint8)", pid)) == 2, "Wrong analysis phase")
    print(f"Revealed: {p['revealedCount']}   Quorum: {int(p['quorum']) // DGT} DGT   "
          f"Raw FOR / AGAINST: {int(p['rawFor']) // DGT} / {int(p['rawAgainst']) // DGT} DGT")
    print("State: AwaitingAnalysis", flush=True)
    return dao, pid, oracle, admin, recipient, treasury, registry


def check_result(url, dao, pid, registry):
    p = proposal(url, dao, pid)
    require(p["analysis"]["completed"] and int(p["analysis"]["appliedCount"]) == 30,
            "Expected 30 confirmed marks")
    require((int(p["rawFor"]), int(p["rawAgainst"])) == (400 * DGT, 600 * DGT), "Raw votes changed")
    adjusted = (int(p["adjustedFor"]), int(p["adjustedAgainst"]))
    require(adjusted == (400 * DGT, 240 * DGT), "Wrong adjusted tally")
    first = int(p["snapshotBlock"]) + 1
    last = int(rpc(url, "eth_blockNumber"), 16)
    logs = logs_for(url, registry, "AddressFlagged(uint256,address,bytes32)", pid, first, last)
    recorded = [("0x" + log["topics"][2][-40:], log["topics"][3]) for log in logs]
    expected = [(v, GROUP) for v in sorted(members(MODEL.read_bytes()))]
    require(recorded == expected, "Wrong registry marks or order")
    require(int(call(url, dao, "state(uint256)(uint8)", pid)) == 3, "Expected AwaitingFinalization")
    print(f"Registry: {len(recorded)}/{len(expected)} demo30   "
          f"Adjusted FOR / AGAINST: {adjusted[0] // DGT} / {adjusted[1] // DGT} DGT")


def settle(url, dao, pid, executor, recipient, treasury):
    # The oracle never sends any of the following three transactions.
    send(url, executor, dao, "finalize(uint256)", pid)
    p = proposal(url, dao, pid)
    require(int(p["outcome"]) == 4, "Proposal was not queued")
    rpc(url, "evm_setNextBlockTimestamp", p["readyAt"])
    send(url, executor, dao, "execute(uint256)", pid)
    due = int(call(url, treasury, "claimable(address)(uint256)", recipient))
    require(due == PAYMENT, "Payment not reserved")
    before = int(rpc(url, "eth_getBalance", recipient, "latest"), 16)
    receipt = send(url, recipient, treasury, "claim()")
    after = int(rpc(url, "eth_getBalance", recipient, "latest"), 16)
    fee = int(receipt["gasUsed"], 16) * int(receipt["effectiveGasPrice"], 16)
    claimed = after - before + fee
    require(claimed == PAYMENT, "Wrong received amount")
    require(int(call(url, treasury, "totalClaimable()(uint256)")) == 0, "Pending reserve")
    balance = int(rpc(url, "eth_getBalance", treasury, "latest"), 16)
    require(balance == ETH - PAYMENT, "Wrong treasury balance")
    require(int(call(url, dao, "state(uint256)(uint8)", pid)) == 6, "Expected Executed")
    print("State: AwaitingFinalization -> Queued -> Executed")
    print(f"Claim: {Decimal(claimed) / ETH} ETH   Treasury: {Decimal(balance) / ETH} ETH (Anvil)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manual", action="store_true", help="Run the oracle in another terminal")
    parser.add_argument("--hold", action="store_true", help="Keep Anvil alive after the demo")
    parser.add_argument("--batch-size", type=int, default=30)
    args = parser.parse_args()
    require(1 <= args.batch_size <= 30, "Use a batch size between 1 and 30")
    print("LR2 step 4 | Deploying contracts and preparing the vote...", flush=True)
    run("forge", "build", "--quiet")
    with local_anvil() as url:
        dao, pid, oracle, admin, recipient, treasury, registry = prepare(url)
        if args.manual:
            print("Run this command from LR2 in a second terminal:")
            print(f"python -m offchain.oracle --rpc-url {url} --dao {dao} --proposal {pid} "
                  f"--oracle {oracle} --batch-size {args.batch_size}")
            input("Press Enter after the oracle has completed the analysis. ")
        else:
            submit(url, dao, pid, oracle, args.batch_size)
        check_result(url, dao, pid, registry)
        settle(url, dao, pid, admin, recipient, treasury)
        print("PASS: demo30 verified, analysis completed, payment claimed.")
        if args.hold:
            print(f"python -m offchain.verify --rpc-url {url} --chain-id {CHAIN} --dao {dao} "
                  f"--proposal {pid} report runtime/step4/report.json")
            input("Press Enter to stop Anvil. ")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error, subprocess.TimeoutExpired) as exc:
        sys.exit(f"Step 4 error: {exc}")
