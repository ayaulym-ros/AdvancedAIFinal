"""Generate false-premise questions: they ask about an object that is NOT in the image.

Method: take a real object, change one of its attributes, and keep the description only if
no object in the scene graph matches it. The result is a "near miss" ("the large metal
cylinder" when there is a large *rubber* cylinder), which is harder, and a better
hallucination test, than a description unrelated to the scene.
"""
from __future__ import annotations

import random

from vra.data.normalize import ATTRIBUTE_VALUES, NO_SUCH_OBJECT

TEMPLATES = {
    "color": ("What color is the {d}?", "What is the color of the {d}?"),
    "size": ("What size is the {d}?", "What is the size of the {d}?"),
    "shape": ("What shape is the {d}?", "What is the shape of the {d}?"),
    "material": ("What material is the {d}?", "What is the material of the {d}?"),
}
WORD_ORDER = ("size", "color", "material", "shape")  # natural English order


def exists_in_scene(description: dict[str, str], scene: dict) -> bool:
    """True if at least one object has every attribute in `description`."""
    return any(
        all(obj[attr] == value for attr, value in description.items())
        for obj in scene["objects"]
    )


def describe(description: dict[str, str]) -> str:
    """{'size': 'large', 'shape': 'cube'} -> 'large cube' ('object' if no shape is given)."""
    words = [description[a] for a in WORD_ORDER if a in description]
    return " ".join(words if "shape" in description else words + ["object"])


def make_false_premise(scene: dict, rng: random.Random, max_tries: int = 100) -> dict | None:
    """One false-premise question for this scene, or None if none was found."""
    for _ in range(max_tries):
        asked = rng.choice(sorted(TEMPLATES))  # the attribute the question asks for
        obj = rng.choice(scene["objects"])
        # Describe the object with the other attributes; never mention the asked one.
        description = {a: obj[a] for a in WORD_ORDER if a != asked}
        changed = rng.choice(sorted(description))
        description[changed] = rng.choice(
            [v for v in ATTRIBUTE_VALUES[changed] if v != obj[changed]]
        )
        if exists_in_scene(description, scene):
            continue
        return {
            "question": rng.choice(TEMPLATES[asked]).format(d=describe(description)),
            "answer": NO_SUCH_OBJECT,
            "category": "hallucination",
            "source": "false_premise",
            "absent_object": description,
        }
    return None


def generate_false_premise(
    scenes: list[dict], n: int, seed: int, exclude_images: set[str] = frozenset()
) -> list[dict]:
    """`n` questions, at most one per image, skipping `exclude_images`."""
    rng = random.Random(seed)
    pool = [s for s in scenes if s["objects"] and s["image_filename"] not in exclude_images]
    rng.shuffle(pool)
    out: list[dict] = []
    for scene in pool:
        if len(out) == n:
            break
        item = make_false_premise(scene, rng)
        if item is not None:
            out.append({
                "id": f"fp_{scene['image_index']:06d}",
                "image_filename": scene["image_filename"],
                **item,
            })
    if len(out) < n:
        raise ValueError(f"Only {len(out)} false-premise questions could be made, {n} requested")
    return out
