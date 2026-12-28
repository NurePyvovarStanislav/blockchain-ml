"""Reproduce table 23 and figure 2.20 from frozen E05 predictions and published scores."""

import csv
from math import isclose
from pathlib import Path

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "results" / "step4"
OUT = HERE.parent / "results" / "step7"


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def local_rows():
    data = read(SRC / "e05_predictions.csv")
    runs = read(SRC / "e05_runs.csv")
    n = len(data)
    positives = sum(int(d["label"]) for d in data)
    if len({d["address"] for d in data}) != n or not 0 < positives < n:
        raise ValueError("Check E05 addresses and labels")
    for method in ("Rule", "LR", "RF", "HGB", "LR+DBSCAN"):
        flagged = [d for d in data if d[method] == "True"]
        tp = sum(int(d["label"]) for d in flagged)
        fp, fn = len(flagged) - tp, positives - tp
        scores = dict(
            precision=tp / len(flagged), recall=tp / positives, f1=2 * tp / (len(flagged) + positives)
        )
        rows = [r for r in runs if r["method"] == method]
        if sorted(r["run"] for r in rows) != list("12345"):
            raise ValueError(f"Incomplete E05: {method}")
        for row in rows:
            counts = tuple(int(row[k]) for k in ("tp", "fp", "fn", "tn"))
            if counts != (tp, fp, fn, n - positives - fp) or any(
                not isclose(float(row[k]), v, abs_tol=1e-12) for k, v in scores.items()
            ):
                raise ValueError(f"E05 mismatch: {method}, run {row['run']}")
        yield dict(
            source="E05",
            dataset="E05",
            scope="synthetic test",
            method=method,
            sybil=positives,
            total=n,
            **scores,
            location="step4/e05_runs.csv",
            url="",
        )


def reference(p):
    # F1 if every address is flagged, for an assumed positive share p.
    return 2 * p / (1 + p)


def chart(shares):
    fig = Figure(figsize=(8.6, 3.45), layout="constrained")
    FigureCanvasAgg(fig)
    ax = fig.subplots()
    x = list(range(101))
    ax.plot(x, [reference(i / 100) for i in x], color="#315c87", lw=2.4)
    ax.set(xlim=(0, 100), ylim=(0, 1.07), xlabel="Частка Sybil-адрес, %", ylabel="F1 для адрес")
    ax.set_xticks(range(0, 101, 10))
    ax.set_yticks([i / 5 for i in range(6)], ["0", "0,2", "0,4", "0,6", "0,8", "1,0"])
    ax.set_axisbelow(True)
    ax.grid(color="#dce4e8", lw=0.7)
    ax.spines[["right", "top"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color("#9eabb3")
    ax.tick_params(labelsize=10, colors="#2b4052", length=3)
    ax.xaxis.label.set_size(11)
    ax.yaxis.label.set_size(11)
    offsets = {"BAB": (-5, 34), "E05": (57, -18), "Hop Airdrop": (-35, 30), "ZKsync": (-10, -41)}
    for name, p in shares.items():
        point = 100 * p, reference(p)
        ink = "#09695c" if name == "E05" else "#243f59"
        ax.scatter(*point, s=62, color=ink, edgecolors="white", zorder=4)
        value = f"{point[1]:.4f}".replace(".", ",")
        ax.annotate(
            f"{name} · {value}",
            xy=point,
            xytext=offsets[name],
            textcoords="offset points",
            color=ink,
            ha="center",
            va="center",
            fontsize=10.5,
            fontweight="bold",
            arrowprops=dict(arrowstyle="-", color=ink, shrinkB=5, lw=1),
            bbox=dict(fc="white", ec="none", pad=1.3),
        )
    fig.savefig(OUT / "class_balance.png", dpi=220, facecolor="white")


def main():
    rows = [*local_rows(), *read(HERE / "publications.csv")]
    shares = {}
    for row in rows:
        p = int(row["sybil"]) / int(row["total"])
        if not 0 < p < 1 or shares.setdefault(row["dataset"], p) != p:
            raise ValueError("Inconsistent dataset balance")
        row.update(share=f"{p:.8f}", all_positive_f1=f"{reference(p):.8f}")
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "comparison.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    chart(shares)
    print("E05 OK | all five runs match the saved predictions")
    print("STEP 7 OK | results/step7/comparison.csv | results/step7/class_balance.png")


if __name__ == "__main__":
    main()
