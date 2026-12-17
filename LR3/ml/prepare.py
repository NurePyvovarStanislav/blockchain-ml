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
ACTIVE = SPLITS[:2]  # Hold out test until step 4.
# No IDs, raw choices or targets. Only past, completed polls inform agreement.
BASE = [
    "tx_count", "tx_per_day", "age_days", "median_gap_hours", "counterparty_count",
    "first_source_size", "amount_median", "amount_iqr", "fee_median", "vote_count",
    "vote_delay_median_hours", "vote_delay_iqr_hours",
]
SOURCE = ["source_delay_std", "source_vote_agreement", "source_amount_std"]
NUMERIC = BASE + ["counterparty_ratio", "shared_hour_rate"] + SOURCE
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


def subset(path, key, allowed, usecols=None):
    """LR1 mixes windows in one CSV. Read only routing keys before filtering rows."""
    keys = pd.read_csv(path, usecols=[key])[key]
    skip = np.flatnonzero(~keys.isin(allowed)) + 1  # CSV header is line zero
    return pd.read_csv(path, skiprows=skip, usecols=usecols)


def check_splits(f, ids, tx, votes, proposals, splits=SPLITS):
    if not f[["split", "cutoff"]].equals(ids[["split", "cutoff"]]):
        raise ValueError("Address, split or cutoff mismatch")
    if set(f.split) != set(splits) or f.groupby("split").cutoff.nunique().ne(1).any():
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
    ends = f.groupby("split").cutoff.first().loc[list(splits)]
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
    if "split" in f and f.split.nunique() > 1:
        raise ValueError("Build features for one split at a time")
    # Never pool an exchange, unknown source or wallets from a different split.
    sources = f.first_source.where(f.kind.eq("nonservice")).replace("", np.nan)
    v = votes.assign(source=votes.address.map(sources), hour=votes.created // 3600)
    v = v.dropna(subset=["source"])
    shared = v.duplicated(["source", "proposal_id", "hour"], keep=False)
    counts = v.loc[shared, "address"].value_counts()
    x["shared_hour_rate"] = counts.reindex(f.index, fill_value=0) / f.vote_count.clip(lower=1)

    # Compare only co-voters on the same historical proposal. No self-pairs.
    by_poll = v.groupby(["source", "proposal_id"])
    peers = by_poll.address.transform("size") - 1
    matches = v.groupby(["source", "proposal_id", "choice"]).address.transform("size") - 1
    total = peers.groupby(v.source).sum()
    agreement = matches.groupby(v.source).sum() / total.replace(0, np.nan)
    residual = (v.delay_hours - by_poll.delay_hours.transform("mean")).where(peers > 0)
    spread = residual.pow(2).groupby(v.source).mean().pow(0.5)
    x["source_delay_std"] = sources.map(spread)
    x["source_vote_agreement"] = sources.map(agreement)
    amounts = np.log(f.amount_median.where(f.amount_median > 0))
    x["source_amount_std"] = amounts.groupby(sources).transform("std")
    x["large_nonservice"] = sources.map(sources.value_counts()).ge(3).astype(int)

    # nonservice = (0, 0), service = (1, 0), unknown = (0, 1).
    x["source_service"] = f.kind.eq("service").astype(int)
    x["source_unknown"] = (~f.kind.isin(["nonservice", "service"])).astype(int)
    x["gap_missing"] = f.median_gap_hours.isna().astype(int)
    x["fee_missing"] = f.fee_median.isna().astype(int)
    x["no_votes"] = f.vote_count.eq(0).astype(int)
    return x


def numeric_values(x, medians):
    values = x[NUMERIC].fillna(medians)
    values[LOG] = np.log1p(values[LOG])
    return values


def fit_preprocessor(train):
    medians = train[NUMERIC].median().fillna(0).to_dict()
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
    f = subset(folder / "features.csv", "split", ACTIVE).set_index("address", verify_integrity=True).sort_index()
    ids = subset(folder / "labels.csv", "split", ACTIVE, [
        "address", "split", "cutoff", "owner_id", "true_group_id"
    ]).set_index("address", verify_integrity=True).sort_index()
    tx = subset(folder / "transfers.csv", "address", f.index, [
        "tx_id", "address", "timestamp", "direction", "counterparty"
    ])
    votes = subset(folder / "votes.csv", "address", f.index)
    proposals = subset(folder / "proposals.csv", "split", ACTIVE).set_index("proposal_id", verify_integrity=True)
    check_splits(f, ids, tx, votes, proposals, ACTIVE)
    votes["delay_hours"] = (votes.created - votes.proposal_id.map(proposals.start)) / 3600
    print(f"LR1 OK | {len(f)} addresses | {len(tx)} transfers | {len(votes)} votes")
    print("SPLITS OK | separate addresses, owners, groups, funding sources and time windows")

    frames = {}
    for name in ACTIVE:
        part = f.loc[f.split == name]
        history = votes.loc[votes.address.isin(part.index)]
        frames[name] = build_features(part, history)
        usable = frames[name].source_vote_agreement.notna().sum()
        print(f"{name:10} | {usable} addresses with shared voting history")
    params = fit_preprocessor(frames["train"])
    print(f"FIT | train only | {len(NUMERIC)} numeric + {len(frames['train'].columns) - len(NUMERIC)} binary features")
    output.mkdir(parents=True, exist_ok=True)
    summary = {"source": manifest, "columns": list(frames["train"]), "log1p": LOG,
               "train_missing": frames["train"][NUMERIC].isna().sum().to_dict(), "splits": {}}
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
    print("PASS | step 1 | runtime/step1 | train + validation only")


if __name__ == "__main__":
    prepare()
