"""Answer normalisation, shared by every configuration so that scoring is identical.

The order of the rules matters and is explained inline in `normalize_answer`.
"""
from __future__ import annotations

import re

NO_SUCH_OBJECT = "no such object"

# CLEVR's closed vocabulary. Its questions use synonyms ("big shiny block") while its
# answers always use the canonical word ("large metal cube").
COLORS = ("gray", "red", "blue", "green", "brown", "purple", "cyan", "yellow")
SIZES = ("small", "large")
MATERIALS = ("rubber", "metal")
SHAPES = ("cube", "sphere", "cylinder")
ATTRIBUTE_VALUES = {"color": COLORS, "size": SIZES, "material": MATERIALS, "shape": SHAPES}

SYNONYMS = {
    "grey": "gray",
    "big": "large",
    "tiny": "small", "little": "small",
    "metallic": "metal", "shiny": "metal",
    "matte": "rubber",
    "cubes": "cube", "block": "cube", "blocks": "cube",
    "spheres": "sphere", "ball": "sphere", "balls": "sphere",
    "cylinders": "cylinder",
}
NUMBER_WORDS = {
    w: str(i)
    for i, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve".split()
    )
}
YES_WORDS = {"yes", "yeah", "yep", "true", "correct"}
NO_WORDS = {"no", "nope", "false", "incorrect"}

_VALUE_WORDS = {v for values in ATTRIBUTE_VALUES.values() for v in values}

_ABSTENTION = re.compile(
    r"no such|\bthere (?:is|are|was|were) (?:no|not)\b|\bthere (?:isnt|arent)\b"
    r"|\bnot (?:present|visible|found|there|exist|in the (?:image|picture|scene))\b"
    r"|\b(?:doesnt|dont|didnt) exist\b|\bnonexistent\b|\bnone\b"
    r"|\b(?:cannot|cant|could not|couldnt) (?:find|see|be found)\b"
    # "no red cube", "no matching object is visible" (but not a bare "no")
    r"|^no (?:\w+ )*(?:objects?|things?|cube|sphere|cylinder)\b"
)


def canonical_word(word: str) -> str:
    """Map a CLEVR synonym or plural to its canonical form ('blocks' -> 'cube')."""
    word = word.lower()
    return SYNONYMS.get(word, word)


def normalize_answer(answer: object) -> str:
    """Map a free-text answer to a canonical short string.

    'Three.' -> '3'; 'It is metallic' -> 'metal'; 'There is no red cube' -> 'no such object'
    """
    text = str(answer if answer is not None else "").lower()
    text = re.sub(r"['’]", "", text)  # isn't -> isnt, so contractions stay one word
    had_comma_after_no = re.match(r"\s*no\s*[,.;:]", text) is not None
    text = re.sub(r"[^\w\s]", " ", text)
    words = [NUMBER_WORDS.get(w, canonical_word(w)) for w in text.split()]
    if not words:
        return ""
    text = " ".join(words)

    # 1. "No, ..." is an explicit yes/no answer followed by an explanation, so it wins
    #    over the abstention phrases, unless the explanation itself says "no such object".
    if had_comma_after_no and "no such object" not in text:
        return "no"
    # 2. Abstention, before yes/no: "no such object" also starts with "no".
    if _ABSTENTION.search(text):
        return NO_SUCH_OBJECT
    # 3. Yes / no.
    if words[0] in YES_WORDS:
        return "yes"
    if words[0] in NO_WORDS:
        return "no"
    # 4. A sentence containing exactly ONE possible answer value is reduced to it. With two
    #    or more ("3 cube", "red cube") we do not guess: the text is left as it is.
    if len(words) > 1:
        values = {w for w in words if w in _VALUE_WORDS or w.isdigit()}
        if len(values) == 1:
            return values.pop()
        words = [w for w in words if w not in ("a", "an", "the")] or words
    return " ".join(words)


def is_abstention(answer: object) -> bool:
    return normalize_answer(answer) == NO_SUCH_OBJECT


def is_correct(prediction: object, ground_truth: object) -> bool:
    """Exact match after normalisation.

    One equivalence is added: "none" is a valid way to say 0, so an abstention is accepted
    when the ground truth is 0 (only counting questions have a numeric ground truth).
    """
    pred, gt = normalize_answer(prediction), normalize_answer(ground_truth)
    if gt == "0" and pred == NO_SUCH_OBJECT:
        return True
    return pred != "" and pred == gt
