"""E06. Time one batch, with history preparation and validation outside the timer."""

from time import perf_counter

import numpy as np
import pandas as pd
from ml import grouping, version
from scipy.special import expit

from . import SEEDS
from .common import csv


def measure(model, raw, links, votes):
    lr, g = model["lr"], model["grouping"]
    start = perf_counter()
    x = version.matrix(model, raw)
    a = perf_counter()
    scores = expit(x.to_numpy() @ lr["coef"] + lr["intercept"])
    candidates = x.loc[scores >= lr["threshold"]]
    b = perf_counter()
    if g["shared_only"]:
        links = grouping.shared_links(links)
    d = grouping.distances(candidates, g["scale"], links, votes, g["weights"])
    c = perf_counter()
    labels = grouping.cluster(g["method"], g["params"], d)
    groups = pd.Series(-1, index=x.index)
    groups.loc[candidates.index] = labels
    end = perf_counter()
    return dict(
        transform_s=a - start,
        lr_s=b - a,
        distance_s=c - b,
        dbscan_s=end - c,
        total_s=end - start,
        profiles=len(x),
        candidates=len(candidates),
        marked=int((labels >= 0).sum()),
        clusters=len(set(labels) - {-1}),
    ), groups


def run(model, windows):
    rng = np.random.default_rng(SEEDS[0])
    parts = []
    for split, num in zip(("train", "validation", "test"), (3000, 1000, 1000)):
        frame = windows[split]
        parts.append(frame.iloc[rng.choice(len(frame), num, replace=False)])
    raw = pd.concat(parts, verify_integrity=True)
    csv(
        "e06_profiles.csv",
        pd.DataFrame(
            {
                "address": raw.index,
                "split": np.repeat(["train", "validation", "test"], [3000, 1000, 1000]),
            }
        ),
    )
    links, votes = grouping.history(raw.index)
    _, warm = measure(model, raw, links, votes)
    rows = []
    for run in range(1, len(SEEDS) + 1):
        row, labels = measure(model, raw, links, votes)
        if not labels.equals(warm):
            raise RuntimeError("E06 changed between measurements")
        rows.append(dict(run=run, **row))
    if not warm.equals(version.predict(model, raw, links, votes).cluster):
        raise ValueError("E06 and LR3 predictions differ")
    df = csv("e06_runs.csv", rows)
    print(
        f"E06 | {len(raw)} profiles | {row['candidates']} candidates | 5 timed runs | median {df.total_s.median():.6f} s"
    )
