"""Figures for E11 to E13 based on measurements only."""

import matplotlib

matplotlib.use("Agg")
import numpy as np
from matplotlib import pyplot as plt
from matplotlib.patches import Rectangle

from . import BAD, CONTRACTS, OUT

INK = "#1c354b"
BLUE = "#315c87"
TEAL = "#128072"
RED = "#ac4327"


def finish(fig, name):
    fig.savefig(OUT / (name + ".png"), dpi=220, facecolor="white", bbox_inches="tight", pad_inches=0.09)
    plt.close(fig)


def draw(c, g, r):
    with plt.rc_context(
        {
            "font.size": 11,
            "text.color": INK,
            "axes.labelcolor": INK,
            "axes.edgecolor": "#9cabb7",
            "xtick.color": INK,
            "ytick.color": INK,
            "axes.spines.top": False,
            "axes.spines.right": False,
        }
    ):
        fig, ax = plt.subplots(figsize=(8.4, 3.2))
        x = np.arange(len(CONTRACTS))
        ax.axhline(85, ls="--", lw=1.7, color=RED, label="Поріг 85 %", zorder=4)
        for key, offset, color, label in [
            ("lines", -0.175, BLUE, "Рядки"),
            ("branches", 0.175, TEAL, "Гілки"),
        ]:
            data = c[c.metric == key].groupby("condition").value.min().loc[list(CONTRACTS)]
            bars = ax.bar(x + offset, data, 0.32, color=color, label=label)
            ax.bar_label(
                bars,
                labels=[f"{v:.1f}".replace(".", ",").removesuffix(",0") for v in data],
                padding=3,
                fontsize=10,
            )
        ax.set_xticks(x, CONTRACTS, fontsize=10)
        ax.set(ylim=(0, 114), yticks=[0, 25, 50, 75, 100], ylabel="Мінімальне покриття, %")
        ax.set_axisbelow(True)
        ax.grid(axis="y", color="#dfe6eb")
        ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.01), ncol=3, frameon=False)
        finish(fig, "E11")

        fig, ax = plt.subplots(figsize=(6.3, 2.45))
        labels = [
            "Змінений звіт",
            "Інший відправник",
            "Інша версія моделі",
            "Дублікат адреси",
            "Повторне завершення",
        ]
        rates = 100 * g.groupby("condition").value.mean().loc[list(BAD)]
        bars = ax.barh(labels, rates, color=[TEAL] + 4 * [BLUE], height=0.58)
        ax.invert_yaxis()
        ax.set(xlim=(0, 102), xticks=range(0, 101, 20), xlabel="Частка відхилених спроб, %")
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#dfe6eb")
        ax.tick_params(length=0, pad=6)
        for bar, v in zip(bars, rates):
            ax.text(
                v - 1.7 if v > 15 else v + 1,
                bar.get_y() + bar.get_height() / 2,
                f"{v:.0f} %",
                ha="right" if v > 15 else "left",
                va="center",
                color="white" if v > 15 else INK,
                fontsize=10,
            )
        finish(fig, "E12")

        fig, ax = plt.subplots(figsize=(8.4, 2.7))
        ax.set_xlim(-1.85, 4.05)
        ax.set_ylim(-0.55, 5.58)
        ax.set_axis_off()
        for j, h in enumerate(
            ("Успішні\nперевірки", "Дублікати,\nод.", "Втрати\nданих, од.", "Хибні\nвиплати, од.")
        ):
            ax.text(j + 0.5, 5, h, ha="center", va="center", fontsize=11)
        for i, (key, title) in enumerate(
            [
                ("replay", "Повтор події"),
                ("rpc", "Збій RPC"),
                ("sqlite", "Недоступна SQLite"),
                ("deadline", "Сплив строку"),
                ("transaction", "Відхилення execute"),
            ]
        ):
            y = 3.95 - i
            group = r[r.condition == key]
            ax.text(-0.08, y, title, va="center", ha="right")
            vals = [
                f"{group.value.sum()}/{len(group)}",
                *group[["duplicates", "lost", "wrong_payouts"]].sum(),
            ]
            for j, v in enumerate(vals):
                fill = BLUE if not j else ("#daefe9" if v == 0 else "#ffe0d2")
                ax.add_patch(Rectangle((j + 0.018, y - 0.445), 0.964, 0.89, facecolor=fill, lw=0))
                ax.text(
                    j + 0.5,
                    y,
                    str(v),
                    ha="center",
                    va="center",
                    weight="bold",
                    color="white" if not j else (TEAL if v == 0 else RED),
                    fontsize=12,
                )
        finish(fig, "E13")
