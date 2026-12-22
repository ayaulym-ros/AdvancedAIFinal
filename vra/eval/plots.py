"""Draw the figures from results/*.jsonl. Every figure is saved as PNG and PDF.

    python -m vra.eval.plots --results results/A.jsonl results/B.jsonl ... --out results/figures
"""
from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # no display needed
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap

from vra.eval.metrics import CATEGORIES, category_rows, load_results, summary_row
from vra.systems import CONFIG_NAMES

# One hue for everything: the configurations are named on the axis or next to the point, so
# colour would add nothing, and the figures also work in greyscale print.
BLUE, INK, MUTED, GRID = "#257de0", "#191919", "#666666", "#e6e6e6"
BLUES = LinearSegmentedColormap.from_list("blues", ["#eaf3fd", "#257de0", "#0b3d78"])
STYLE = {
    "font.size": 10, "text.color": INK, "axes.labelcolor": MUTED, "axes.edgecolor": GRID,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.spines.top": False,
    "axes.spines.right": False, "axes.axisbelow": True, "pdf.fonttype": 42,
}


def _save(fig: plt.Figure, out_dir: Path, name: str) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = [out_dir / f"{name}.{ext}" for ext in ("png", "pdf")]
    for path in paths:
        fig.savefig(path, dpi=200, bbox_inches="tight")
    plt.close(fig)
    return paths


def _tick_label(config: str) -> str:
    first, rest = CONFIG_NAMES[config].split(" ", 1)  # two lines, so that neighbours do not touch
    return f"{config}\n{first}\n{rest}"


def accuracy_bars(summary: list[dict], out_dir: Path) -> list[Path]:
    fig, ax = plt.subplots(figsize=(6.5, 4))
    acc = np.array([100 * s["accuracy"] for s in summary])
    low = np.array([100 * s["ci_low"] for s in summary])
    high = np.array([100 * s["ci_high"] for s in summary])
    x = np.arange(len(summary))
    ax.bar(x, acc, width=0.55, color=BLUE)
    ax.errorbar(x, acc, yerr=[np.clip(acc - low, 0, None), np.clip(high - acc, 0, None)],
                fmt="none", ecolor=INK, elinewidth=1.2, capsize=4)
    for xi, value, top in zip(x, acc, high):
        ax.annotate(f"{value:.1f}", (xi, top), xytext=(0, 5), textcoords="offset points", ha="center")
    ax.set_xticks(x, [_tick_label(s["config"]) for s in summary])
    ax.set_ylim(0, 108)
    ax.set_yticks(range(0, 101, 20))
    ax.set_ylabel("Accuracy (%)")
    ax.set_title("Accuracy with 95% bootstrap confidence intervals", loc="left", fontsize=11)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.tick_params(length=0)
    return _save(fig, out_dir, "accuracy")


def accuracy_vs_latency(summary: list[dict], out_dir: Path) -> list[Path]:
    fig, ax = plt.subplots(figsize=(6.5, 4))
    x = np.array([s["latency_s"] for s in summary])
    y = np.array([100 * s["accuracy"] for s in summary])
    low = np.array([100 * s["ci_low"] for s in summary])
    high = np.array([100 * s["ci_high"] for s in summary])
    ax.errorbar(x, y, yerr=[np.clip(y - low, 0, None), np.clip(high - y, 0, None)],
                fmt="none", ecolor=INK, elinewidth=1.0, capsize=3, alpha=0.6, zorder=2)
    ax.scatter(x, y, s=70, color=BLUE, edgecolor="white", linewidth=1.5, zorder=3)
    x_span = max(x) * 1.25
    y_top, y_bottom = max(high) + 3, min(low) - 3
    # Each point is labelled with its letter, on the right unless another point sits just there.
    for i, s in enumerate(summary):
        crowded = any(j != i and 0 <= x[j] - x[i] < 0.08 * x_span and abs(y[j] - y[i]) < 0.04 * (y_top - y_bottom)
                      for j in range(len(summary)))
        ax.annotate(s["config"], (x[i], y[i]), xytext=(-9 if crowded else 9, 0),
                    textcoords="offset points", va="center", ha="right" if crowded else "left",
                    fontsize=11, fontweight="bold")
    ax.set_xlim(0, x_span)
    ax.set_ylim(y_bottom, y_top)
    ax.set_xlabel("Mean latency per question (s)")
    ax.set_ylabel("Accuracy (%)")
    ax.set_title("Accuracy against latency, 95% CI (the y axis does not start at 0)", loc="left", fontsize=11)
    names = "   ".join(f"{s['config']}: {CONFIG_NAMES[s['config']]}" for s in summary)
    fig.text(0.01, 0.005, names, fontsize=7.5, color=INK, ha="left", va="bottom")
    ax.grid(color=GRID, linewidth=0.8)
    ax.tick_params(length=0)
    fig.subplots_adjust(bottom=0.2)
    return _save(fig, out_dir, "accuracy_vs_latency")


def category_heatmap(results: dict[str, list[dict]], out_dir: Path) -> list[Path]:
    cells = {(c, r["category"]): r for c, rows in results.items() for r in category_rows(c, rows)}
    columns = [c for c in CATEGORIES if any(key[1] == c for key in cells)]
    grid = np.array([[100 * cells[c, k]["accuracy"] if (c, k) in cells else np.nan
                      for k in columns] for c in results])
    fig, ax = plt.subplots(figsize=(6.5, 0.55 * len(results) + 1.4))
    mesh = ax.pcolormesh(grid, cmap=BLUES, vmin=0, vmax=100, edgecolors="white", linewidth=2)
    for (i, j), value in np.ndenumerate(grid):
        text = "n/a" if np.isnan(value) else f"{value:.0f}"
        ax.text(j + 0.5, i + 0.5, text, ha="center", va="center",
                color="white" if value > 45 else INK)
    ax.set_xticks(np.arange(len(columns)) + 0.5, columns)
    ax.set_yticks(np.arange(len(results)) + 0.5, [f"{c}  {CONFIG_NAMES[c]}" for c in results])
    ax.invert_yaxis()  # A on top
    ax.tick_params(length=0)
    ax.spines[:].set_visible(False)
    bar = fig.colorbar(mesh, ax=ax, pad=0.02)
    bar.outline.set_visible(False)
    bar.ax.tick_params(length=0)
    ax.set_title("Accuracy per category (%)", loc="left", fontsize=11)
    return _save(fig, out_dir, "category_heatmap")


def make_plots(results: dict[str, list[dict]], out_dir: Path) -> list[Path]:
    summary = [summary_row(c, rows) for c, rows in results.items()]
    with plt.rc_context(STYLE):
        return (accuracy_bars(summary, out_dir) + accuracy_vs_latency(summary, out_dir)
                + category_heatmap(results, out_dir))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--results", type=Path, nargs="+", required=True)
    p.add_argument("--out", type=Path, default=Path("results/figures"))
    args = p.parse_args()
    for path in make_plots(load_results(args.results), args.out):
        print(path)


if __name__ == "__main__":
    main()
