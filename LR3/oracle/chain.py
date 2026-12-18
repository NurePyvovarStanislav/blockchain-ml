"""RPC failures retry the whole state check. Never allocate a fresh nonce on timeout."""
import time

from requests.exceptions import ConnectionError, HTTPError, Timeout
from web3 import Web3
from web3.exceptions import (BlockNotFound, ProviderConnectionError, TimeExhausted,
                             TransactionNotFound, Web3RPCError)

from .decision import LR2, Refused, require, version
from .store import log


def contract(w, name, address=None):
    obj = version.read(LR2 / "out" / (name + ".sol") / (name + ".json"))
    return w.eth.contract(address=address, abi=obj["abi"], bytecode=obj["bytecode"]["object"],
                          decode_tuples=True)


def retry(operation, notify, sleep=time.sleep):
    for attempt in range(4):
        try:
            return operation()
        except HTTPError as e:
            if e.response is None or e.response.status_code not in (408, 429, 500, 502, 503, 504):
                raise Refused("RPC HTTP request rejected") from None
        except (Timeout, ConnectionError, TimeExhausted, ProviderConnectionError, BlockNotFound):
            pass
        except Web3RPCError as e:
            msg = str(e).lower()
            if not any(x in msg for x in ("timeout", "temporar", "rate limit", "too many requests",
                                          "already known", "nonce too low", "header not found",
                                          "unavailable", "internal error", "-32005", "-32603")):
                raise Refused("RPC rejected operation") from None
        if attempt == 3:
            raise Refused("RPC retries exhausted. Restart to resume")
        wait = 2 ** attempt
        notify(f"RPC RETRY | {attempt+1}/3 | {wait}s")
        sleep(wait)


def logs(event, start, end, pid=None):
    filters = {} if pid is None else {"id": pid}
    for first in range(start, end + 1, 1000):
        yield from event.get_logs(from_block=first, to_block=min(first + 999, end),
                                  argument_filters=filters)


def find(getter, tx_hash):
    try:
        return getter(tx_hash)
    except TransactionNotFound:
        return None


def mined(db, job, op, receipt):
    require(receipt.status == 1, "Oracle transaction reverted")
    with db:
        db.execute("UPDATE txs SET mined_block=? WHERE job=? AND op=?",
                   (receipt.blockNumber, job, op))
    log(db, job, f"CONFIRMED | {op} | {Web3.to_hex(receipt.transactionHash)}")


def reconcile(w, db, job):
    for row in db.execute("SELECT op,tx_hash FROM txs WHERE job=? AND mined_block IS NULL",
                          (job,)).fetchall():
        receipt = find(w.eth.get_transaction_receipt, row["tx_hash"])
        if receipt is not None:
            mined(db, job, row["op"], receipt)


def transmit(w, db, job, op, fn, signer, chain):
    row = db.execute("SELECT * FROM txs WHERE job=? AND op=?", (job, op)).fetchone()
    if row:
        if row["mined_block"] is not None:
            raise TimeExhausted("Waiting for consistent chain state")
        nonce, gas, price = row["nonce"], row["gas"], row["price"]
    else:
        nonce = w.eth.get_transaction_count(signer.address, "pending")
        price = w.eth.gas_price
        gas = fn.estimate_gas({"from": signer.address}) * 13 // 10 + 20000
    require(gas <= 5_000_000 and (chain == 31337 or price <= 2_000_000_000),
            "Gas limit or Sepolia gas price above demo cap")
    tx = fn.build_transaction({"chainId": chain, "gas": gas, "gasPrice": price, "nonce": nonce,
                               "value": 0, "from": signer.address})
    signed = signer.sign_transaction(tx)
    tx_hash = Web3.to_hex(signed.hash)
    if row:
        require(tx_hash == row["tx_hash"], "Pending transaction no longer matches")
    else:
        # Durable intent BEFORE eth_sendRawTransaction. No keys or signed bytes on disk.
        with db:
            db.execute("INSERT INTO txs(job,op,tx_hash,nonce,gas,price) VALUES(?,?,?,?,?,?)",
                       (job, op, tx_hash, nonce, gas, price))
    if find(w.eth.get_transaction, tx_hash) is None:
        require(w.eth.get_transaction_count(signer.address) <= nonce, "Pending nonce already used")
        with db:
            db.execute("INSERT INTO journal(job,message) VALUES(?,?)",
                       (job, f"SEND | {op} | nonce={nonce} | {tx_hash}"))
        require(w.eth.send_raw_transaction(signed.raw_transaction) == signed.hash,
                "Unexpected transaction hash")
    receipt = w.eth.wait_for_transaction_receipt(tx_hash, timeout=60, poll_latency=0.5)
    mined(db, job, op, receipt)
