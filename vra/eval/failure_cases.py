"""Export wrong answers with their full traces to Markdown, for manual analysis.

    python -m vra.eval.failure_cases --results results/D.jsonl --n 20 --out results/failures
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from vra.eval.metrics import load_results


def format_event(event: dict) -> str:
    kind = event["event"]
    rest = {k: v for k, v in event.items() if k not in ("event", "iteration")}
    if kind == "thought":
        body = rest["text"]
    elif kind == "tool_call":
        output = {k: v for k, v in rest["output"].items() if k not in ("runtime_s", "gpu_time_s")}
        body = f"t{rest['id']} `{rest['tool']}({json.dumps(rest['args'])})` -> `{json.dumps(output)}`"
    elif kind in ("final_answer", "forced_answer"):
        body = f"`{rest['answer']}`"
    else:
        body = f"`{json.dumps(rest)}`"
    return f"- step {event['iteration']}, **{kind}**: {body}"


def format_case(row: dict) -> str:
    return "\n".join([
        f"## {row['id']} ({row['category']})", "",
        f"**Question:** {row['question']}  ",
        f"**Ground truth:** `{row['gt']}`  ",
        f"**Initial answer:** `{row['initial_answer']}`, **final answer:** `{row['final_answer']}`  ",
        f"**Image:** {row['image_path']}  ",
        f"**Tool path:** {' > '.join(row['tool_path']) or '(no tools)'}", "",
        *[format_event(e) for e in row["memory"]["trace"]], "",
        "**Error type (fill in):** detection / count / relation / planner / verifier / VLM perception", "",
    ])


def export(config: str, rows: list[dict], n: int, out_dir: Path, seed: int = 42) -> Path:
    """A random sample of the errors (not the first n, which would all be of one category)."""
    wrong = [r for r in rows if not r["correct"]]
    sample = random.Random(seed).sample(wrong, min(n, len(wrong)))
    sample.sort(key=lambda r: (r["category"], r["id"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"failures_{config}.md"
    header = f"# Config {config}: {len(sample)} of {len(wrong)} wrong answers ({len(rows)} questions)\n\n"
    path.write_text(header + "\n".join(format_case(r) for r in sample))
    return path


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--results", type=Path, nargs="+", required=True)
    p.add_argument("--n", type=int, default=20)
    p.add_argument("--out", type=Path, default=Path("results/failures"))
    args = p.parse_args()
    for config, rows in load_results(args.results).items():
        print(export(config, rows, args.n, args.out))


if __name__ == "__main__":
    main()
