"""Step 1. Build address features from the frozen LR1 histories."""
# pyright: reportCallIssue=false
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT.parent / "LR1" / "data" / "synthetic"
OUTPUT = ROOT / "runtime" / "step1"
SPLITS = ("train", "validation", "test")
# Explicit list: IDs, vote direction, labels and the redundant vote_participation stay out.
BASE = [
    "tx_count", "tx_per_day", "age_days", "median_gap_hours", "counterparty_count",
    "first_source_size", "amount_median", "amount_iqr", "fee_median", "vote_count",
    "vote_delay_median_hours", "vote_delay_iqr_hours",
]
NUMERIC = BASE + ["counterparty_ratio", "shared_hour_rate"]
LOG = ["tx_count", "tx_per_day", "median_gap_hours", "first_source_size",
       "amount_median", "amount_iqr"]


def verify_files(folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    for name, expected in manifest["files"].items():
        data = (folder / name).read_bytes()
        # A Windows Git checkout can convert the original LF line endings to CRLF.
        if hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest() != expected:
            raise ValueError(f"LR1 SHA-256 mismatch: {name}")
    return manifest


def check_splits(f, ids, tx, votes, proposals):
    if not f[["split", "cutoff"]].equals(ids[["split", "cutoff"]]):
        raise ValueError("Address, split or cutoff mismatch")
    if set(f.split) != set(SPLITS) or f.groupby("split").cutoff.nunique().ne(1).any():
        raise ValueError("Unexpected split or cutoff")
    for col in ["owner_id", "true_group_id"]:
        if ids.groupby(col).split.nunique().gt(1).any():
            raise ValueError(f"Cross-split {col}")
    if f.groupby("first_source").split.nunique().gt(1).any():
        raise ValueError("Cross-split first_source")
    if tx.tx_id.duplicated().any() or votes.duplicated(["address", "proposal_id"]).any():
        raise ValueError("Duplicate transfer or vote")

    # The LR1 generator uses disjoint 90-day windows, with an exclusive upper bound.
    window = 90 * 86400
    ends = f.groupby("split").cutoff.first().loc[list(SPLITS)]
    if ends.diff().lt(window).any():
        raise ValueError("Overlapping observation windows")
    for events, clock in [(tx, "timestamp"), (votes, "created")]:
        end = events.address.map(f.cutoff)
        if not ((events[clock] >= end - window) & (events[clock] < end)).all():
            raise ValueError(f"Unknown address or out-of-window {clock}")
    incoming = tx.loc[tx.direction == "in"]
    if incoming.address.map(f.split).groupby(incoming.counterparty).nunique().gt(1).any():
        raise ValueError("Cross-split funding source")
    p = votes.join(proposals, on="proposal_id")
    if not (p.split.eq(p.address.map(f.split)) & p.created.ge(p.start)
            & p.created.lt(p.end) & p.end.le(p.address.map(f.cutoff))).all():
        raise ValueError("Invalid historical vote")


def build_features(f, votes):
    """Work on one observation window. No target information is needed."""
    x = f[BASE].copy()
    x["counterparty_ratio"] = f.counterparty_count / f.tx_count
    # Fraction of past votes made in the same UTC hour and proposal as a peer
    # funded by the same known non-service source. Do not compare vote choices.
    sources = f.first_source.where(f.kind.eq("nonservice"))
    v = votes.assign(source=votes.address.map(sources), hour=votes.created // 3600)
    v = v.dropna(subset=["source"])
    shared = v.duplicated(["source", "proposal_id", "hour"], keep=False)
    counts = v.loc[shared, "address"].value_counts()
    x["shared_hour_rate"] = counts.reindex(f.index, fill_value=0) / f.vote_count.clip(lower=1)

    # nonservice = (0, 0), service = (1, 0), unknown = (0, 1).
    x["source_service"] = f.kind.eq("service").astype(int)
    x["source_unknown"] = f.kind.isna().astype(int)
    x["gap_missing"] = f.median_gap_hours.isna().astype(int)
    x["fee_missing"] = f.fee_median.isna().astype(int)
    x["no_votes"] = f.vote_count.eq(0).astype(int)
    return x


def numeric_values(x, medians):
    values = x[NUMERIC].fillna(medians)
    values[LOG] = np.log1p(values[LOG])
    return values


def fit_preprocessor(train):
    medians = train[NUMERIC].median().to_dict()
    values = numeric_values(train, medians)
    return {"median": medians, "mean": values.mean().to_dict(),
            "scale": values.std(ddof=0).replace(0, 1).to_dict()}


def transform(x, params):
    values = numeric_values(x, params["median"])
    scaled = (values - pd.Series(params["mean"])) / pd.Series(params["scale"])
    result = pd.concat([scaled[NUMERIC], x.drop(columns=NUMERIC)], axis=1)
    if not np.isfinite(result.to_numpy()).all():
        raise ValueError("Invalid value after preprocessing")
    return result


def prepare(folder=DATA, output=OUTPUT):
    manifest = verify_files(folder)
    f = pd.read_csv(folder / "features.csv").set_index("address", verify_integrity=True).sort_index()
    # Only split metadata is used to audit isolation. Never read label or scenario.
    ids = pd.read_csv(folder / "labels.csv", usecols=[
        "address", "split", "cutoff", "owner_id", "true_group_id"
    ]).set_index("address", verify_integrity=True).sort_index()
    tx = pd.read_csv(folder / "transfers.csv", usecols=[
        "tx_id", "address", "timestamp", "direction", "counterparty"
    ])
    votes = pd.read_csv(folder / "votes.csv", usecols=["address", "proposal_id", "created"])
    proposals = pd.read_csv(folder / "proposals.csv").set_index("proposal_id", verify_integrity=True)
    check_splits(f, ids, tx, votes, proposals)
    print(f"LR1 OK | {len(f)} addresses | {len(tx)} transfers | {len(votes)} votes")
    print("SPLITS OK | separate addresses, owners, groups, funding sources and time windows")

    frames = {}
    for name in SPLITS:
        part = f.loc[f.split == name]
        frames[name] = build_features(part, votes.loc[votes.address.isin(part.index)])
    params = fit_preprocessor(frames["train"])
    print(f"FIT | train only | {len(NUMERIC)} numeric + {len(frames['train'].columns) - len(NUMERIC)} binary features")
    output.mkdir(parents=True, exist_ok=True)
    summary = {"source": manifest, "columns": list(frames["train"]), "log1p": LOG,
               "train_missing": frames["train"][BASE].isna().sum().to_dict(), "splits": {}}
    for name, frame in frames.items():
        x = transform(frame, params)
        # Keep addresses in a separate file, in the same row order as X.
        path = output / f"X_{name}.csv"
        x.to_csv(path, index=False, float_format="%.12g", lineterminator="\n")
        x.index.to_frame(index=False).to_csv(output / f"addresses_{name}.csv",
                                             index=False, lineterminator="\n")
        cutoff = pd.Timestamp(f.loc[x.index[0], "cutoff"], unit="s", tz="UTC").date().isoformat()
        summary["splits"][name] = {"rows": len(x), "cutoff_utc": cutoff,
                                   "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        print(f"{name:10} | {len(x)} x {len(x.columns)} | events before {cutoff} UTC | NaN/Inf: 0")
    for name, data in [("preprocessor", params), ("summary", summary)]:
        body = json.dumps(data, indent=2, allow_nan=False) + "\n"
        (output / f"{name}.json").write_text(body, encoding="utf-8", newline="\n")
    print("PASS | step 1 | runtime/step1")


if __name__ == "__main__":
    prepare()
