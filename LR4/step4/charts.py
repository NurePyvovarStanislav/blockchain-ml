"""Each panel uses only the recorded runs and the predeclared LR1 targets."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import FuncFormatter, MaxNLocator

from . import FINAL, OUT

BLUE = "#235688"
TEAL = "#00786F"
GOLD = "#B85618"
SLATE = "#617789"


def number(x, _=None):
    return f"{x:g}".replace(".", ",")


def panels(titles, widths=(1, 1), height=3.15):
    fig, axes = plt.subplots(
        1, 2, figsize=(8.2, height), gridspec_kw={"width_ratios": widths}, layout="constrained"
    )
    for ax, title in zip(axes, titles):
        ax.set_title(title, fontsize=11, color="#182F43")
        ax.grid(axis="y", color="#dbe2e8")
        ax.set_axisbelow(True)
        ax.spines[["right", "top", "left"]].set_visible(False)
        ax.spines["bottom"].set_color("#bdc7d4")
        ax.tick_params(length=0, pad=4, labelsize=10)
        ax.yaxis.set_major_formatter(FuncFormatter(number))
    return fig, axes


def done(fig, n):
    fig.savefig(OUT / f"E{n:02}.png", dpi=220)
    plt.close(fig)


def draw(m, ci, b, c, d, e):
    fig, (l, r) = panels(["F1 адрес і 95 % інтервали", "Результат і поріг вимоги"], (1.34, 1))
    x = np.arange(len(m))
    l.errorbar(
        x,
        m.f1,
        yerr=[m.f1 - ci.loc[m.index, "low"], ci.loc[m.index, "high"] - m.f1],
        fmt="o",
        capsize=5,
        color=BLUE,
    )
    l.set_xticks(x, ["Правило", "LR", "RF", "HGB", "LR +\nDBSCAN"])
    l.set(xlim=(-0.6, 4.6), ylim=(0, 0.51))
    z = m.loc[FINAL]
    r.bar(range(4), [z.precision, z.recall, z.f1, z.pair_f1], color=TEAL, width=0.62)
    for i, y in enumerate([0.85, 0.70, 0.80, 0.65]):
        r.hlines(y, i - 0.37, i + 0.37, color=GOLD, lw=3)
        r.text(i, y + 0.035, f"{y:.2f}".replace(".", ","), ha="center", color=GOLD, fontsize=10)
    r.set_xticks(range(4), ["P", "R", "F1", "Парна\nF1"])
    r.set_ylim(0, 1.04)
    done(fig, 5)

    fig, (l, r) = panels(["Етапи аналізу, с", "Загальний час і межа, с"], (1.42, 1), 3.4)
    bottom = np.zeros(len(b))
    for col, label, color in zip(
        ["transform_s", "lr_s", "distance_s", "dbscan_s"],
        ["Ознаки", "LR", "Відстані", "DBSCAN"],
        [BLUE, GOLD, TEAL, "#8871A4"],
    ):
        l.bar(b.run, b[col], bottom=bottom, color=color, label=label, width=0.65)
        bottom += b[col].to_numpy()
    l.legend(ncol=2, loc="upper center", bbox_to_anchor=(0.5, -0.12), frameon=False, fontsize=9)
    r.set_yscale("log")
    r.yaxis.set_major_formatter(FuncFormatter(number))
    r.plot(b.run, b.total_s, "o-", color=BLUE)
    r.axhline(30, color=GOLD, ls="--")
    r.text(3, 34, "30 с", ha="center", color=GOLD)
    r.set_ylim(min(0.05, b.total_s.min() / 1.7), max(100, b.total_s.max() * 2))
    r.set_xlabel("Повтор, логарифмічна вісь Y", fontsize=9)
    for ax in (l, r):
        ax.set_xticks(b.run)
    done(fig, 6)

    fig, axes = panels(["F1 адрес", "Парна F1"])
    for ax, col in zip(axes, ["f1", "pair_f1"]):
        g = c.groupby("percent")[col].agg(["min", "median", "max"])
        ax.fill_between(g.index, g["min"], g["max"], color="#C6E6E1")
        ax.plot(g.index, g["max"], "o--", color=TEAL, label="Максимум")
        ax.plot(g.index, g["median"], "o-", color=BLUE, label="Медіана")
        ax.set_xticks(g.index, [str(n) + " %" for n in g.index])
        ax.yaxis.set_major_locator(MaxNLocator(5))
        ax.set_xlabel("Частка змінених голосів")
        ax.margins(y=0.22)
    done(fig, 7)

    fig, axes = panels(["F1 на validation", "F₀,₅ на validation"])
    for ax, col in zip(axes, ["f1", "f05"]):
        for _, s in d.groupby("seed"):
            ax.plot(s.addresses, s[col], ".-", color="#8FB3CB", alpha=0.78, lw=1.35)
        g = d.groupby("percent").median()
        ax.plot(g.addresses, g[col], "o-", color=TEAL, lw=2.6)
        ax.set_xticks([700, 1400, 2100, 2800, 3600])
        ax.set_xlabel("Кількість адрес у train")
    done(fig, 8)

    fig, axes = panels(["Хибні позначки, FP", "Повнота, %"], height=2.65)
    v = e.groupby("version").median(numeric_only=True)
    for ax, values, places in zip(axes, [v.fp, 100 * v.recall], [0, 2]):
        bars = ax.bar(["v1 (C = 10)", "v2 (C = 1)"], values, color=[BLUE, TEAL], width=0.57)
        ax.bar_label(
            bars, labels=[f"{x:.{places}f}".replace(".", ",") for x in values], padding=3, fontsize=11
        )
        ax.set_ylim(0, max(values) * 1.26)
    done(fig, 9)
