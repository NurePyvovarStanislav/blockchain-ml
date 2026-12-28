"""E09. Two model files, one serialized input, private Anvil only."""

import json
import subprocess
from copy import deepcopy

import pandas as pd
from ml import grouping, train, version
from oracle import chain, demo

from . import OUT, ROOT, SEEDS
from .common import csv, save, sha

V1 = version.VERSION
V2 = "lr-dbscan-v2"


def key(name):
    return name.encode("ascii").ljust(32, b"\0")


def verify_model(path, name, expected):
    data = path.read_bytes()
    if sha(data) != expected:
        raise ValueError(f"SHA-256 mismatch for {name}")
    model = json.loads(data)
    if model["version"] != name:
        raise ValueError("Unexpected version ID")
    return model


def group_sets(series):
    good = series[series >= 0]
    return {frozenset(part.index) for _, part in good.groupby(good)}


def run(model, xt, yt, x, links, votes, truth, expected):
    v2 = deepcopy(model)
    v2["version"] = V2
    lr = v2["lr"]
    lr["params"]["C"] = 1
    estimator = train.make_model("LR", lr["params"]).fit(xt, yt)
    lr.update(coef=estimator.coef_[0].tolist(), intercept=float(estimator.intercept_[0]))
    (OUT / version.MODEL.name).write_bytes(version.MODEL.read_bytes())
    save(V2 + ".json", v2)
    paths = {k: OUT / (k + ".json") for k in (V1, V2)}
    hashes = {k: sha(path.read_bytes()) for k, path in paths.items()}
    if hashes[V1] != version.release_hash()[2:] or hashes[V1] == hashes[V2]:
        raise ValueError("Invalid model files")
    payload = OUT / "e09_input.json"
    save(
        payload.name,
        {
            "addresses": list(x.index),
            "features": list(x),
            "matrix": x.to_numpy().tolist(),
            "links": links[["address", "source"]].to_dict("records"),
            "votes": votes[["address", "proposal_id", "choice"]].to_dict("records"),
        },
    )
    digest = sha(payload.read_bytes())
    subprocess.run(["forge", "build", "src", "--quiet"], cwd=ROOT.parent / "LR2", check=True)
    rows, receipts = [], []
    with demo.anvil() as w:
        admin = w.eth.accounts[0]

        def send(action, fn):
            receipt = demo.send(w, fn, admin)
            receipts.append(
                dict(
                    action=action,
                    tx=w.to_hex(receipt.transactionHash),
                    block=receipt.blockNumber,
                    status=receipt.status,
                    gas=receipt.gasUsed,
                )
            )
            return receipt

        deployment = send("deploy", chain.contract(w, "SybilRegistry").constructor(admin))
        reg = chain.contract(w, "SybilRegistry", deployment.contractAddress)
        for name in paths:
            send("register " + name, reg.functions.registerModel(key(name), bytes.fromhex(hashes[name])))
        send("activate " + V1, reg.functions.setActiveModelVersion(key(V1)))
        if reg.functions.activeModelVersion().call() != key(V1):
            raise RuntimeError("v1 not active")
        for run_id in range(1, len(SEEDS) + 1):
            pair = {}
            for name, path in paths.items():
                registered = bytes(reg.functions.modelHash(key(name)).call()).hex()
                frozen = verify_model(path, name, registered)
                data = payload.read_bytes()
                if sha(data) != digest:
                    raise ValueError("Input changed between runs")
                obj = json.loads(data)
                matrix = pd.DataFrame(
                    obj["matrix"],
                    index=pd.Index(obj["addresses"], name="address"),
                    columns=obj["features"],
                )
                groups = version.predict_matrix(
                    frozen, matrix, pd.DataFrame(obj["links"]), pd.DataFrame(obj["votes"])
                ).cluster
                if not groups.index.equals(truth.index) or (name == V1 and not groups.equals(expected)):
                    raise ValueError("Registry replay and E05 disagree")
                pair[name] = groups
                rows.append(
                    dict(
                        run=run_id,
                        version=name,
                        C=frozen["lr"]["params"]["C"],
                        model_hash=registered,
                        input_hash=digest,
                        **grouping.group_metrics(truth, groups),
                    )
                )
            if run_id == 1:
                reference = pd.DataFrame(pair)
            elif not pd.DataFrame(pair).equals(reference):
                raise RuntimeError("Registry replay not deterministic")
        identical = len(group_sets(pair[V1]) & group_sets(pair[V2]))
        changed = int(((pair[V1] >= 0) != (pair[V2] >= 0)).sum())
        save(
            "e09_registry.json",
            dict(
                chain=w.eth.chain_id,
                address=reg.address,
                receipts=receipts,
                active=V1,
                model_hashes=hashes,
                input_sha256=digest,
                identical_groups=identical,
                changed_marks=changed,
            ),
        )
    csv("e09_runs.csv", rows)
    csv("e09_groups.csv", reference.reset_index())
    print(
        f"E09 | Anvil | 2/2 model hashes | 5 pairs | {changed} changed flags | {identical} identical groups"
    )
