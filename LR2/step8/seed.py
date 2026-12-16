"""Bind DAO, register the compact demo fixture and distribute test funds."""

from offchain.oracle import require
from . import rpc
from offchain.storage import open_store, put
from .network import DGT, FUNDS, VAULT_WEI, json_bytes, write_file

VERSION = b"stub-compact-v1".ljust(32, b"\0")
GROUP = b"demo2".ljust(32, b"\0")
WEIGHTS = {"alice": 400, "bob": 300, "carol": 300}


def seed(c):
    for name in ("Treasury", "SybilRegistry"):
        label = "bind." + name
        contract = c.contracts[name]
        if not c.local:
            rpc.binding(c.w, contract, c.dao.address, c.roles["admin"], label, c.tx.get(label))
        result = c.send(label, "admin", contract.functions.bindGovernance(c.dao.address))
        if c.local:
            require(contract.functions.governance().call() == c.dao.address, "Wrong DAO binding")
        else:
            rpc.binding(c.w, contract, c.dao.address, c.roles["admin"], label, result)
    fixture = {"version": "stub-compact-v1", "group": "demo2",
               "members": sorted(c.roles[r].lower() for r in ("bob", "carol"))}
    model = json_bytes(fixture)
    with open_store(c.work / "objects.db") as db:
        model_hash = put(db, model)
    c.send("registerModel", "admin", c.registry.functions.registerModel(VERSION, model_hash))
    c.send("setActiveModelVersion", "admin", c.registry.functions.setActiveModelVersion(VERSION))
    c.send("deposit", "admin", c.treasury.functions.deposit(), value=VAULT_WEI)
    for actor, units in WEIGHTS.items():
        c.send("transfer." + actor, "admin", c.token.functions.transfer(c.roles[actor], units * DGT))
        require(c.token.functions.balanceOf(c.roles[actor]).call() == units * DGT, "Wrong DGT balance")
    if not c.local:
        for actor, gas in FUNDS.items():
            c.send("fund." + actor, "admin", value=gas * c.cap, to=c.roles[actor])
    reg = c.registry.functions
    require(reg.activeModelVersion().call() == VERSION
            and hex32(reg.modelHash(VERSION).call()) == model_hash, "Model registration mismatch")
    require(c.token.functions.totalSupply().call() == 1000 * DGT, "Wrong supply")
    write_file(c.work / "model.json", model)
    print("SEED OK | 400 / 300 / 300 DGT | demo2 | treasury deposit 0.0002 ETH", flush=True)


def hex32(v):
    return "0x" + bytes(v).hex()


if __name__ == "__main__":
    from .cli import main
    main("seed")
