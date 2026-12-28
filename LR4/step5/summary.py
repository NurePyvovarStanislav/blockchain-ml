"""Recompute rates inside waves and paired deltas before aggregating the five repeats."""

import json
from collections import Counter
from itertools import product
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import pandas as pd
from oracle.decision import require

from step3.load import LEVELS
from step3.summary import quantiles

from . import OUT, REPEATS, SYSTEMS, order
from .__main__ import RAW, digest

PUBLIC = (
    [n for files in RAW.values() for n in files]
    + [f"environment_{k}.json" for k in RAW]
    + ["pairs.csv", "waves.csv", "errors.csv", "statistics.csv", "E10_time.png", "E10_load.png"]
)
KEYS = ["condition", "clients", "repeat", "system"]


def check_series():
    meta = []
    for section, files in RAW.items():
        env = json.loads((OUT / f"environment_{section}.json").read_bytes())
        require(
            env["status"] == "OK" and env["sha256_lf"] == {n: digest(OUT / n) for n in files},
            f"Incomplete or changed {section} files. Restore the results or repeat this series.",
        )
        meta.append(env)
    for field in (
        "cpu",
        "logical_cpus",
        "os",
        "python",
        "model_sha256",
        "code_sha256",
        "data_sha256",
        "anvil",
        "forge",
        "sqlite",
        "versions",
    ):
        require(meta[0][field] == meta[1][field], f"Different environments: {field}")
    return meta[0]


def paired(runs, transactions, receipts):
    expected = set(product(REPEATS, SYSTEMS))
    require(
        len(runs) == 10 and set(zip(runs["repeat"], runs.system)) == expected, "Missing or repeated run"
    )
    require(len(transactions) == 360 and len(receipts) == 340, "Incomplete receipts")
    metrics = {
        "raw_for": 464,
        "raw_against": 536,
        "adjusted_for": 452,
        "adjusted_against": 428,
        "marks": 10,
        "quorum": 200,
        "claim_wei": 10**16,
        "claims": 1,
        "claimable_wei": 0,
        "state": "Executed",
        "status": "OK",
        "wait_real_s": 0,
    }
    for key, value in metrics.items():
        require(runs[key].eq(value).all(), f"Unexpected {key}")
    for name in ["input_sha256", "flags_sha256"]:
        require(runs[name].notna().all() and runs[name].nunique() == 1, f"Different {name}")
    require(
        np.allclose(runs.value, runs.technical_s + runs.advance_s, rtol=0, atol=1e-7)
        and (
            runs[["technical_s", "advance_s", "commit_jump_s", "reveal_jump_s", "timelock_jump_s"]] > 0
        )
        .all()
        .all(),
        "Invalid timing",
    )
    counts = Counter(propose=1, commitVote=32, revealVote=32, finalize=1, execute=1, claim=1)
    oracle = Counter(beginAnalysis=1, submitMarks=2, completeAnalysis=1)
    for r in runs.itertuples():
        require(r.position == order(r.repeat).index(r.system) + 1, "Wrong order")
        if r.system == "Anvil":
            t = transactions[transactions["repeat"] == r.repeat]
            require(
                Counter(t.method) == counts + oracle
                and t.tx_hash.nunique() == r.transactions == 72
                and t.gasUsed.sum() == r.gas
                and t.gasUsed.gt(0).all(),
                "Invalid Anvil receipts",
            )
        else:
            t = receipts[receipts["repeat"] == r.repeat]
            require(
                Counter(t.method) == counts
                and t.record.nunique() == 68
                and r.gas == r.transactions == 0,
                "Invalid SQL records",
            )
        require(t.status.eq("OK").all(), "Failed operation")
    wall = runs.pivot(index="repeat", columns="system", values="value")
    tech = runs.pivot(index="repeat", columns="system", values="technical_s")
    return pd.DataFrame(
        dict(
            first=[order(i)[0] for i in REPEATS],
            anvil_s=wall.Anvil,
            sqlite_s=wall.SQLite,
            delta_s=wall.Anvil - wall.SQLite,
            technical_delta_s=tech.Anvil - tech.SQLite,
            ratio=wall.Anvil / wall.SQLite,
        )
    ).reset_index()


def wave(part):
    require(np.isfinite(part.value).all() and part.value.gt(0).all(), "Invalid latency")
    good = part[part.status == "OK"]
    n = len(part)
    end = part.value.max()
    return dict(
        success=len(good),
        failed=n - len(good),
        errors_pct=100 * (n - len(good)) / n,
        duration_ms=end,
        rate=1000 * len(good) / end,
        p50_ms=good.value.median(),
        p95_ms=good.value.quantile(0.95),
    )


def aggregate(ops):
    grouped = ops.groupby(KEYS)
    require(
        set(grouped.groups) == set(product(["read", "write"], LEVELS, REPEATS, SYSTEMS)), "Missing wave"
    )
    require(
        ops.status.isin(["OK", "ERROR"]).all() and ops.input_sha256.notna().all(),
        "Incomplete operations",
    )
    rows = []
    for (mode, n, rep, system), part in grouped:
        require(
            sorted(part.client) == list(range(n))
            and part.utc.nunique() == part.proposal.nunique() == 1
            and part.position.eq(order(rep).index(system) + 1).all(),
            "Invalid clients or order",
        )
        if mode == "write":
            ok = part[part.status == "OK"]
            key = "tx_hash" if system == "Anvil" else "record"
            require(ok[key].nunique() == len(ok), "Missing or repeated confirmation")
        rows.append(dict(condition=mode, clients=n, repeat=rep, system=system, **wave(part)))
    require(ops.loc[ops.condition == "write", "proposal"].nunique() == 20, "Reused proposal")
    for col in ["proposal", "input_sha256"]:
        require(ops.groupby(KEYS[:-1])[col].nunique().eq(1).all(), "Different inputs in pair")
    return pd.DataFrame(rows)


def statistics(runs, pairs, waves):
    result = []

    def add(condition, system, n, frame, metrics):
        for col in metrics:
            values = frame[col].dropna()
            require(len(values) == 5, f"No successful clients for {condition} {system} {n}")
            result.append(
                dict(
                    condition=condition,
                    system=system,
                    clients=n,
                    metric=col,
                    n=len(values),
                    **quantiles(values),
                )
            )

    for system, g in runs.groupby("system"):
        add(
            "scenario",
            system,
            32,
            g,
            [
                "value",
                "technical_s",
                "advance_s",
                "wait_real_s",
                "commit_jump_s",
                "reveal_jump_s",
                "timelock_jump_s",
                "ml_s",
                "gas",
            ],
        )
    add("paired", "Anvil-SQLite", 32, pairs, ["delta_s", "technical_delta_s", "ratio"])
    for (mode, n, system), g in waves.groupby(["condition", "clients", "system"]):
        add(mode, system, n, g, ["rate", "p50_ms", "p95_ms", "duration_ms", "errors_pct"])
    return pd.DataFrame(result)


def build():
    from . import charts, report

    env = check_series()
    runs, tx, sql, ops = [
        pd.read_csv(OUT / n, float_precision="round_trip") for n in RAW["scenario"] + RAW["load"]
    ]
    errors = ops[ops.status != "OK"]
    errors.to_csv(OUT / "errors.csv", index=False)
    pairs = paired(runs, tx, sql)
    waves = aggregate(ops)
    pairs.to_csv(OUT / "pairs.csv", index=False)
    waves.to_csv(OUT / "waves.csv", index=False)
    statistics(runs, pairs, waves).to_csv(OUT / "statistics.csv", index=False)
    charts.draw(pairs, waves)
    report.write(OUT / "LR4_Step5.docx", runs, pairs, waves, env, Counter(errors.error))
    dest = OUT.parent / "LR4_Step5_Results.zip"
    with ZipFile(dest, "w", ZIP_DEFLATED) as archive:
        for file in PUBLIC:
            archive.write(OUT / file, "LR4/results/step5/" + file)
    print(
        f"E10 | Anvil {pairs.anvil_s.median():.3f} s | SQLite {pairs.sqlite_s.median():.3f} s | median paired delta {pairs.delta_s.median():+.3f} s"
    )
    print(f"E10 | {len(waves)} waves | {len(ops)} attempts | {len(errors)} errors")
    print(f"STEP 5 OK | results/step5/LR4_Step5.docx | results/{dest.name}")
