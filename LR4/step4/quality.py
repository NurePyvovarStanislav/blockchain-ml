"""Frozen validation choices. No LR3 runtime files or test-driven selection."""

import numpy as np
import pandas as pd
from ml import baseline, evaluate, grouping, train, version

from . import FINAL, SEEDS
from .common import csv, save

# Reproduced by LR3/ml/train.py on validation. (TP, FP) fixes the other two counts too.
MODELS = {
    "RF": ({"n_estimators": 100, "max_depth": None, "class_weight": None}, 0.40, (56, 116)),
    "HGB": ({"max_depth": 3, "class_weight": None}, 0.40, (40, 71)),
}
N_BOOT = 2000


def paired(y, flags, blocks, count=N_BOOT):
    n = int(blocks.max()) + 1
    weights = np.random.default_rng(train.SEED).multinomial(n, np.full(n, 1 / n), size=count)
    samples = {}
    for method, mask in flags.items():
        totals = np.zeros((n, 3), dtype=int)
        np.add.at(totals, blocks, np.column_stack((y * mask, mask, y)))
        true_positive, marked, actual = (weights @ totals).T
        samples[method] = 2 * true_positive / np.maximum(1, marked + actual)
    samples["delta"] = samples[FINAL] - samples["Rule"]
    return pd.DataFrame(samples)


def compare(model, features, labels, matrices, links, votes):
    test = features.loc[features.split == "test"]
    truth = labels.loc[test.index]
    y = truth.label.to_numpy()
    blocks = evaluate.blocks(test, truth.owner_id)
    xt, xv, x = (matrices[k] for k in ("train", "validation", "test"))
    classifiers = {}
    for name, (params, threshold, expected) in MODELS.items():
        clf = train.make_model(name, params).fit(xt, labels.loc[xt.index, "label"])
        check = train.evaluate(
            labels.loc[xv.index, "label"].to_numpy(), clf.predict_proba(xv)[:, 1], threshold
        )
        if (check["tp"], check["fp"]) != expected:
            raise ValueError(f"{name} validation differs from LR3")
        classifiers[name] = clf
    rows = []
    for run in range(1, len(SEEDS) + 1):
        rule = baseline.predict(test, 3, False).astype(bool)
        groups = pd.Series(-1, index=x.index)
        groups.loc[rule] = pd.factorize(test.loc[rule, "first_source"])[0]
        pred = version.predict_matrix(model, x, links, votes)
        flags = {"Rule": rule.to_numpy(), "LR": pred.LR.to_numpy() >= model["lr"]["threshold"]}
        for name, clf in classifiers.items():
            flags[name] = clf.predict_proba(x)[:, 1] >= MODELS[name][1]
        flags[FINAL] = pred.cluster.to_numpy() >= 0
        for name, mask in flags.items():
            metrics = baseline.metrics(y, mask)
            if name in ("Rule", FINAL):
                metrics = grouping.group_metrics(truth, groups if name == "Rule" else pred.cluster)
            rows.append(dict(run=run, method=name, **metrics))
        detail = pd.DataFrame(
            dict(
                label=y,
                group=truth.group,
                block=blocks,
                rule_cluster=groups,
                cluster=pred.cluster,
                **flags,
            ),
            index=x.index,
        )
        if run == 1:
            reference = detail
        elif not detail.equals(reference):
            raise RuntimeError("E05 repeated predictions differ")
    df = csv("e05_runs.csv", rows)
    csv("e05_predictions.csv", detail.reset_index())
    boot = paired(y, flags, blocks)
    csv("e05_bootstrap.csv", boot.rename_axis("replicate").reset_index())
    ci = boot.quantile([0.025, 0.975]).T
    ci.columns = ["low", "high"]
    csv("e05_intervals.csv", ci.rename_axis("method").reset_index())
    save(
        "e05_config.json",
        dict(
            rule=dict(k=3, include_services=False),
            classifiers=MODELS,
            lr=model["lr"]["params"],
            threshold=model["lr"]["threshold"],
            grouping=model["grouping"],
            blocks=len(np.unique(blocks)),
            seed=train.SEED,
            replicates=N_BOOT,
        ),
    )
    a = df[df.run == 1].set_index("method")
    print(
        f"E05 | {len(test)} test | {len(np.unique(blocks))} blocks | F1 {a.loc[FINAL, 'f1']:.4f} | pair {a.loc[FINAL, 'pair_f1']:.4f} | delta CI {ci.loc['delta', 'low']:.4f} .. {ci.loc['delta', 'high']:.4f}"
    )
    return pred.cluster
