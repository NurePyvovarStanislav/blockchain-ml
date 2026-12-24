"""Read the mined proposal on one block. Retries never submit transactions."""

import time

from offchain.oracle import require
from step8 import network as net
from step8 import rpc, seed
from web3.exceptions import (
    BadFunctionCallOutput,
    BlockNotFound,
    TransactionNotFound,
    Web3RPCError,
)
from web3.logs import DISCARD

PHASES = (
    "Commit",
    "Reveal",
    "AwaitingAnalysis",
    "AwaitingFinalization",
    "Queued",
    "Rejected",
    "Executed",
    "Expired",
)


def snapshot(w, dao, roles, txs, pid):
    """Check the creation receipt, event and effective phase on a sufficiently new block."""
    key = f"p{pid}.propose"
    entry = txs[key]
    floor = max(t["block"] for t in txs.values() if t.get("block"))
    for delay in (0, 1, 2, 4, 6):
        if delay:
            print(f"SYNC p{pid} | RPC view not ready | retrying reads only in {delay}s", flush=True)
            time.sleep(delay)
        try:
            rpc.stage(w, f"p{pid}.creationReceipt")
            receipt = w.eth.get_transaction_receipt(entry["hash"])
            rpc.check_receipt(receipt, entry, roles["admin"], key)
            events = dao.events.ProposalCreated().process_receipt(receipt, errors=DISCARD)
            require(
                receipt["to"] == dao.address
                and len(events) == 1
                and events[0].address == dao.address
                and events[0].args.id == pid,
                f"Wrong ProposalCreated event for {key}. No replacement.",
            )
            head = w.eth.get_block("latest")
            height = head.number
            if height < floor:
                continue
            rpc.stage(w, f"p{pid}.proposalCount@{height}")
            fn = dao.functions
            if fn.proposalCount().call(block_identifier=height) < pid:
                continue
            rpc.stage(w, f"p{pid}.getProposal@{height}")
            p = fn.getProposal(pid).call(block_identifier=height)
            require(
                p.proposer == roles["admin"]
                and p.recipient == roles["alice"]
                and p.amount == net.PAYMENT
                and p.modelVersion == seed.VERSION
                and p.description == "LR4 compact demo2"
                and p.snapshotBlock + 1 == receipt.blockNumber
                and p.commitEnd == events[0].args.commitEnd,
                f"Unexpected proposal {pid}. No replacement.",
            )
            rpc.stage(w, f"p{pid}.state@{height}")
            phase = fn.state(pid).call(block_identifier=height)
            reason = ""
            if phase == 7:
                reason = "expired"
            elif phase in (1, 2):
                rpc.stage(w, f"p{pid}.getBallot@{height}")
                votes = [fn.getBallot(pid, roles[r]).call(block_identifier=height) for r in seed.WEIGHTS]
                if any(b.commitment == bytes(32) for b in votes):
                    reason = "missed_commit"
                elif phase == 2 and any(not b.revealed for b in votes):
                    reason = "missed_reveal"
            # A completed, queued or executed result is never discarded.
            if reason:
                require(
                    not any(k.startswith(f"p{pid}.") and not t.get("block") for k, t in txs.items()),
                    "Unresolved transaction in this round. Check its receipt before replacing.",
                )
            deadline = {0: p.commitEnd, 1: p.revealEnd, 2: p.analysisEnd}.get(phase)
            remaining = f" | {max(0, deadline - head.timestamp)}s remaining" if deadline else ""
            action = f"REPLACE | {reason}" if reason else "RESUME"
            print(f"CONFIRMED p{pid}.propose | block {receipt.blockNumber} | {entry['hash']}", flush=True)
            print(f"{action} | p{pid} {PHASES[phase]} | read block {height}{remaining}", flush=True)
            return height, reason
        except (Web3RPCError, TransactionNotFound, BlockNotFound, BadFunctionCallOutput) as exc:
            if delay == 6:
                raise ValueError(
                    f"Cannot read p{pid} consistently. Keep progress and retry check. {rpc.details(exc)}"
                ) from None
    raise ValueError(f"RPC is behind confirmed block {floor}. Keep progress and retry check.")
