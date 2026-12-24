"""Validation, descriptive statistics, figures and public evidence package."""

import csv
import json
import statistics as st
from collections import Counter
from math import isfinite
from zipfile import ZIP_DEFLATED, ZipFile

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter, MaxNLocator
from offchain.oracle import require

from . import METHODS, POLL, PUBLIC, REPS, ROOT, SIZES, VOTERS, report
from .common import csv_file

LIMITS = {"Anvil": 2, "Sepolia": 30}
COLORS = ["#175687", "#007570", "#954910"]


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def stats(values):
    q1, med, q3 = st.quantiles(values, n=4, method="inclusive")
    return dict(n=len(values), minimum=min(values), q1=q1, median=med, q3=q3, maximum=max(values))


def times(network, rows, completed=None):
    groups = {m: [] for m in METHODS.values()}
    seen = set()
    hashes = set()
    for r in rows:
        op = r["label"].split(".", 1)[1]
        pid = str(r["proposal"])
        key = (pid, op)
        require(
            r["network"] == network
            and r["label"] == f"p{pid}.{op}"
            and METHODS.get(op) == r["method"]
            and r["role"] == ("admin" if op in ("finalize", "execute") else "alice")
            and float(r["pollSeconds"]) == POLL
            and key not in seen
            and r["hash"] not in hashes,
            "Inconsistent or duplicate E01 observation",
        )
        seen.add(key)
        hashes.add(r["hash"])
        if r["status"] == "ok" and (completed is None or pid in completed):
            value = float(r["seconds"])
            require(isfinite(value) and value > 0 and int(r["gasUsed"]) > 0, "Invalid timing or receipt")
            groups[r["method"]].append(value)
    require(min(map(len, groups.values())) >= REPS, f"{network} timings incomplete")
    if completed is not None:
        require(
            len(completed) == REPS and all(len(v) == REPS for v in groups.values()),
            f"{network} needs five complete proposals with five measurements each",
        )
    return groups


def gas_values(rows):
    groups = {(m, n, k): [] for m in ("submitMarks", "finalize") for n in VOTERS for k in SIZES}
    expected = Counter((*key, i) for key in groups for i in range(1, REPS + 1))
    actual = Counter((r["method"], int(r["voters"]), int(r["batch"]), int(r["repeat"])) for r in rows)
    require(expected == actual, "Missing or duplicate E02 observation")
    for r in rows:
        n, k = int(r["voters"]), int(r["batch"])
        require(
            r["status"] == "ok"
            and r["network"] == "Anvil"
            and int(r["gasUsed"]) > 0
            and r["outcome"] == ("Queued" if k == 30 else "Rejected"),
            "Invalid gas receipt",
        )
        groups[r["method"], n, k].append(int(r["gasUsed"]))
    return groups


def result(groups, gas):
    rows = []
    for network, by_method in groups.items():
        for method, values in by_method.items():
            rows.append(
                dict(
                    experiment="E01",
                    network=network,
                    method=method,
                    voters=3,
                    batch=2,
                    unit="s",
                    **stats(values),
                )
            )
    for (m, n, k), values in gas.items():
        rows.append(
            dict(experiment="E02", network="Anvil", method=m, voters=n, batch=k, unit="gas", **stats(values))
        )
    csv_file(PUBLIC / "statistics.csv", rows)
    high = {net: max(st.median(v) for v in g.values()) for net, g in groups.items()}
    max_batch = max(max(gas["submitMarks", n, 30]) for n in VOTERS)
    max_final = max(max(gas["finalize", n, k]) for n in VOTERS for k in SIZES)
    ok = all(high[n] <= LIMITS[n] for n in high)
    full = "Sepolia" in groups
    gas_ok = max_batch <= 3_000_000 and max_final <= 200_000
    print("E01 | highest medians (s)", {k: round(v, 6) for k, v in high.items()})
    print(
        f"E02 | submitMarks(30) max {max_batch} | finalize max {max_final} | NFR-05 {'PASS' if gas_ok else 'FAIL'}"
    )
    print("NFR-04", ("PASS" if ok else "FAIL") if full else "PENDING | Sepolia required")
    text = " / ".join(f"{net} {v:.6f} с" for net, v in high.items()).replace(".", ",")
    registry = read(ROOT / "nfr.csv")
    relevant = []
    for r in registry:
        code = r["Вимога ЛР 1"]
        if code == "NFR-04":
            r.update(
                {
                    "Фактичне значення": "Найбільша медіана за методами – " + text,
                    "Виконано": ("Так" if ok else "Ні") if full else "Частково перевірено",
                    "Пояснення": "Кожен метод оцінено окремо." if full else "Бракує серії Sepolia.",
                }
            )
        elif code == "NFR-05":
            r.update(
                {
                    "Фактичне значення": f"Максимуми для submitMarks(30) і finalize – {max_batch} і {max_final} gas",
                    "Виконано": "Так" if gas_ok else "Ні",
                    "Пояснення": "9 комбінацій по 5 повторів в Anvil.",
                }
            )
        else:
            continue
        relevant.append(r)
    require(len(relevant) == 2, "Check nfr.csv")
    csv_file(PUBLIC / "nfr_step2.csv", relevant)
    if full:
        csv_file(ROOT / "nfr.csv", registry)
    return rows


def axes(ax):
    ax.spines[["right", "top", "left"]].set_visible(False)
    ax.spines["bottom"].set_color("#91A3AD")
    ax.tick_params(length=0, pad=6)
    ax.grid(axis="y", color="#D9E1E5", linewidth=0.65)
    ax.set_axisbelow(True)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}".replace(".", ",")))


def charts(groups, gas):
    for i, (net, g) in enumerate(groups.items()):
        fig, ax = plt.subplots(figsize=(7.0, 2.7), layout="constrained")
        axes(ax)
        color = COLORS[i]
        scale = 1000 if net == "Anvil" else 1
        points = [[x * scale for x in v] for v in g.values()]
        ax.boxplot(
            points,
            tick_labels=list(g),
            widths=0.46,
            whis=(0, 100),
            patch_artist=True,
            showfliers=False,
            boxprops=dict(facecolor=color + "22", edgecolor=color),
            medianprops=dict(linewidth=2, color=color),
            capprops=dict(color=color),
            whiskerprops=dict(color=color),
        )
        for j, v in enumerate(points, 1):
            ax.scatter(
                [j + 0.24 * (l / (len(v) - 1) - 0.5) for l in range(len(v))],
                v,
                s=20,
                color=color,
                edgecolor="white",
                linewidth=0.55,
                zorder=4,
            )
        ax.set_ylabel("Час підтвердження, " + ("мс" if scale == 1000 else "с"))
        ax.set_xlabel("Операція")
        if max(map(max, points)) > 30 * min(map(min, points)):
            ax.set_yscale("log")
            ax.set_ylabel("Час, " + ("мс" if scale == 1000 else "с") + " (лог. шкала)")
        else:
            ax.set_ylim(bottom=0)
        ax.tick_params(axis="x", labelsize=10)
        fig.savefig(PUBLIC / f"E01_{net}.png", dpi=240)
        plt.close(fig)
    fig, axs = plt.subplots(1, 3, figsize=(7.05, 2.75), layout="constrained", sharey=True)
    for ax, n, color in zip(axs, VOTERS, COLORS):
        axes(ax)
        values = [st.median(gas["submitMarks", n, k]) / 1000 for k in SIZES]
        ax.plot(SIZES, values, marker="o", lw=2, color=color)
        ax.set_title(f"{n} голоси", color=color, fontsize=12, pad=9)
        ax.set_xticks(SIZES)
        ax.set_xlim(-2, 34)
        ax.set_ylim(0, max(1200, 1.17 * max(values)))
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5))
        for k, y in zip(SIZES, values):
            ax.annotate(
                f"{y:.1f}".replace(".", ","),
                (k, y),
                xytext=({1: 0, 10: -10, 30: -6}[k], 14 if k == 1 else 9),
                ha="center",
                textcoords="offset points",
                size=9,
                color=color,
            )
    axs[0].set_ylabel("Медіана, тис. gas")
    fig.supxlabel("Кількість позначок в одному виклику submitMarks", fontsize=10)
    fig.savefig(PUBLIC / "E02_gas.png", dpi=240)
    plt.close(fig)


def run():
    groups = {}
    info = {}
    files = ["E02_gas.csv", "E02_gas.png", "statistics.csv", "nfr_step2.csv"]
    for network in LIMITS:
        env = PUBLIC / f"environment_{network}.json"
        if network == "Sepolia" and not env.exists():
            continue
        data = json.loads(env.read_bytes())
        if network == "Sepolia" and sum(r["status"] == "done" for r in data.get("rounds", [])) < REPS:
            print("Sepolia unfinished. Only the complete local series will be reported.")
            continue
        stem = f"E01_{network}"
        observations = read(PUBLIC / f"{stem}_confirmation.csv")
        completed = {str(r["id"]) for r in data["rounds"] if r["status"] == "done"}
        groups[network] = times(network, observations, completed)
        data["errors"] = len(read(PUBLIC / f"{stem}_errors.csv"))
        data["excluded"] = len(observations) - sum(map(len, groups[network].values()))
        info[network] = data
        files.extend(
            [
                env.name,
                stem + ".png",
                *(stem + "_" + part + ".csv" for part in ("confirmation", "auxiliary", "errors")),
            ]
        )
    gas = gas_values(read(PUBLIC / "E02_gas.csv"))
    result(groups, gas)
    charts(groups, gas)
    suffix = "" if "Sepolia" in groups else "_Local"
    doc = "LR4_Step2" + suffix + ".docx"
    report.write(PUBLIC / doc, groups, gas, info, stats)
    package = PUBLIC.parent / ("LR4_Step2" + suffix + "_Results.zip")
    with ZipFile(package, "w", ZIP_DEFLATED) as z:
        for name in (*files, doc):
            z.write(PUBLIC / name, name)
    print("REPORT |", doc)
    print("PUBLIC RESULTS |", package.relative_to(ROOT))
