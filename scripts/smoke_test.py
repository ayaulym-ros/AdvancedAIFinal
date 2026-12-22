"""Run all 5 configs with the REAL models on 3 CLEVR questions and print the traces.

    python scripts/smoke_test.py

This checks that everything works together; 3 questions say nothing about accuracy. It uses the
dev set, so the test set stays unseen. Exits with code 1 if a config crashes.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import torch

from vra.app import describe_event
from vra.config import DEFAULT_CONFIG, load_config, set_seed
from vra.run_experiment import run_question, warm_up
from vra.systems import CONFIG_NAMES, build_system
from vra.tools.registry import build_registry
from vra.vlm.base import build_backend


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--settings", type=Path, default=DEFAULT_CONFIG)
    p.add_argument("--questions", type=Path, default=Path("data/dev_set.json"))
    p.add_argument("--configs", default="ABCDE")
    args = p.parse_args()
    if not torch.cuda.is_available():
        print("No GPU found: smoke test skipped.")
        return 0

    items = json.loads(args.questions.read_text())
    picked = [next(i for i in items if i["category"] == c) for c in ("counting", "spatial", "hallucination")]
    cfg = load_config(args.settings)
    set_seed(cfg["seed"])
    vlm = build_backend(cfg)
    registry = build_registry(cfg, vlm)
    start = time.perf_counter()
    warm_up("D", vlm, registry)
    print(f"Models loaded on {vlm.device} in {time.perf_counter() - start:.0f} s")

    crashes = 0
    for config in args.configs:
        system = build_system(config, cfg, vlm, registry)
        for item in picked:
            print(f"\n{'=' * 90}\n{config} ({CONFIG_NAMES[config]}) | {item['question']} | GT: {item['answer']}")
            try:
                row = run_question(system, vlm, item)
            except Exception:
                crashes += 1
                traceback.print_exc()
                continue
            for event in row["memory"]["trace"]:
                print("  " + describe_event(event).replace("\n", "\n  "))
            print(f"  -> correct={row['correct']} path={row['tool_path']} vlm_calls={row['num_vlm_calls']} "
                  f"tokens={row['input_tokens']}+{row['output_tokens']} latency={row['latency_s']:.2f}s "
                  f"gpu={row['gpu_time_s']:.2f}s")
    print(f"\nPeak GPU memory: {torch.cuda.max_memory_allocated(vlm.device) / 1e9:.1f} GB. "
          f"{'SMOKE TEST PASSED' if not crashes else f'{crashes} CRASHES'}")
    return 1 if crashes else 0


if __name__ == "__main__":
    sys.exit(main())
