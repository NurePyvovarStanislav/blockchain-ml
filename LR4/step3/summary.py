"""Compute latency *inside* each wave. Quantiles use linear interpolation."""

import json
import zipfile
from collections import Counter
import numpy as np
import pandas as pd
from oracle.decision import require
from . import OUTPUT
from .load import LEVELS, PARTS
from .scenario import PARTS as SLICES

METRICS = ["rate", "p50_ms", "p95_ms", "errors_pct", "duration_ms", *PARTS]
PUBLIC = [
    "environment_e03.json",
    "environment_e04.json",
    "e03_operations.csv",
    "e03_waves.csv",
    "e03_errors.csv",
    "e04_runs.csv",
    "e04_transactions.csv",
    "statistics.csv",
    "E03_load.png",
    "E04_scenario.png",
]


def wave(rows):
    ok = rows[rows.status == "OK"]
    n = len(rows)
    require(n > 0 and (rows.value > 0).all(), "Invalid timings")
    end = rows.value.max()
    require(len(ok) > 0, "A wave has no successful actions. See e03_operations.csv")
    require(
        np.allclose(ok[list(PARTS)].sum(axis=1), ok.value, rtol=0, atol=1e-5),
        "Overlapping E03 phases",
    )
    return dict(
        success=len(ok),
        failed=n - len(ok),
        errors_pct=100 * (1 - len(ok) / n),
        duration_ms=end,
        rate=1000 * len(ok) / end,
        p50_ms=ok.value.median(),
        p95_ms=ok.value.quantile(0.95),
        **ok[list(PARTS)].mean().to_dict(),
    )


def validate(runs, tx):
    require(
        sorted(runs.repeat) == list(range(1, 6)) and len(tx) == 360,
        "Need five full UI runs",
    )
    counts = Counter(
        propose=1,
        commitVote=32,
        revealVote=32,
        beginAnalysis=1,
        submitMarks=2,
        completeAnalysis=1,
        finalize=1,
        execute=1,
        claim=1,
    )
    for r in runs.itertuples():
        block = tx.loc[tx.repeat == r.repeat]
        require(
            Counter(block.method) == counts
            and block.tx_hash.nunique() == 72
            and (block.status == "OK").all()
            and (block.gasUsed > 0).all()
            and block[block.method == "claim"].tx_hash.item() == r.claim_tx,
            "Incomplete E04 receipts",
        )
        require(
            (
                r.raw_for,
                r.raw_against,
                r.adjusted_for,
                r.adjusted_against,
                r.marks,
                r.state,
                r.claims,
                r.claim_wei,
                r.claimable_wei,
                r.status,
            )
            == (464, 536, 452, 428, 10, "Executed", 1, 10**16, 0, "OK"),
            "Unexpected E04 result",
        )
    require(
        (runs[list(SLICES)] >= 0).all().all()
        and np.allclose(runs[list(SLICES)].sum(axis=1), runs.value)
        and np.allclose(runs.technical_s + runs.advance + runs.wait_real_s, runs.value),
        "Invalid E04 intervals",
    )


def quantiles(series):
    return dict(
        zip(
            ("min", "q1", "median", "q3", "max"),
            series.quantile([0, 0.25, 0.50, 0.75, 1]),
            strict=True,
        )
    )


def calculate():
    operations = pd.read_csv(OUTPUT / "e03_operations.csv")
    operations[operations.status != "OK"].to_csv(OUTPUT / "e03_errors.csv", index=False)
    keys = ["condition", "clients", "repeat"]
    groups = operations.groupby(keys)
    expected = {
        (m, n, r)
        for m in ["read", "write", "backlog", "cache", "lookup"]
        for n in (LEVELS if m in ("read", "write") else [200])
        for r in range(1, 6)
    }
    require(set(groups.groups) == expected, "Incomplete wave series")
    rows = []
    for (mode, n, rep), part in groups:
        require(
            sorted(part.client) == list(range(n)) and part.utc.nunique() == 1,
            "Missing client",
        )
        if mode == "write":
            require(
                part.proposal.nunique() == 1 and part.tx_hash.nunique() == n,
                "Duplicate ballot",
            )
        rows.append(dict(condition=mode, clients=n, repeat=rep, **wave(part)))
    require(
        operations[operations.condition == "write"].proposal.nunique() == 20,
        "Reused proposal",
    )
    waves = pd.DataFrame(rows)
    waves.to_csv(OUTPUT / "e03_waves.csv", index=False)
    runs = pd.read_csv(OUTPUT / "e04_runs.csv")
    validate(runs, pd.read_csv(OUTPUT / "e04_transactions.csv"))
    runs["jump_s"] = runs[["commit_jump_s", "reveal_jump_s", "timelock_jump_s"]].sum(
        axis=1
    )
    runs["all_rpc"] = runs.rpc + runs.oracle_rpc
    runs["ui_api"] = runs.ui + runs.api
    runs["wall"] = runs.value
    stats = []
    for (mode, n), data in waves.groupby(["condition", "clients"]):
        for k in METRICS:
            unit = "ops/s" if k == "rate" else "%" if k == "errors_pct" else "ms"
            stats.append(
                dict(
                    experiment="E03",
                    condition=mode,
                    clients=n,
                    metric=k,
                    unit=unit,
                    **quantiles(data[k]),
                )
            )
    for k in [
        "wall",
        "technical_s",
        "wait_real_s",
        "jump_s",
        "all_rpc",
        "ui_api",
        *SLICES,
    ]:
        stats.append(
            dict(
                experiment="E04",
                condition="UI32",
                clients=32,
                metric=k,
                unit="s",
                **quantiles(runs[k]),
            )
        )
    pd.DataFrame(stats).to_csv(OUTPUT / "statistics.csv", index=False)
    return waves, runs


def build():
    from . import charts, report

    waves, runs = calculate()
    env = [
        json.loads((OUTPUT / f"environment_{id}.json").read_text(encoding="utf-8"))
        for id in ("e03", "e04")
    ]
    require(
        all(
            env[0][key] == env[1][key]
            for key in ("os", "cpu", "python", "model_sha256", "data_sha256", "anvil")
        ),
        "Different measurement environments",
    )
    charts.plot(waves, runs)
    by_size = waves.groupby(["condition", "clients"])
    table = by_size[["rate", "p50_ms", "p95_ms"]].median()
    table["errors_pct"] = by_size.errors_pct.mean()
    print(table.round(2))
    print("E04 | 5/5 | 360 receipts | median wall", round(runs.wall.median(), 3), "s")
    archive = OUTPUT.parent / "LR4_Step3_Results.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for name in PUBLIC:
            bundle.write(OUTPUT / name, "LR4/results/step3/" + name)
    print("RESULTS | results/" + archive.name)
    report.write(OUTPUT / "LR4_Step3.docx", waves, runs, env)
    print("REPORT | results/step3/LR4_Step3.docx")
