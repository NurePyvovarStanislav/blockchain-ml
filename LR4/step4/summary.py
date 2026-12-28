"""Rebuild the figures and report from saved measurements. No RPC here."""

import json
from zipfile import ZIP_DEFLATED, ZipFile

import pandas as pd

from . import FINAL, OUT, ROOT, SEEDS
from .common import csv, sha

RAW = [f"e0{i}_runs.csv" for i in range(5, 10)] + [
    "e05_predictions.csv",
    "e05_bootstrap.csv",
    "e05_intervals.csv",
    "e05_config.json",
    "e06_profiles.csv",
    "e07_ranks.csv",
    "e08_first_percent.csv",
    "e09_registry.json",
    "e09_groups.csv",
    "lr-dbscan-v1.json",
    "lr-dbscan-v2.json",
    "e09_input.json",
]
FIGURES = [f"E0{i}.png" for i in range(5, 10)]
PUBLIC = [*RAW, "environment.json", "statistics.csv", "nfr_step4.csv", *FIGURES]


def fingerprints():
    return {
        n: sha(
            (OUT / n).read_bytes().replace(b"\r\n", b"\n")
            if n.endswith(".csv") or n in ("e09_registry.json", "e05_config.json")
            else (OUT / n).read_bytes()
        )
        for n in RAW
    }


def read(name):
    return json.loads((OUT / name).read_bytes())


def validate(a, b, c, d, e, reg):
    for df, key, col, values in [
        (a, "method", "run", ["Rule", "LR", "RF", "HGB", FINAL]),
        (c, "percent", "seed", [0, 10, 20, 30]),
        (d, "percent", "seed", [20, 40, 60, 80, 100]),
        (e, "version", "run", ["lr-dbscan-v1", "lr-dbscan-v2"]),
    ]:
        expected = list(SEEDS if col == "seed" else range(1, 6))
        if set(df[key]) != set(values) or any(sorted(g[col]) != expected for _, g in df.groupby(key)):
            raise ValueError(f"Missing or duplicate repeats in {key}")
    if sorted(b.run) != list(range(1, 6)) or not b.profiles.eq(5000).all() or not b.total_s.gt(0).all():
        raise ValueError("Expected five E06 measurements")
    if (
        not c[c.percent == 0].changed_marks.eq(0).all()
        or not d[d.percent == 100].addresses.eq(3600).all()
    ):
        raise ValueError("Inconsistent control")
    if (
        not e.input_hash.eq(reg["input_sha256"]).all()
        or sha((OUT / "e09_input.json").read_bytes()) != reg["input_sha256"]
    ):
        raise ValueError("Inconsistent input hash")
    for name, g in e.groupby("version"):
        digest = sha((OUT / (name + ".json")).read_bytes())
        if not g.model_hash.eq(digest).all() or reg["model_hashes"][name] != digest:
            raise ValueError("Inconsistent model hash")
    if not (a[a.method == FINAL].f1.eq(e[e.C == 10].f1.iloc[0])).all():
        raise ValueError("Inconsistent v1 replay")


def requirements(m, seconds):
    def fmt(x, n=4):
        return f"{x:.{n}f}".replace(".", ",")

    return {
        "NFR-01": (
            f"F1 {fmt(m.f1)}, Precision {fmt(m.precision)}, Recall {fmt(m.recall)}",
            m.f1 >= 0.80 and m.precision >= 0.85 and m.recall >= 0.70,
            f"LR + DBSCAN на test. Виявлено {int(m.tp)} із {int(m.tp + m.fn)} Sybil-адрес.",
        ),
        "NFR-02": (
            f"Парна F1 {fmt(m.pair_f1)}",
            m.pair_f1 >= 0.65,
            f"Правильно визначено {int(m.correct_pairs)} з {int(m.true_pairs)} еталонних пар.",
        ),
        "NFR-03": (
            f"Медіана {fmt(seconds, 6)} с",
            seconds <= 30,
            "5 вимірів для 5 000 профілів на CPU після прогріву. Без навчання та RPC.",
        ),
    }


def fill_nfr(original, checks):
    out = original.copy()
    for k, (value, passed, note) in checks.items():
        mask = out.iloc[:, 0] == k
        if mask.sum() != 1:
            raise ValueError(f"Missing or duplicate {k}")
        out.loc[mask, ["Фактичне значення", "Виконано", "Пояснення"]] = [
            value,
            "Так" if passed else "Ні",
            note,
        ]
    return out


def statistics(a, b, c, d, e):
    rows = []

    def add(ex, level, series, metric):
        rows.append(
            dict(
                experiment=ex,
                variant=level,
                metric=metric,
                n=len(series),
                minimum=series.min(),
                median=series.median(),
                maximum=series.max(),
            )
        )

    for ex, df, key, cols in [
        ("E05", a, "method", ["precision", "recall", "f1", "pair_f1"]),
        ("E07", c, "percent", ["f1", "pair_f1", "drop"]),
        ("E08", d, "percent", ["addresses", "f1", "f05"]),
        ("E09", e, "version", ["fp", "recall", "f1", "pair_f1"]),
    ]:
        for level, g in df.groupby(key):
            for col in cols:
                if g[col].notna().any():
                    add(ex, level, g[col], col)
    for col in b.filter(regex="_s$"):
        add("E06", "5000", b[col], col)
    f = d.pivot(index="seed", columns="percent", values="f1")
    for level in (20, 80):
        add("E08", f"100-{level}", f[100] - f[level], "delta_f1")
    csv("statistics.csv", rows)


def build(update=False):
    from . import charts, report

    env = read("environment.json")
    if fingerprints() != env["data_sha256"]:
        raise ValueError("Results changed or incomplete. Restore the ZIP or run python -m step4 local")
    reg = read("e09_registry.json")
    frames = [pd.read_csv(OUT / n) for n in RAW[:5]]
    validate(*frames, reg)
    statistics(*frames)
    a, b, c, d, e = frames
    m = a[a.run == 1].set_index("method")
    ci = pd.read_csv(OUT / "e05_intervals.csv", index_col="method")
    checks = requirements(m.loc[FINAL], b.total_s.median())
    nfr = ROOT / "nfr.csv"
    original = pd.read_csv(nfr, dtype=str, keep_default_na=False)
    filled = fill_nfr(original, checks)
    csv("nfr_step4.csv", filled[filled.iloc[:, 0].isin(checks)])
    charts.draw(m, ci, b, c, d, e)
    path = OUT / "LR4_Step4.docx"
    report.write(path, m, ci, b, c, d, e, env, reg, read("e05_config.json"), checks)
    target = OUT.parent / "LR4_Step4_Results.zip"
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        for name in PUBLIC:
            archive.write(OUT / name, arcname="LR4/results/step4/" + name)
    if update:
        line = "\r\n" if b"\r\n" in nfr.read_bytes() else "\n"
        temp = nfr.with_suffix(".step4.tmp")
        filled.to_csv(temp, index=False, encoding="utf-8-sig", lineterminator=line)
        temp.replace(nfr)
    for name, (_, met, _) in checks.items():
        print(name, "MET" if met else "NOT MET")
    print(f"STEP 4 OK | results/step4/{path.name} | results/{target.name}")
