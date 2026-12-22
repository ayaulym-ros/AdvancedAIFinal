"""Run one configuration on the test set and write one JSON line per question.

    python -m vra.run_experiment --config D --test-set data/test_set.json --out results/D.jsonl --resume

Next to <out>.jsonl it writes <out>.meta.json (the settings) and, if questions failed,
<out>.errors.jsonl. Failed questions are NOT in the main file, so --resume tries them again.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import platform
import time
import traceback
from pathlib import Path

from PIL import Image
from tqdm import tqdm

from vra.config import DEFAULT_CONFIG, load_config, set_seed
from vra.data.normalize import is_correct, normalize_answer
from vra.result import load_image
from vra.systems import CONFIG_NAMES, NEEDS_TOOLS, build_system
from vra.tools.registry import ToolRegistry, build_registry
from vra.vlm.base import VLMBackend, build_backend

log = logging.getLogger(__name__)


def read_jsonl(path: Path) -> list[dict]:
    """All complete lines. A crash can leave a half-written last line, which is dropped."""
    rows = []
    for number, line in enumerate(path.read_text().splitlines(), 1):
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            log.warning("%s: dropping incomplete line %d", path, number)
    return rows


def run_metadata(config: str, cfg: dict, test_set: Path) -> dict:
    """Everything that must stay the same for results to belong to the same experiment."""
    import torch
    import transformers

    return {
        "config": config,
        "settings": {k: v for k, v in cfg.items() if k != "device"},
        "test_set_sha256": hashlib.sha256(test_set.read_bytes()).hexdigest(),
        "versions": {"python": platform.python_version(), "torch": torch.__version__,
                     "transformers": transformers.__version__},
    }


def prepare_output(out: Path, meta: dict, resume: bool) -> set[str]:
    """Returns the ids that are already done. Never overwrites existing results."""
    out.parent.mkdir(parents=True, exist_ok=True)
    meta_path = out.with_suffix(".meta.json")
    done: set[str] = set()
    if out.exists() and out.stat().st_size > 0:
        if not resume:
            raise SystemExit(f"{out} already has results. Use --resume, or choose another --out.")
        if meta_path.exists() and json.loads(meta_path.read_text()) != meta:
            raise SystemExit(
                f"{out} was made with other settings, versions or test set (compare {meta_path}). "
                "Mixing them in one file would make the results invalid. Choose another --out.")
        rows = read_jsonl(out)
        done = {r["id"] for r in rows}
        # Rewrite without the broken line, via a temporary file, so a crash here loses nothing.
        temporary = out.with_suffix(".tmp")
        temporary.write_text("".join(json.dumps(r) + "\n" for r in rows))
        temporary.replace(out)
    meta_path.write_text(json.dumps(meta, indent=2))
    return done


def run_question(system, vlm: VLMBackend, item: dict) -> dict:
    """Answer one question and build its output row."""
    image = load_image(item["image_path"])
    vlm.reset_usage()
    start = time.perf_counter()
    result = system.run(image, item["question"])
    latency = time.perf_counter() - start
    memory = result.memory
    tool_gpu_time = sum(c.output.get("gpu_time_s", 0.0) for c in memory.tool_calls)
    return {
        "id": item["id"],
        "category": item["category"],
        "question": item["question"],
        "image_path": item["image_path"],
        "gt": item["answer"],
        "initial_answer": result.initial_answer,
        "final_answer": result.final_answer,
        "initial_correct": is_correct(result.initial_answer, item["answer"]),
        "correct": is_correct(result.final_answer, item["answer"]),
        "tool_path": result.tool_path,
        "num_tool_calls": len(memory.tool_calls),
        "num_vlm_calls": vlm.usage.num_calls,
        "input_tokens": vlm.usage.input_tokens,
        "output_tokens": vlm.usage.output_tokens,
        "latency_s": round(latency, 4),
        "gpu_time_s": round(vlm.usage.gpu_time_s + tool_gpu_time, 4),
        "iterations": result.iterations,
        "verifier_triggered": result.verifier_triggered,
        "revised": normalize_answer(result.initial_answer) != normalize_answer(result.final_answer),
        "memory": memory.to_dict(),
    }


def warm_up(config: str, vlm: VLMBackend, registry: ToolRegistry) -> None:
    """Load the models and run each once, so the first question does not pay for it."""
    vlm.load()
    blank = Image.new("RGB", (480, 320), "gray")
    vlm.generate("Reply with one word.", "Say hi.", [blank])
    if config in NEEDS_TOOLS:
        registry.load()
        registry.call("detect", blank, {"query": "object"})
        registry.call("depth", blank, {"bboxes": [[0, 0, 100, 100]]})


def run(
    config: str, cfg: dict, test_set: Path, out: Path, limit: int | None = None,
    resume: bool = False, vlm: VLMBackend | None = None, registry: ToolRegistry | None = None,
) -> None:
    """`vlm` and `registry` are passed in by the tests; normally they are built from `cfg`."""
    set_seed(cfg["seed"])
    items = json.loads(test_set.read_text())[:limit]
    done = prepare_output(out, run_metadata(config, cfg, test_set), resume)
    todo = [i for i in items if i["id"] not in done]
    print(f"Config {config} ({CONFIG_NAMES[config]}): {len(done)} done, {len(todo)} to do")
    if not todo:
        return
    if vlm is None:
        vlm = build_backend(cfg)
        registry = build_registry(cfg, vlm)
        warm_up(config, vlm, registry)
    system = build_system(config, cfg, vlm, registry)

    failed = 0
    with open(out, "a") as f:
        for item in tqdm(todo, desc=f"config {config}"):
            try:
                row = run_question(system, vlm, item)
            except Exception as e:  # one bad question must not stop an overnight run
                failed += 1
                log.exception("Question %s failed", item["id"])
                with open(out.with_suffix(".errors.jsonl"), "a") as ef:
                    ef.write(json.dumps({"id": item["id"], "error": repr(e),
                                         "traceback": traceback.format_exc()}) + "\n")
                continue
            f.write(json.dumps({"config": config, **row}) + "\n")
            f.flush()  # so a crash loses at most the current question
    if failed:
        print(f"{failed} questions FAILED, see {out.with_suffix('.errors.jsonl')}. "
              "Run the same command with --resume to try them again.")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--config", required=True, choices=sorted(CONFIG_NAMES))
    p.add_argument("--test-set", type=Path, default=Path("data/test_set.json"))
    p.add_argument("--limit", type=int, help="only the first N questions of the test set")
    p.add_argument("--out", type=Path, help="default: results/<config>.jsonl")
    p.add_argument("--resume", action="store_true", help="skip the questions already in --out")
    p.add_argument("--settings", type=Path, default=DEFAULT_CONFIG, help="a file from configs/")
    p.add_argument("--device", help="override the device, e.g. cuda:1")
    args = p.parse_args()
    out = args.out or Path(f"results/{args.config}.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, filename=out.with_suffix(".log"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    cfg = load_config(args.settings)
    if args.device:
        cfg["device"] = args.device
    run(args.config, cfg, args.test_set, out, args.limit, args.resume)


if __name__ == "__main__":
    main()
