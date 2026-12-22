"""Compute all metrics from results/*.jsonl and write CSV and Markdown tables.

    python -m vra.eval.metrics --results results/A.jsonl results/B.jsonl ... --out results/tables

Definitions
  accuracy            correct / all questions
  hallucination rate  false-premise questions where the system described the missing object
                      ("metal", "red") instead of abstaining. An empty answer or a bare "yes"/"no"
                      is wrong, but it invents no attribute, so it is not a hallucination. Hence
                      hallucination rate + accuracy on this category can be below 1.
  false abstention    real questions answered with "no such object". Always read it together with
                      the hallucination rate: a system that always abstains never hallucinates.
  ERR                 error recovery rate: initially wrong and finally correct / initially wrong
  harm rate           the opposite: initially correct and finally wrong / initially correct
"""
from __future__ import annotations

import argparse
import csv
from itertools import combinations
from pathlib import Path

import numpy as np
from scipy.stats import binomtest

from vra.data.normalize import is_abstention, normalize_answer
from vra.run_experiment import read_jsonl
from vra.systems import HAS_VERIFIER

CATEGORIES = ("attribute", "counting", "spatial", "depth", "hallucination")
NAN = float("nan")


def accuracy(rows: list[dict]) -> float:
    return float(np.mean([r["correct"] for r in rows])) if rows else NAN


def bootstrap_ci(values: list[bool], n_resamples: int = 10_000, seed: int = 42,
                 level: float = 0.95) -> tuple[float, float]:
    """Percentile bootstrap: resample the questions with replacement and look at the spread of
    the mean. With very few questions, or when all are right or all are wrong, it is too narrow."""
    x = np.asarray(values, dtype=float)
    if x.size == 0:
        return NAN, NAN
    picks = np.random.default_rng(seed).integers(0, x.size, size=(n_resamples, x.size))
    low, high = np.percentile(x[picks].mean(axis=1), [50 * (1 - level), 50 * (1 + level)])
    return float(low), float(high)


def hallucination_rate(rows: list[dict]) -> float:
    asked = [r for r in rows if r["category"] == "hallucination"]
    if not asked:
        return NAN
    return sum(
        normalize_answer(r["final_answer"]) not in ("", "yes", "no") and not is_abstention(r["final_answer"])
        for r in asked
    ) / len(asked)


def false_abstention_rate(rows: list[dict]) -> float:
    real = [r for r in rows if r["category"] != "hallucination"]
    # "none" for a count of zero is a correct answer, not an abstention.
    return (sum(is_abstention(r["final_answer"]) and not r["correct"] for r in real) / len(real)
            if real else NAN)


def error_recovery_rate(rows: list[dict]) -> float:
    wrong = [r for r in rows if not r["initial_correct"]]
    return sum(r["correct"] for r in wrong) / len(wrong) if wrong else NAN


def harm_rate(rows: list[dict]) -> float:
    right = [r for r in rows if r["initial_correct"]]
    return sum(not r["correct"] for r in right) / len(right) if right else NAN


def mcnemar(rows_a: list[dict], rows_b: list[dict]) -> dict:
    """Exact McNemar test on the questions both configs answered. Only questions where exactly
    one of the two is right carry information; under H0 each side wins half of them."""
    a = {r["id"]: r["correct"] for r in rows_a}
    b = {r["id"]: r["correct"] for r in rows_b}
    shared = a.keys() & b.keys()
    only_a = sum(a[i] and not b[i] for i in shared)
    only_b = sum(b[i] and not a[i] for i in shared)
    n = only_a + only_b
    return {"n": len(shared), "only_first_correct": only_a, "only_second_correct": only_b,
            "p_value": float(binomtest(only_a, n, 0.5).pvalue) if n else 1.0}


def holm(p_values: list[float]) -> list[float]:
    """Holm correction: with 10 pairwise tests, some p < 0.05 are expected by chance alone."""
    order = np.argsort(p_values)
    adjusted, running_max = [0.0] * len(p_values), 0.0
    for rank, index in enumerate(order):
        running_max = max(running_max, (len(p_values) - rank) * p_values[index])
        adjusted[index] = min(1.0, running_max)
    return adjusted


def summary_row(config: str, rows: list[dict]) -> dict:
    low, high = bootstrap_ci([r["correct"] for r in rows])
    mean = lambda key: float(np.mean([r[key] for r in rows]))  # noqa: E731
    verified = config in HAS_VERIFIER  # without a verifier a draft can never change
    return {
        "config": config, "n": len(rows),
        "accuracy": accuracy(rows), "ci_low": low, "ci_high": high,
        "hallucination_rate": hallucination_rate(rows),
        "false_abstention_rate": false_abstention_rate(rows),
        "error_recovery_rate": error_recovery_rate(rows) if verified else NAN,
        "harm_rate": harm_rate(rows) if verified else NAN,
        "latency_s": mean("latency_s"), "gpu_time_s": mean("gpu_time_s"),
        "tool_calls": mean("num_tool_calls"), "vlm_calls": mean("num_vlm_calls"),
        "input_tokens": mean("input_tokens"), "output_tokens": mean("output_tokens"),
        "distinct_tool_paths": len({tuple(r["tool_path"]) for r in rows}),
    }


def category_rows(config: str, rows: list[dict]) -> list[dict]:
    out = []
    for category in CATEGORIES:
        subset = [r for r in rows if r["category"] == category]
        if subset:
            low, high = bootstrap_ci([r["correct"] for r in subset])
            out.append({"config": config, "category": category, "n": len(subset),
                        "accuracy": accuracy(subset), "ci_low": low, "ci_high": high,
                        "latency_s": float(np.mean([r["latency_s"] for r in subset])),
                        "tool_calls": float(np.mean([r["num_tool_calls"] for r in subset]))})
    return out


def load_results(paths: list[Path]) -> dict[str, list[dict]]:
    """{config letter: rows}. Warns if the configs did not answer the same questions."""
    results: dict[str, list[dict]] = {}
    for path in paths:
        for row in read_jsonl(path):
            results.setdefault(row["config"], []).append(row)
    for config, rows in results.items():
        if len({r["id"] for r in rows}) != len(rows):
            raise ValueError(f"Config {config} has duplicate ids. Was a file passed twice?")
    if len({frozenset(r["id"] for r in rows) for rows in results.values()}) > 1:
        sizes = {c: len(rows) for c, rows in results.items()}
        print(f"WARNING: the configs did not answer the same questions {sizes}. "
              "Finish the runs with --resume before comparing them.")
    return dict(sorted(results.items()))


def write_table(rows: list[dict], path: Path, title: str) -> None:
    """The same table as <path>.csv (full precision) and <path>.md (rounded)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".csv"), "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    def show(value: object) -> str:
        if isinstance(value, float):
            return "n/a" if np.isnan(value) else f"{value:.3f}"
        return str(value)

    lines = [f"# {title}", "", "| " + " | ".join(rows[0]) + " |", "|" + "---|" * len(rows[0])]
    lines += ["| " + " | ".join(show(v) for v in r.values()) + " |" for r in rows]
    path.with_suffix(".md").write_text("\n".join(lines) + "\n")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--results", type=Path, nargs="+", required=True)
    p.add_argument("--out", type=Path, default=Path("results/tables"))
    args = p.parse_args()
    results = load_results(args.results)
    write_table([summary_row(c, r) for c, r in results.items()], args.out / "summary", "Summary")
    write_table([x for c, r in results.items() for x in category_rows(c, r)],
                args.out / "per_category", "Per category")
    pairs = [{"first": a, "second": b, **mcnemar(results[a], results[b])}
             for a, b in combinations(results, 2)]
    if pairs:
        for row, p_holm in zip(pairs, holm([r["p_value"] for r in pairs])):
            row["p_holm"] = p_holm
        write_table(pairs, args.out / "mcnemar", "McNemar test (exact) between configurations")
    print(f"Tables written to {args.out}")


if __name__ == "__main__":
    main()
