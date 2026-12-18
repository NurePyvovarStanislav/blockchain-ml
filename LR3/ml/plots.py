"""Step 4. Rebuild the eight report figures from saved predictions and diagnostics."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.ticker import FuncFormatter
from sklearn.metrics import precision_recall_curve, roc_curve

BLUE, RED, GREEN, INK = "#165C87", "#B74721", "#087A6A", "#1D3447"
COLORS = {"LR": BLUE, "RF": RED, "HGB": GREEN}
FINAL = "LR+DBSCAN"


def num(x, n=3):
    return f"{x:.{n}f}".replace(".", ",")


def chart(horizontal=False):
    fig, ax = plt.subplots(figsize=(8, 3.55), layout="constrained")
    ax.set_axisbelow(True)
    ax.grid(axis="x" if horizontal else "y", color="#DCE5EB", linewidth=.8)
    for edge in ("top", "right"):
        ax.spines[edge].set_visible(False)
    fmt = FuncFormatter(lambda x, _: f"{x:g}".replace(".", ","))
    ax.xaxis.set_major_formatter(fmt)
    if not horizontal:
        ax.yaxis.set_major_formatter(fmt)
    return fig, ax


def render(output):
    dest = output / "figures"
    dest.mkdir(exist_ok=True)
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11, "axes.edgecolor": "#8DA4B3",
                         "text.color": INK, "axes.labelcolor": INK, "legend.frameon": False,
                         "xtick.color": INK, "ytick.color": INK, "lines.linewidth": 2})

    def read(name):
        return pd.read_csv(output / (name + ".csv"))

    def save(figure, name):
        figure.savefig(dest / (name + ".png"), dpi=210, facecolor="white")
        plt.close(figure)

    results = json.loads((output / "results.json").read_text(encoding="utf-8"))
    m = results["metrics"]
    data = read("predictions")
    learn = read("learning")
    fig, ax = chart()
    for key, color, marker in [("train", RED, "s"), ("validation", BLUE, "o")]:
        ax.plot(learn.rows, learn[key], marker=marker, color=color, label=key)
    ax.set(xticks=learn.rows, xlabel="Кількість навчальних адрес", ylabel="F₀,₅ логістичної регресії",
           ylim=(0, max(learn.train.max(), learn.validation.max()) + .08))
    ax.legend(ncol=2, loc="lower right")
    save(fig, "01_learning")

    fig, ax = chart()
    intervals = read("intervals").query("metric == 'f1'").set_index("method")
    names = list(m)
    f = np.array([m[name]["f1"] for name in names])
    yerr = np.array([f - intervals.loc[names, "low"], intervals.loc[names, "high"] - f])
    bars = ax.bar(range(len(f)), f, yerr=yerr, capsize=6, width=.6,
                  color=["#677F90", BLUE, RED, GREEN, "#343961"], ecolor=INK)
    for bar, y in zip(bars, f):
        ax.text(bar.get_x()+.3, 0.036, num(y, 4), ha="center", va="center",
                color="white", weight="bold")
    ax.set_xticks(range(len(f)), ["Правило", "LR", "RF", "HGB", "LR + DBSCAN"])
    ax.set(ylabel="F1 адрес, 95 % ДІ", ylim=(0, max(.52, intervals.high.max() + .04)))
    save(fig, "02_comparison")

    for roc in [True, False]:
        fig, ax = chart()
        if roc:
            ax.plot([0, 1], [0, 1], "--", color="#81909A", lw=1.2)
        else:
            ax.axhline(data.label.mean(), ls="--", color="#81909A", lw=1.2)
        for key, color in COLORS.items():
            if roc:
                x, y, _ = roc_curve(data.label, data[key])
                label = key + "   AUC " + num(m[key]["roc_auc"], 4)
            else:
                y, x, _ = precision_recall_curve(data.label, data[key])
                label = key + "   AP " + num(m[key]["ap"], 4)
            ax.plot(x, y, color=color, label=label, lw=1.75)
            point = m[key]
            xx = point["fp"] / (point["fp"] + point["tn"]) if roc else point["recall"]
            ax.scatter(xx, point["recall"] if roc else point["precision"], c=color,
                       s=58, zorder=5, edgecolors="white")
        ax.set(xlim=(0, 1), ylim=(0, 1.02), xlabel="Частка хибних спрацьовувань" if roc else "Recall",
               ylabel="Recall" if roc else "Precision")
        ax.legend(loc="lower right" if roc else "upper right", fontsize=10)
        save(fig, "03_roc" if roc else "04_pr")

    fig, axes = plt.subplots(1, 2, figsize=(8, 3.25), layout="constrained")
    for ax, key in zip(axes, ["LR", FINAL]):
        ax.set_title(key.replace("+", " + "), weight="bold", size=11)
        for i, keys in enumerate([["tn", "fp"], ["fn", "tp"]]):
            for j, field in enumerate(keys):
                ax.add_patch(plt.Rectangle((j-.5, i-.5), 1, 1, facecolor="#DAEBF4" if i == j
                                           else "#F9DED2", edgecolor="white", linewidth=3))
                ax.text(j, i, f"{field.upper()}   {m[key][field]}", ha="center", va="center",
                        color=BLUE if i == j else "#933207", weight="bold", size=13)
        ax.set(xticks=[0, 1], yticks=[0, 1], xticklabels=["Незалежна", "Sybil"],
               yticklabels=["Незалежна", "Sybil"], xlim=(-.5, 1.5), ylim=(1.5, -.5), xlabel="Прогноз")
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0)
    axes[0].set_ylabel("Справжній клас")
    save(fig, "05_confusion")

    imp = read("importance").head(7).iloc[::-1]
    fig, ax = chart(True)
    bars = ax.barh(imp.feature, imp.drop_ap, xerr=imp["std"], capsize=3, color=BLUE, ecolor=INK)
    ax.bar_label(bars, [num(t, 4) for t in imp.drop_ap], padding=6, size=10)
    ax.set(xlabel="Середнє зниження AP на validation", xlim=(0, (imp.drop_ap+imp["std"]).max()*1.24))
    save(fig, "06_importance")

    errors = read("errors")
    sub = errors.loc[errors.method == FINAL].set_index("source").loc[
        ["shared", "single", "service", "unknown"]]
    fig, ax = chart(True)
    names = ["Спільне неслужбове", "Одиничне неслужбове", "Службове", "Невідоме"]
    for values, left, color, label in [(sub.tp, np.zeros(4), BLUE, "Виявлено"),
                                        (sub.fn, sub.tp, RED, "Пропущено")]:
        bars = ax.barh(names, values, left=left, color=color, label=label, height=.63)
        ax.bar_label(bars, [str(v) if v else "" for v in values], label_type="center",
                     color="white", weight="bold")
    ax.invert_yaxis()
    ax.set(xlabel="Кількість адрес Sybil за першим джерелом")
    ax.legend(loc="lower right")
    save(fig, "07_missed")

    clusters = read("clusters")
    fig, ax = chart()
    x = np.arange(len(clusters))
    for v, bottom, color, title in [(clusters.sybil, np.zeros(len(x)), BLUE, "Sybil"),
                                    (clusters.addresses-clusters.sybil, clusters.sybil, RED, "Незалежні")]:
        bars = ax.bar(x, v, bottom=bottom, label=title, color=color, width=.64)
        ax.bar_label(bars, [str(t) if t else "" for t in v], label_type="center", color="white", weight="bold")
    ax.set_xticks(x, [str(k) for k in clusters.cluster])
    ax.set(xlabel="Номер групи DBSCAN", ylabel="Кількість адрес", ylim=(0, max(clusters.addresses)*1.12))
    ax.legend(loc="upper right")
    save(fig, "08_false_groups")


if __name__ == "__main__":
    render(Path(__file__).resolve().parents[1] / "runtime" / "step4")
