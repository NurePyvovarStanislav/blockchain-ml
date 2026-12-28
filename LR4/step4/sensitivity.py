"""E07 and E08. Paired perturbations and whole-block learning curves."""

import numpy as np
import pandas as pd
from ml import evaluate, grouping, prepare, train, version

from . import SEEDS
from .common import csv


def flip(votes, order, percent):
    modified = votes.copy()
    mask = order[: round(len(order) * percent / 100)]
    modified.loc[modified.index[mask], "choice"] = 3 - votes.choice.iloc[mask]
    return modified, mask


def noise(model, test, history, links, truth, expected):
    votes = history[history.address.isin(test.index)].reset_index(drop=True)
    if not votes.choice.isin([1, 2]).all():
        raise ValueError("Expected LR1 binary vote history")
    rows = []
    masks = pd.DataFrame(
        {"row": np.arange(len(votes)), "address": votes.address, "proposal_id": votes.proposal_id}
    )
    for seed in SEEDS:
        order = np.random.default_rng(seed).permutation(len(votes))
        masks[str(seed)] = order.argsort() + 1
        for pct in (0, 10, 20, 30):
            changed, mask = flip(votes, order, pct)
            raw = prepare.build_features(test, changed)
            pred = version.predict(model, raw, links, changed)
            m = grouping.group_metrics(truth, pred.cluster)
            if pct == 0:
                if not pred.cluster.equals(expected):
                    raise RuntimeError("E07 control does not match E05")
                base = m["f1"]
                agreement = raw.source_vote_agreement
            n = int((~np.isclose(agreement, raw.source_vote_agreement, equal_nan=True)).sum())
            diff = int(((expected >= 0) != (pred.cluster >= 0)).sum())
            rows.append(
                dict(
                    seed=seed,
                    percent=pct,
                    votes=len(votes),
                    flipped=len(mask),
                    changed_agreement=n,
                    changed_marks=diff,
                    drop=base - m["f1"],
                    **m,
                )
            )
    csv("e07_ranks.csv", masks)
    df = csv("e07_runs.csv", rows)
    print(
        f"E07 | {len(votes)} votes | 5 x 4 levels | median drop at 30% {df[df.percent == 30]['drop'].median():.4f}"
    )


def nested(blocks, seed):
    order = np.random.default_rng(seed).permutation(np.unique(blocks))
    for pct in (20, 40, 60, 80, 100):
        selected = order[: round(len(order) * pct / 100)]
        yield pct, len(selected), np.isin(blocks, selected)


def learning(model, ft, votes, labels, validation):
    blocks = evaluate.blocks(ft, labels.loc[ft.index, "owner_id"])
    rows = []
    included = pd.DataFrame({"address": ft.index, "block": blocks})
    for seed in SEEDS:
        first = np.zeros(len(blocks), dtype=int)
        for pct, count, mask in nested(blocks, seed):
            first[mask & (first == 0)] = pct
            part = ft.loc[mask].copy()
            part["first_source_size"] = part.groupby("first_source").first_source.transform("size")
            raw = evaluate.raw_features(part, votes)
            prep = prepare.fit_preprocessor(raw)
            x = prepare.transform(raw, prep)
            clf = train.make_model("LR", model["lr"]["params"]).fit(x, labels.loc[x.index, "label"])
            val = prepare.transform(validation, prep)
            scores = clf.predict_proba(val)[:, 1]
            m = train.evaluate(
                labels.loc[val.index, "label"].to_numpy(), scores, model["lr"]["threshold"]
            )
            rows.append(
                dict(seed=seed, percent=pct, blocks=count, addresses=len(x), validation=len(val), **m)
            )
        included[str(seed)] = first
    csv("e08_first_percent.csv", included)
    df = csv("e08_runs.csv", rows)
    f = df.pivot(index="seed", columns="percent", values="f1")
    print(
        f"E08 | {count} blocks | 5 x 5 sizes | paired F1 gain 100-20 {(f[100] - f[20]).median():+.4f} | 100-80 {(f[100] - f[80]).median():+.4f}"
    )
