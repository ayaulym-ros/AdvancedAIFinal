"""Build data/test_set.json from the CLEVR v1.0 val questions and scene graphs.

    python -m vra.data.prepare_clevr --clevr-root data/CLEVR_v1.0

Development set on other images, for tuning prompts or thresholds without touching the test set:
    python -m vra.data.prepare_clevr --out data/dev_set.json --exclude data/test_set.json \\
        --per-category 10 --false-premise 10 --seed 7

Format note (checked on the official CLEVR_val_questions.json): a program step looks like
    {"inputs": [0], "function": "filter_size", "value_inputs": ["large"]}
Files written by the CLEVR generation code use "type" / "side_inputs" instead; both work.
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from pathlib import Path

from vra.data.false_premise import generate_false_premise

CATEGORIES = ("attribute", "counting", "spatial", "depth")
QUERY_FUNCTIONS = {"query_color", "query_size", "query_shape", "query_material"}


def step_function(step: dict) -> str:
    return step.get("function") or step.get("type") or ""


def step_args(step: dict) -> list[str]:
    return step.get("value_inputs") or step.get("side_inputs") or []


def classify_program(program: list[dict]) -> str | None:
    """Category of a question, or None if it fits none of them.

    Rules are tried in order, so a question belongs to exactly one category:
    "How many cubes are behind the sphere?" ends in `count`, hence 'counting', not 'depth'.
    """
    final = step_function(program[-1])  # programs are in topological order: last = output
    directions = {
        arg for step in program if step_function(step) == "relate" for arg in step_args(step)
    }
    if final == "count":
        return "counting"
    if directions & {"front", "behind"}:
        return "depth"
    if directions & {"left", "right"}:
        return "spatial"
    if final in QUERY_FUNCTIONS:
        return "attribute"
    return None


def sample_questions(
    questions: list[dict], per_category: int, seed: int, exclude_images: set[str] = frozenset()
) -> list[dict]:
    """`per_category` random questions per category, with at most one question per image.

    One question per image keeps the test items independent of each other, which the
    bootstrap and McNemar's test both assume.
    """
    shuffled = list(questions)
    random.Random(seed).shuffle(shuffled)
    picked: dict[str, list[dict]] = {c: [] for c in CATEGORIES}
    used_images = set(exclude_images)
    for q in shuffled:
        category = classify_program(q["program"])
        if category is None or len(picked[category]) >= per_category:
            continue
        if q["image_filename"] in used_images:
            continue
        used_images.add(q["image_filename"])
        picked[category].append({
            "id": f"clevr_{q['question_index']:06d}",
            "image_filename": q["image_filename"],
            "question": q["question"],
            "answer": q["answer"],
            "category": category,
            "source": "clevr",
        })
    for category, items in picked.items():
        if len(items) < per_category:
            raise ValueError(f"Only {len(items)} '{category}' questions, {per_category} requested")
    return [item for category in CATEGORIES for item in picked[category]]


def build_test_set(
    questions: list[dict], scenes: list[dict], image_dir: Path,
    per_category: int = 50, n_false_premise: int = 30, seed: int = 42,
    exclude_images: set[str] = frozenset(),
) -> list[dict]:
    items = sample_questions(questions, per_category, seed, exclude_images)
    used = {i["image_filename"] for i in items} | set(exclude_images)
    items += generate_false_premise(scenes, n_false_premise, seed, exclude_images=used)
    for item in items:
        item["image_path"] = str(image_dir / item.pop("image_filename"))
    return items


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--clevr-root", type=Path, default=Path("data/CLEVR_v1.0"))
    p.add_argument("--out", type=Path, default=Path("data/test_set.json"))
    p.add_argument("--per-category", type=int, default=50)
    p.add_argument("--false-premise", type=int, default=30)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--exclude", type=Path, help="use no image of this file, e.g. to make a dev set")
    args = p.parse_args()
    excluded = (
        {Path(i["image_path"]).name for i in json.loads(args.exclude.read_text())}
        if args.exclude else set()
    )

    with open(args.clevr_root / "questions/CLEVR_val_questions.json") as f:
        questions = json.load(f)["questions"]
    with open(args.clevr_root / "scenes/CLEVR_val_scenes.json") as f:
        scenes = json.load(f)["scenes"]
    items = build_test_set(
        questions, scenes, args.clevr_root / "images/val",
        args.per_category, args.false_premise, args.seed, excluded,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(items, indent=2))
    print(f"Wrote {len(items)} questions to {args.out}: {dict(Counter(i['category'] for i in items))}")


if __name__ == "__main__":
    main()
