"""Step 2. Validate the shared first funding source rule from LR1."""
import csv
import json

import pandas as pd

from .prepare import DATA, OUTPUT as STEP1, verify_files

OUTPUT = STEP1.parent / "step2"


def validation_data(folder=DATA, step1=STEP1):
    path = step1 / "addresses_validation.csv"
    if not path.exists():
        raise FileNotFoundError("Run python -m ml.prepare first")
    verify_files(folder)
    addresses = pd.read_csv(path).set_index("address", verify_integrity=True).index
    features = pd.read_csv(folder / "features.csv", usecols=[
        "address", "split", "first_source_size", "kind"
    ])
    features = features.loc[features.split == "validation"].set_index("address")
    with (folder / "labels.csv").open(encoding="utf-8", newline="") as stream:
        rows = [(r["address"], int(r["label"])) for r in csv.DictReader(stream)
                if r["split"] == "validation"]
    labels = pd.DataFrame(rows, columns=["address", "label"]).set_index("address")
    if any(not x.index.sort_values().equals(addresses.sort_values()) for x in (features, labels)):
        raise ValueError("Validation addresses differ from step 1")
    return features.loc[addresses, ["first_source_size", "kind"]], labels.loc[addresses, "label"]


def predict(features, k, include_services=False):
    # LR1 counts distinct addresses within each split, before log1p and imputation.
    sizes = features["first_source_size"].fillna(0)
    allowed = features["kind"].eq("nonservice")
    if include_services:
        allowed = allowed | features["kind"].eq("service")
    return (allowed & sizes.ge(k)).astype(int)


def metrics(y, pred):
    tp = int(((y == 1) & (pred == 1)).sum())
    fp = int(((y == 0) & (pred == 1)).sum())
    fn = int(((y == 1) & (pred == 0)).sum())
    tn = len(y) - tp - fp - fn
    return dict(tp=tp, fp=fp, fn=fn, tn=tn,
                precision=tp / max(tp + fp, 1), recall=tp / max(tp + fn, 1),
                f1=2 * tp / max(2 * tp + fp + fn, 1))


def main():
    x, y = validation_data()
    print(f"VALIDATION | {len(x)} addresses | {y.sum()} Sybil | no test evaluation")
    print("Sources       k    TP   FP   FN   TN    Precision  Recall      F1")
    results = []
    for include_services in (True, False):
        for k in (2, 3):
            m = metrics(y, predict(x, k, include_services))
            results.append(dict(k=k, include_services=include_services, **m))
            sources = "known" if include_services else "nonservice"
            print(f"{sources:12}  {k}  {m['tp']:4} {m['fp']:4} {m['fn']:4} {m['tn']:4}"
                  f"    {m['precision']:.4f}    {m['recall']:.4f}  {m['f1']:.4f}")

    # Keep services only for comparison. If neither k meets the targets, report best F1.
    candidates = [r for r in results if not r["include_services"]]
    eligible = [r for r in candidates if r["precision"] >= 0.85 and r["recall"] >= 0.70]
    best = max(eligible or candidates, key=lambda r: r["f1"])
    print(f"BASELINE | nonservice | k={best['k']} | F1={best['f1']:.4f}")
    output = dict(split="validation", rows=len(x), results=results, selected=best)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "baseline.json").write_text(json.dumps(output, indent=2) + "\n",
                                          encoding="utf-8", newline="\n")
    print("PASS | step 2 | runtime/step2/baseline.json")


if __name__ == "__main__":
    main()
