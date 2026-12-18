"""Step 5. Export binary LR as numeric JSON and replay the frozen pipeline."""
import hashlib
import json

import numpy as np
import pandas as pd
from scipy.special import expit
from threadpoolctl import threadpool_limits

from . import grouping, prepare, train

VERSION = "lr-dbscan-v1"
VERSION_ID = "0x" + VERSION.encode("ascii").ljust(32, b"\0").hex()
MODEL = prepare.ROOT / "model" / (VERSION + ".json")
OUTPUT = prepare.OUTPUT.parent / "step5"


def read(path):
    return json.loads(path.read_bytes())


def load_model(path, expected_hash):
    """Use the registry digest for on-chain checks. Never normalize the input."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected_hash.removeprefix("0x").lower():
        raise ValueError("Model SHA-256 mismatch")
    model = json.loads(data)
    if model["version"] != VERSION:
        raise ValueError("Unexpected model version")
    return model


def release_hash():
    return "0x" + MODEL.with_suffix(".sha256").read_text(encoding="ascii").split()[0]


def export():
    spec = read(train.OUTPUT / "selection.json")
    group = spec["grouping"]
    if (spec["split"], spec["seed"], spec["classifier"], group["method"]) != (
            "validation", train.SEED, "LR", "DBSCAN"):
        raise ValueError("Expected LR + DBSCAN from step 3")
    choice = spec["best"]["LR"]
    x, y = train.load_split("train")
    lr = train.make_model("LR", choice["params"]).fit(x, y.label)
    model = dict(version=VERSION, seed=train.SEED, features=list(x), log1p=prepare.LOG,
                 preprocessor=read(prepare.OUTPUT / "preprocessor.json"),
                 lr=dict(params=choice["params"], coef=lr.coef_[0].tolist(),
                         intercept=float(lr.intercept_[0]), threshold=choice["threshold"]),
                 grouping=dict(method=group["method"], params=group["params"],
                               weights=spec["weights"], scale=spec["scale"],
                               shared_only=spec["shared_only"]))
    data = (json.dumps(model, indent=2, allow_nan=False) + "\n").encode("utf-8")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    path = OUTPUT / MODEL.name
    path.write_bytes(data)
    return path


def predict(model, raw, links, votes):
    """Run on one full history window. No target labels or scenario IDs."""
    return predict_matrix(model, matrix(model, raw), links, votes)


def matrix(model, raw):
    if model["log1p"] != prepare.LOG:
        raise ValueError("Incompatible preprocessing")
    x = prepare.transform(raw, model["preprocessor"])[model["features"]]
    # Same precision as the matrices in steps 1 and 4.
    return pd.DataFrame(np.char.mod("%.12g", x.to_numpy()).astype(float),
                        index=x.index, columns=x.columns)


def predict_matrix(model, x, links, votes):
    if list(x) != model["features"]:
        raise ValueError("Feature order mismatch")
    lr = model["lr"]
    scores = expit(x.to_numpy() @ lr["coef"] + lr["intercept"])
    candidates = x.loc[scores >= lr["threshold"]]
    g = model["grouping"]
    if g["shared_only"]:
        links = grouping.shared_links(links)
    dist = grouping.distances(candidates, g["scale"], links, votes, g["weights"])
    clusters = grouping.cluster(g["method"], g["params"], dist)
    result = pd.DataFrame({"LR": scores, "cluster": -1}, index=x.index)
    result.loc[candidates.index, "cluster"] = clusters
    return result


@threadpool_limits.wrap(limits=1)
def main():
    from . import evaluate

    # Rebuilding is for comparison only. Never overwrite the published bytes.
    path = export()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    rebuilt = load_model(path, digest)
    published = load_model(MODEL, release_hash())
    print(f"EXPORT | {path.name} | train only | {len(rebuilt['features'])} features")
    print(f"RELEASE | {VERSION} | {MODEL.stat().st_size} bytes")
    print(f"SHA-256 | {release_hash()}")
    print("REBUILD |", "byte-identical" if release_hash() == "0x" + digest else
          "different bytes, checking predictions against the fixed release")
    spec = read(train.OUTPUT / "selection.json")
    if read(evaluate.OUTPUT / "results.json")["validation"] != spec:
        raise ValueError("Steps 3 and 4 use different settings")
    f, votes, _ = evaluate.histories()
    raw = evaluate.raw_features(f.loc[f.split == "test"], votes)
    links, choices = grouping.history(raw.index)
    expected = pd.read_csv(evaluate.OUTPUT / "predictions.csv", index_col="address")
    if not raw.index.equals(expected.index):
        raise ValueError("Inconsistent test addresses")
    for model in (rebuilt, published):
        out = predict(model, raw, links, choices)
        if not (np.allclose(out.LR, expected.LR, atol=1e-7, rtol=0)
                and np.array_equal(out.LR >= model["lr"]["threshold"], expected.flag_LR)
                and np.array_equal(out.cluster, expected.cluster)
                and np.array_equal(out.cluster >= 0, expected["flag_LR+DBSCAN"])):
            raise ValueError("Replay differs from step 4")
    print(f"REPLAY OK | {len(out)} addresses | {(out.cluster >= 0).sum()} marked | step 4 matched")
    print("PASS | step 5 | model file and predictions checked")


if __name__ == "__main__":
    main()
