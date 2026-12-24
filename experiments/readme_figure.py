"""Draw the README's results chart from the benchmark leaderboard, light and dark.

    python experiments/benchmark.py score     # writes leaderboard.csv
    python experiments/readme_figure.py       # writes docs/images/results-{light,dark}.png

One point per benchmark world and strategy: load on the x axis (the firm fleet's W/S, ADR
0021), change against firm commitment on the y axis (ADR 0019's composite).
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
LEADERBOARD = ROOT / "data" / "runs" / "benchmark_v1" / "leaderboard.csv"
OUT = ROOT / "docs" / "images"

# Marker shape repeats what colour says, so the chart survives colour blindness and print.
SERIES = (
    ("urgency+preempt", "Preempt for urgent work", "s"),
    ("urgency+reauction", "Re-auction after each task", "^"),
    ("urgency+preempt_reauction", "Both", "o"),
)
# GitHub's own page colours as the surfaces, so the image has no visible edge.
THEMES = {
    "light": {"surface": "#ffffff", "ink": "#1f2328", "muted": "#59636e", "grid": "#e4e7ea",
              "series": ("#f47230", "#00b894", "#257de0")},
    "dark": {"surface": "#0d1117", "ink": "#f0f6fc", "muted": "#9198a1", "grid": "#21262d",
             "series": ("#e76624", "#00a888", "#338ced")},
}


def draw(table: pd.DataFrame, name: str, theme: dict) -> Path:
    plt.rcParams["font.family"] = ["Segoe UI", "DejaVu Sans"]
    fig, ax = plt.subplots(figsize=(8, 4.3), facecolor=theme["surface"])
    ax.set_facecolor(theme["surface"])
    ax.grid(axis="y", color=theme["grid"], lw=0.8)
    ax.set_axisbelow(True)
    ax.axhline(0, color=theme["muted"], lw=1.2)
    ax.axvline(1, color=theme["muted"], lw=1, ls=(0, (4, 4)))
    for (strategy, label, marker), color in zip(SERIES, theme["series"], strict=True):
        rows = table[table.strategy == strategy]
        # "Both" ties re-auction with spare drones: larger and underneath, so neither hides.
        both = marker == "o"
        ax.scatter(rows.ws, rows.pct, s=110 if both else 42, marker=marker, color=color,
                   label=label, edgecolors=theme["surface"], linewidths=1, zorder=3 - both)
    ax.set_xscale("log")
    ax.set_xticks([0.01, 0.1, 1, 10], ["0.01", "0.1", "1", "10"])
    ax.set_xlim(0.008, 10)
    ax.set_ylim(-40, 9)
    ax.set_yticks(range(-40, 1, 10), [f"{v}%" if v else "0" for v in range(-40, 1, 10)])
    ax.tick_params(which="both", colors=theme["muted"], length=0, labelsize=10)
    ax.set_xlabel("Load: time a task waits for a drone / time to serve it",
                  color=theme["muted"], fontsize=10.5, labelpad=8)
    ax.set_ylabel("Response time vs firm commitment", color=theme["muted"], fontsize=10.5)
    for x, text, side in ((0.92, "spare drones", "right"), (1.09, "overloaded", "left")):
        ax.text(x, 6.6, text, color=theme["muted"], fontsize=10, ha=side, va="center")
    ax.text(0.0085, 1.0, "firm commitment", color=theme["muted"], fontsize=10, va="bottom")
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=3, frameon=False,
              labelcolor=theme["ink"], fontsize=10.5, handletextpad=0.3, columnspacing=1.8)
    path = OUT / f"results-{name}.png"
    fig.savefig(path, dpi=200, bbox_inches="tight", facecolor=theme["surface"])
    plt.close(fig)
    return path


def main() -> int:
    table = pd.read_csv(LEADERBOARD)
    OUT.mkdir(parents=True, exist_ok=True)
    for name, theme in THEMES.items():
        print(draw(table, name, theme).relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
