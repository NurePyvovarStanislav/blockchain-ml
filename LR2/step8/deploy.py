"""Deploy all four LR2 contracts in dependency order and keep exact constructor bytes."""

from web3 import Web3

from offchain.oracle import require
from . import rpc
from .network import (DGT, NAMES, SEPOLIA, check_admin_cost, gas_limit,
                      json_bytes, sha256, validate_receipt, visible_code)


def constructor(w, artifact, name, roles, addresses, times):
    admin = roles["admin"]
    if name == "GovernanceToken":
        args = (admin, 1000 * DGT)
    elif name == "Treasury":
        args = (admin, admin)
    elif name == "SybilRegistry":
        args = (admin,)
    else:
        args = (*addresses, admin, admin, admin, roles["oracle"], *times)
    factory = w.eth.contract(abi=artifact["abi"], bytecode=artifact["bytecode"]["object"])
    return factory.constructor(*args), args


def runtime(w, name, artifact, result, local=False):
    addr = result["address"]
    code = w.eth.get_code(addr) if local else visible_code(w, addr, name, result["block"])
    expected = bytearray(Web3.to_bytes(hexstr=artifact["deployedBytecode"]["object"]))
    require(len(code) == len(expected) and code,
            f"Wrong runtime size for {name}: got {len(code)}, expected {len(expected)}")
    for refs in artifact["deployedBytecode"].get("immutableReferences", {}).values():
        for item in refs:
            i, j = item["start"], item["start"] + item["length"]
            expected[i:j] = code[i:j]
    require(code == expected, "Unexpected runtime code: " + name)
    return code


def check_resume(w, state, builds, cap):
    """Read-only. No keys, no signing, no writing progress, no broadcasting."""
    require(state.get("tx") and w.eth.chain_id == state.get("chainId") == SEPOLIA
            and state["capWei"] == cap, "Missing or incompatible Sepolia progress")
    roles, txs = state["roles"], state["tx"]
    admin = roles["admin"]
    addresses = []
    for name in NAMES:
        rpc.stage(w, "check deploy." + name)
        artifact = builds[name]
        require(state["build"][name] == sha256(Web3.to_bytes(hexstr=artifact["bytecode"]["object"])),
                "Build changed for " + name)
        construct, _ = constructor(w, artifact, name, roles, addresses, (180, 180, 600, 60))
        args = {"from": admin, "value": 0, "data": construct.data_in_transaction}
        label = "deploy." + name
        tx = txs.get(label)
        if tx is None:
            require(set(txs) == {"deploy." + k for k in NAMES[:len(addresses)]}
                    and name not in state["contracts"], "Deployment gap in progress.json")
            limit = gas_limit(w, args, label)
            cost = check_admin_cost(txs, cap, label, limit, 0)
            require(w.eth.get_balance(admin) >= cost, "Insufficient test ETH for " + name)
            print(f"RESUME OK | {len(addresses)}/4 confirmed | next {label} | no transactions sent")
            return
        require(tx["intent"] == sha256(json_bytes(args)) and tx["role"] == "admin",
                f"Wrong saved intent for {name}")
        if not tx.get("block"):
            print(f"PENDING {name} | {tx['hash']} | resume the same signed transaction")
            return
        validate_receipt(w, tx, admin, label)
        code = runtime(w, name, artifact, tx)
        old = state["contracts"].get(name)
        require(not old or (old["address"] == tx["address"] and old["tx"] == tx["hash"]
                            and old["runtimeHash"] == Web3.to_hex(Web3.keccak(code))),
                "Existing contract mismatch: " + name)
        addresses.append(tx["address"])
        print(f"CONFIRMED {name} | {tx['address']} | gas {tx['gasUsed']:,} | {tx['hash']}")
    statuses = {}
    for name, addr in zip(NAMES[1:3], addresses[1:3]):
        label = "bind." + name
        contract = w.eth.contract(address=addr, abi=builds[name]["abi"])
        statuses[name] = rpc.binding(w, contract, addresses[3], admin, label, txs.get(label))
    require(statuses["Treasury"] == "MINED" or statuses["SybilRegistry"] == "NEW",
            "Unexpected binding order. Check the saved transactions")
    count = sum(s == "MINED" for s in statuses.values())
    if count == 2 and "registerModel" not in txs:
        from .seed import VERSION
        rpc.stage(w, "check registerModel")
        registry = w.eth.contract(address=addresses[2], abi=builds["SybilRegistry"]["abi"])
        require(registry.functions.modelHash(VERSION).call() == bytes(32),
                "Model already registered without a matching journal entry. No replacement")
        print("NEXT registerModel | both bindings confirmed")
    print(f"RESUME OK | 4/4 deployments | {count}/2 bindings mined | no transactions sent")


def deploy(c):
    admin = c.roles["admin"]
    addresses = []
    for name in NAMES:
        artifact = c.builds[name]
        construct, args = constructor(c.w, artifact, name, c.roles, addresses, c.times)
        result = c.send("deploy." + name, "admin", construct)
        addr = result["address"]
        code = runtime(c.w, name, artifact, result, c.local)
        old = c.state["contracts"].get(name)
        require(not old or (old["address"] == addr and old["tx"] == result["hash"]
                            and old["runtimeHash"] == Web3.to_hex(Web3.keccak(code))),
                "Deployment differs from saved record for " + name)
        inputs = next(t["inputs"] for t in artifact["abi"] if t["type"] == "constructor")
        encoded = c.w.codec.encode([i["type"] for i in inputs], args)
        c.state["contracts"][name] = dict(address=addr, constructorArgs=Web3.to_hex(encoded),
                                          tx=result["hash"], block=result["block"],
                                          runtimeHash=Web3.to_hex(Web3.keccak(code)))
        c.contracts[name] = c.w.eth.contract(address=addr, abi=artifact["abi"], decode_tuples=True)
        addresses.append(addr)
        c.save()
    c.token, c.treasury, c.registry, c.dao = [c.contracts[k] for k in NAMES]
    dao = c.dao.functions
    actual = [getattr(dao, x)().call() for x in ("token", "treasury", "registry")]
    durations = [getattr(dao, x)().call() for x in ("commitDuration", "revealDuration", "analysisDuration", "timelock")]
    require(actual == addresses[:3] and tuple(durations) == c.times, "Wrong DAO wiring or durations")
    require(dao.currentOracle().call() == c.roles["oracle"]
            and dao.hasRole(dao.ORACLE_ROLE().call(), c.roles["oracle"]).call()
            and dao.hasRole(dao.PROPOSER_ROLE().call(), admin).call(), "Wrong roles")
    print("DEPLOY OK | four runtime bytecodes, links and roles checked", flush=True)


if __name__ == "__main__":
    from .cli import main
    main("deploy")
