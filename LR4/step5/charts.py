"""Two figures for E10, built exclusively from the validated repeat-level records."""

import matplotlib

matplotlib.use("Agg")
import numpy as np
from matplotlib import pyplot as plt
from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter

from . import OUT, SYSTEMS

COLORS = ("#235688", "#00786F")


def theme(ax):
    ax.grid(axis="y", color="#dbe2e8")
    ax.set_axisbelow(True)
    ax.spines[["left", "top", "right"]].set_visible(False)
    ax.spines["bottom"].set_color("#b3c3cd")
    ax.tick_params(length=0, pad=4, labelsize=10)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:g}".replace(".", ",")))


def draw(pairs, waves):
    fig, ax = plt.subplots(figsize=(8.3, 3.1), layout="constrained")
    theme(ax)
    x = pairs["repeat"].to_numpy()
    for offset, system, series, color in zip(
        [-0.18, 0.18], SYSTEMS, [pairs.anvil_s, pairs.sqlite_s], COLORS
    ):
        bars = ax.bar(x + offset, series, width=0.34, label=system, color=color)
        ax.bar_label(
            bars, labels=[f"{t:.1f}".replace(".", ",") for t in series], padding=3, fontsize=10
        )
    ax.set_ylabel("Час, с")
    ax.set_xticks(x, [f"Пара {i}" for i in x])
    ax.margins(y=0.20)
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1), frameon=False, ncol=2, borderaxespad=0.1)
    fig.savefig(OUT / "E10_time.png", dpi=220)
    plt.close(fig)
    fig, axes = plt.subplots(1, 2, figsize=(8.3, 3.5))
    for ax, mode, title in zip(axes, ["read", "write"], ["Читання рішення", "Фіксація голосу"]):
        theme(ax)
        for j, (system, color) in enumerate(zip(SYSTEMS, COLORS)):
            sub = waves[(waves.system == system) & (waves.condition == mode)]
            g = sub.groupby("clients").rate.agg(["min", "median", "max"])
            pos = np.arange(len(g)) + (-0.045 if j == 0 else 0.045)
            center = g["median"]
            ax.errorbar(
                pos,
                center,
                yerr=[center - g["min"], g["max"] - center],
                label=system,
                color=color,
                fmt="o-" if j == 0 else "s--",
                capsize=4,
                lw=2,
                elinewidth=1.25,
                ms=5,
            )
        ax.set_xticks(range(len(g)), g.index)
        ax.set_xlim(-0.32, len(g) - 0.68)
        rates = waves.loc[waves.condition == mode, "rate"]
        if rates.min() > 0 and rates.max() / rates.min() >= 30:
            ax.set_yscale("log")
            ax.yaxis.set_major_locator(LogLocator(base=10, subs=(1, 2, 5), numticks=12))
            ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}".replace(".", ",")))
            ax.yaxis.set_minor_formatter(NullFormatter())
            ax.minorticks_off()
            title += " (лог. шкала)"
        else:
            ax.set_ylim(bottom=0)
        ax.set_title(title, fontsize=11.5, color="#182f43")
        ax.set_xlabel("Одночасні клієнти", fontsize=10)
        ax.set_ylabel("Успішні операції/с", fontsize=10)
    fig.legend(*axes[0].get_legend_handles_labels(), loc="upper center", frameon=False, ncol=2)
    fig.tight_layout(rect=[0, 0, 1, 0.91])
    fig.savefig(OUT / "E10_load.png", dpi=220)
    plt.close(fig)
