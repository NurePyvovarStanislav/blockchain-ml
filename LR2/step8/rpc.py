"""Bounded Sepolia reads and recovery of a single, already journalled transaction."""

import time

from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import TimeExhausted, TransactionNotFound, Web3RPCError
from web3.logs import DISCARD

from offchain.oracle import require
from offchain.step3 import json_bytes
from offchain.storage import sha256

ZERO = "0x" + "0" * 40
READS = {"eth_call", "eth_chainId", "eth_blockNumber", "eth_getBalance", "eth_getCode",
         "eth_estimateGas", "eth_getTransactionByHash", "eth_getTransactionReceipt",
         "eth_getTransactionCount", "eth_getBlockByNumber", "eth_getBlockByHash"}


def reason(error):
    """Only expose categories and numeric codes. A provider may echo the payload or API key."""
    msg = str(error.get("message", "")).lower()
    for words, name in (
        (("revert",), "contract reverted"),
        (("insufficient funds",), "insufficient funds"),
        (("already known", "already imported", "known transaction:"), "already known"),
        (("nonce too low", "nonce has already"), "nonce consumed"),
        (("underpriced", "fee cap", "base fee"), "fee rejected"),
        (("exceeds block", "gas limit", "out of gas"), "gas limit"),
        (("too many", "rate limit", "quota", "capacity"), "rate limit"),
        (("timeout", "timed out", "unavailable", "indexing", "not synced",
          "header not found", "busy", "upstream", "try again"), "provider unavailable"),
    ):
        if any(word in msg for word in words):
            return name
    return "provider error"


class ProviderError(Web3RPCError):
    """Sanitized by SepoliaProvider before it reaches the CLI."""


def details(exc):
    if type(exc) is ProviderError:
        return str(exc)
    response = getattr(exc, "rpc_response", None)
    error = response.get("error") if isinstance(response, dict) else None
    if not isinstance(error, dict):
        return type(exc).__name__
    code = error.get("code")
    return f"RPC {code if isinstance(code, int) else '?'} ({reason(error)})"


class SepoliaProvider(Web3.HTTPProvider):
    """No automatic retries for writes. Only retry transient, read-only operations."""
    def __init__(self, url):
        super().__init__(url, request_kwargs={"timeout": (6, 15)}, exception_retry_configuration=None)
        self.stage = "connect"

    def make_request(self, method, params):
        for delay in (0, 1, 2, 4, 8):
            if delay:
                time.sleep(delay)
            try:
                reply = super().make_request(method, params)
            except (RequestException, OSError, ValueError) as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                why = f"HTTP {status}" if isinstance(status, int) else "transport or invalid response"
                temporary = status in (None, 408, 425, 429, 500, 502, 503, 504)
            else:
                if isinstance(reply, dict) and not reply.get("error"):
                    return reply
                err = reply.get("error") if isinstance(reply, dict) else None
                err = err if isinstance(err, dict) else {}
                code = err.get("code")
                category = reason(err)
                why = f"RPC {code if isinstance(code, int) else '?'} ({category})"
                temporary = category in ("rate limit", "provider unavailable") or (
                    category == "provider error" and code in (None, -32603, -32000, -32002, -32005, 429, 503))
                # Some backends signal an absent hash with an error instead of a null result.
                if (method in ("eth_getTransactionByHash", "eth_getTransactionReceipt")
                        and code == -32000 and str(err.get("message", "")).strip().lower()
                        in ("transaction not found", "transaction receipt not found")):
                    return {"id": reply.get("id"), "jsonrpc": "2.0", "result": None}
            retry = method in READS and temporary and delay < 8
            info = f"{self.stage} | {method} | {why}"
            if not retry:
                raise ProviderError(info) from None
            print(f"RPC | {info} | retrying read", flush=True)


def stage(w, name):
    if isinstance(w.provider, SepoliaProvider):
        w.provider.stage = name


def receipt_or_none(w, txid):
    try:
        return w.eth.get_transaction_receipt(txid)
    except TransactionNotFound:
        return None


def check_receipt(r, entry, sender, label):
    require(Web3.to_hex(r.transactionHash) == entry["hash"] and r["from"] == sender,
            f"Wrong receipt hash or sender for {label}")
    require(r.status == 1, f"{label} reverted. Check {entry['hash']}")
    if entry.get("block"):
        require(r.blockNumber == entry["block"] and Web3.to_hex(r.blockHash) == entry["blockHash"]
                and r.gasUsed == entry["gasUsed"] and r.gasUsed * r.effectiveGasPrice == entry["feeWei"],
                f"Saved receipt mismatch for {label}")


def probe(w, entry, sender, label):
    """Read only. Only an absent hash with a free, matching nonce permits exact replay."""
    txid = entry["hash"]
    for delay in (0, 1, 2, 4):
        if delay:
            time.sleep(delay)
        r = receipt_or_none(w, txid)
        if r is not None:
            check_receipt(r, entry, sender, label)
            return "MINED", r
        if entry.get("block"):
            continue
        try:
            tx = w.eth.get_transaction(txid)
        except TransactionNotFound:
            tx = None
        if tx is not None:
            require(Web3.to_hex(tx["hash"]) == txid and tx["from"] == sender
                    and tx["nonce"] == entry["nonce"], f"Unexpected transaction for {label}")
            return "WAIT", None
        nonce = entry["nonce"]
        if (w.eth.get_transaction_count(sender, "latest") == nonce
                and w.eth.get_transaction_count(sender, "pending") == nonce):
            return "UNSEEN", None
    raise ValueError(f"{label}: saved receipt unavailable or nonce in use. No replacement. "
                     f"Check {txid} and retry check --resume with a synced Sepolia RPC")


def next_nonce(w, sender, floor, role):
    for delay in (0, 1, 2, 4, 8):
        if delay:
            time.sleep(delay)
        nonce = w.eth.get_transaction_count(sender, "pending")
        if nonce >= floor and nonce == w.eth.get_transaction_count(sender, "latest"):
            return nonce
    raise ValueError(f"Wait for a consistent latest and pending nonce for {role} before resuming")


def submit_once(w, signed, label):
    """An ambiguous send is reconciled by hash. Never resubmit inside a transport retry."""
    txid = Web3.to_hex(signed.hash)
    print(f"SEND {label:25} {txid}", flush=True)
    try:
        result = w.eth.send_raw_transaction(signed.raw_transaction)
    except (Web3RPCError, RequestException, OSError) as exc:
        print(f"CHECK HASH | {label} | {details(exc)} | no automatic resend", flush=True)
        for delay in (0, 1, 2, 4, 8):
            if delay:
                time.sleep(delay)
            r = receipt_or_none(w, txid)
            if r is not None:
                return r
            try:
                tx = w.eth.get_transaction(txid)
            except TransactionNotFound:
                continue
            if tx is not None and Web3.to_hex(tx["hash"]) == txid:
                return None
        raise ValueError(f"Unconfirmed send for {label}. Check {txid} with python -m step8 check --resume") from None
    require(result == signed.hash, "RPC hash mismatch")
    return None


def wait_receipt(w, txid, label, local):
    try:
        return w.eth.wait_for_transaction_receipt(txid, timeout=300, poll_latency=0.1 if local else 4)
    except TimeExhausted:
        raise ValueError(f"{label} still pending. Check {txid}, then resume the same run") from None


def binding(w, contract, target, admin, label, entry):
    """Confirm the saved bind by calldata, receipt, event and the current governance address."""
    stage(w, "check " + label)
    status, receipt = "NEW", None
    if entry:
        tx = contract.functions.bindGovernance(target).build_transaction(
            {"from": admin, "value": 0, "gas": 1, "gasPrice": 1, "chainId": 11155111})
        intent = {"from": admin, "to": contract.address, "value": 0, "data": tx["data"]}
        require(entry["role"] == "admin" and entry["intent"] == sha256(json_bytes(intent)),
                f"Unexpected saved intent for {label}")
        status, receipt = probe(w, entry, admin, label)
    if receipt is not None:
        logs = contract.events.GovernanceBound().process_receipt(receipt, errors=DISCARD)
        require(receipt["to"] == contract.address and len(logs) == 1 and logs[0].address == contract.address
                and logs[0].args.governance == target, f"Wrong GovernanceBound event for {label}")
    for delay in (0, 1, 2, 4, 8):
        if delay:
            time.sleep(delay)
        actual = contract.functions.governance().call()
        require(actual in (ZERO, target), f"{label} is bound to another DAO. Stopping")
        if receipt is None:
            require(actual == ZERO or status == "WAIT",
                    f"{label}: DAO already bound but matching receipt unavailable. No replacement")
            break
        if actual == target:
            break
    else:
        raise ValueError(f"{label}: receipt found but governance() not synced. Retry check --resume")
    if status == "MINED":
        action = "reuse" if entry.get("block") else "recover receipt without sending"
        note = f"block {receipt.blockNumber} | {action}"
    else:
        note = {"WAIT": "wait for receipt", "NEW": "not yet prepared",
                "UNSEEN": "nonce free, only identical signed transaction allowed"}[status]
    print(f"BIND {label[5:]} | {status} | {note} | governance {actual}", flush=True)
    return status
