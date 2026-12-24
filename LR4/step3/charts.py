import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import FuncFormatter

from . import OUTPUT
from .load import LEVELS


def number(v, _):
    return f"{v:g}".replace(".", ",")


def style(ax):
    ax.yaxis.set_major_formatter(FuncFormatter(number))
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#dce3e9", linewidth=0.75)
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color("#8c9aa6")
    ax.tick_params(length=0, pad=5, labelsize=10)


def plot(waves, runs):
    with plt.rc_context(
        {
            "font.family": "DejaVu Sans",
            "font.size": 11,
            "text.color": "#152e45",
            "axes.labelcolor": "#152e45",
            "xtick.color": "#152e45",
            "ytick.color": "#152e45",
        }
    ):
        fig, axes = plt.subplots(
            2, 2, figsize=(8, 4.55), layout="constrained", sharex=True
        )
        for j, (mode, title, color) in enumerate(
            [
                ("read", "Читання API", "#12618c"),
                ("write", "Запис commitVote", "#ad491c"),
            ]
        ):
            axes[0, j].set_title(title, fontsize=12, weight="bold", color=color)
            for i, (key, unit) in enumerate(
                [("rate", "Успішні дії/с"), ("p95_ms", "p95, мс")]
            ):
                ax = axes[i, j]
                vals = np.array(
                    [
                        waves[(waves.condition == mode) & (waves.clients == n)][key]
                        for n in LEVELS
                    ]
                )
                x = np.arange(4)
                low, q1, mid, q3, high = np.quantile(
                    vals, [0, 0.25, 0.5, 0.75, 1], axis=1
                )
                ax.vlines(x, low, high, color=color, alpha=0.4, lw=1.3)
                ax.vlines(x, q1, q3, color=color, alpha=0.32, lw=10)
                ax.scatter(
                    (x[:, None] + np.linspace(-0.1, 0.1, 5)).ravel(),
                    vals.ravel(),
                    color=color,
                    alpha=0.64,
                    s=14,
                    edgecolor="white",
                    lw=0.3,
                    zorder=3,
                )
                ax.plot(x, mid, marker="_", ms=18, mew=2, color=color, lw=1.5)
                ax.set_xticks(x, LEVELS)
                ax.set_xlim(-0.35, 3.35)
                ax.set_ylim(0, high.max() * 1.12)
                ax.set_ylabel(unit)
                if i:
                    ax.set_xlabel("Кількість клієнтів")
                style(ax)
        fig.savefig(OUTPUT / "E03_load.png", dpi=230)
        plt.close(fig)
        fig, ax = plt.subplots(figsize=(8, 3.0), layout="constrained")
        levels = [
            ("ui_api", "Інтерфейс і тест", "#22547f"),
            ("poll", "Очікування опитування", "#71b9ce"),
            ("all_rpc", "RPC", "#18826d"),
            ("oracle", "Оракул", "#e29b38"),
            ("ml", "ML", "#923a66"),
            ("storage", "Сховище", "#595598"),
            ("advance", "Зміна фаз", "#943514"),
        ]
        baseline = np.zeros(5)
        for name, label, color in levels:
            ax.bar(
                runs.repeat,
                runs[name],
                bottom=baseline,
                color=color,
                width=0.57,
                label=label,
            )
            baseline += runs[name].to_numpy()
        for n, value in enumerate(baseline, 1):
            ax.text(
                n,
                value + max(baseline) * 0.022,
                f"{value:.2f}".replace(".", ","),
                ha="center",
                fontsize=10,
            )
        ax.set_ylim(0, max(baseline) * 1.16)
        ax.set_ylabel("Час, с")
        ax.set_xticks(range(1, 6))
        ax.set_xlabel("Номер запуску")
        style(ax)
        ax.legend(
            loc="center left",
            bbox_to_anchor=(1, 0.5),
            frameon=False,
            fontsize=10,
            handlelength=1.2,
            labelspacing=0.86,
        )
        fig.savefig(OUTPUT / "E04_scenario.png", dpi=230)
        plt.close(fig)
