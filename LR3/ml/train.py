"""Step 3. Fixed training split and a separate validation grid."""
import hashlib
import json

import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import ParameterGrid
from threadpoolctl import threadpool_limits

from .baseline import metrics
from .grouping import PROFILES, group_rank, group_thresholds, history, search_groups
from .prepare import DATA, OUTPUT as STEP1, SOURCE, subset, verify_files

OUTPUT = STEP1.parent / "step3"
SEED = 20261210
THRESHOLDS = (0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.85, 0.90)
LOW = (0.15, 0.20, 0.25, 0.35)
GRIDS = {
    "LR": {"C": [0.1, 1, 10], "class_weight": [None, "balanced"]},
    "RF": {"n_estimators": [100, 200], "max_depth": [6, 12, None],
           "class_weight": [None, "balanced"]},
    "HGB": {"max_depth": [3, 4, 6], "class_weight": [None, "balanced"]},
}


def load_split(split, step1=STEP1, data=DATA):
    if split not in ("train", "validation"):
        raise ValueError("Step 3 only accepts train and validation")
    summary = json.loads((step1 / "summary.json").read_text(encoding="utf-8"))
    path = step1 / f"X_{split}.csv"
    if hashlib.sha256(path.read_bytes()).hexdigest() != summary["splits"][split]["sha256"]:
        raise ValueError(f"Changed {path.name}, run python -m ml.prepare")
    x = pd.read_csv(path)
    x.index = pd.read_csv(step1 / f"addresses_{split}.csv")["address"]
    labels = subset(data / "labels.csv", "split", [split], ["address", "label", "true_group_id"])
    labels = labels.rename(columns={"true_group_id": "group"}).set_index("address", verify_integrity=True)
    labels = labels.sort_index()
    if not set(SOURCE).issubset(x.columns):
        raise ValueError("Old features, run python -m ml.prepare")
    # Step 1 writes both X and its sidecar in ascending address order.
    if not x.index.equals(labels.index) or list(x) != summary["columns"]:
        raise ValueError(f"Misaligned {split} data, run python -m ml.prepare")
    return x, labels


def make_model(name, params):
    if name == "LR":
        return LogisticRegression(random_state=SEED, max_iter=1000, **params)
    if name == "RF":
        return RandomForestClassifier(random_state=SEED, n_jobs=1, **params)
    if name == "HGB":
        return HistGradientBoostingClassifier(random_state=SEED, early_stopping=False, **params)
    raise ValueError(name)


def rank(row):
    eligible = row["precision"] >= 0.85 and row["recall"] >= 0.70
    return eligible, row["f1"] if eligible else row["f05"], row["precision"]


def evaluate(y, scores, threshold):
    m = metrics(y, scores >= threshold)
    m["f05"] = 5 * m["tp"] / max(5 * m["tp"] + 4 * m["fp"] + m["fn"], 1)
    return m


def search(x_train, y_train, x_val, y_val):
    results, best, probabilities = [], {}, {}
    for name, grid in GRIDS.items():
        for params in ParameterGrid(grid):
            model = make_model(name, params)
            model.fit(x_train, y_train)
            scores = model.predict_proba(x_val)[:, 1]
            for threshold in THRESHOLDS:
                m = evaluate(y_val, scores, threshold)
                row = dict(model=name, params=params, threshold=threshold, **m)
                results.append(row)
                if name not in best or rank(row) > rank(best[name]):
                    best[name] = row
                    probabilities[name] = scores
    return results, best, probabilities


def diagnostics(train, y, val, truth, best, scores):
    # Compare the same LR settings before/after feature engineering and inspect
    # low cutoffs separately. These probes cannot change the frozen grid winner.
    old = train.columns.drop(SOURCE + ["large_nonservice"])
    probes = {
        "old_LR": (old, {"C": 0.1, "class_weight": "balanced"}),
        "LR19": (old, best["LR"]["params"]),
        "LR22": (train.columns.drop("source_amount_std"), best["LR"]["params"]),
    }
    scores = scores.copy()
    for key, (columns, params) in probes.items():
        model = make_model("LR", params).fit(train[columns], y)
        scores[key] = model.predict_proba(val[columns])[:, 1]
    checks = [dict(model=k, threshold=t, **evaluate(truth, s, t))
              for k, s in scores.items() for t in sorted(THRESHOLDS + LOW)]
    return pd.DataFrame(checks), pd.DataFrame(dict(label=truth, **scores))


def save_grid(path, rows):
    flat = [{**row, **row["params"]} for row in rows]
    pd.DataFrame(flat).drop(columns="params").to_csv(
        path, index=False, na_rep="None", float_format="%.12g", lineterminator="\n")


@threadpool_limits.wrap(limits=1)
def main():
    if not (STEP1 / "summary.json").exists():
        raise FileNotFoundError("Run python -m ml.prepare first")
    verify_files(DATA)
    train, yt = load_split("train")
    val, yv = load_split("validation")
    print(f"STEP 3 | seed={SEED} | train={len(train)} | validation={len(val)} | features={train.shape[1]}")
    y, truth = yt.label.to_numpy(), yv.label.to_numpy()
    rows, best, scores = search(train, y, val, truth)
    checks, distribution = diagnostics(train, y, val, truth, best, scores)
    print(f"GRID | {len(rows) // len(THRESHOLDS)} fits x {len(THRESHOLDS)} thresholds = {len(rows)} results")
    for name, r in best.items():
        print(f"{name} | t={r['threshold']} | P={r['precision']:.4f} R={r['recall']:.4f}"
              f" F1={r['f1']:.4f} F0.5={r['f05']:.4f}")
        print("   |", " ".join(f"{k}={v}" for k, v in r["params"].items()))
    print(f"TARGET | P>=0.85 and R>=0.70 | {sum(rank(r)[0] for r in rows)}/{len(rows)} settings")
    selected = max(best.values(), key=rank)
    name = selected["model"]
    candidates = val.loc[scores[name] >= selected["threshold"]]
    print(f"SELECTED | {name} | {len(candidates)} candidates | TP={selected['tp']} FP={selected['fp']}")
    links, votes = history(yv.index)
    groups, chosen, scale = search_groups(train, candidates, yv, links, votes)
    for profile in PROFILES:
        r = max((r for r in groups if r["profile"] == profile), key=group_rank)
        print(f"{profile:9} | {r['method']:7} | groups={r['clusters']} | marked={r['marked']}"
              f" | pair F1={r['pair_f1']:.4f}")
    weights, shared_only = PROFILES[chosen["profile"]]
    print("GROUPING |", chosen["method"], " ".join(f"{k}={v}" for k, v in chosen["params"].items()))
    print(f"AFTER GROUPING | TP={chosen['tp']} FP={chosen['fp']} FN={chosen['fn']} TN={chosen['tn']}")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    save_grid(OUTPUT / "grid.csv", rows)
    save_grid(OUTPUT / "groups.csv", groups)
    after = group_thresholds(val, scores[name], THRESHOLDS + LOW, yv, chosen, scale, links, votes)
    for path, table in [("thresholds.csv", checks), ("scores.csv", distribution),
                        ("group_thresholds.csv", after)]:
        table.to_csv(OUTPUT / path, index=False, float_format="%.12g", lineterminator="\n")
    selection = dict(seed=SEED, split="validation", best=best, classifier=name,
                     weights=weights, shared_only=shared_only, scale=scale, grouping=chosen)
    (OUTPUT / "selection.json").write_text(json.dumps(selection, indent=2) + "\n",
                                            encoding="utf-8", newline="\n")
    print("PASS | step 3 | runtime/step3 | validation only")


if __name__ == "__main__":
    main()
