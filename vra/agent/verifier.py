"""The verifier: is the draft answer supported by what is in memory?

Two stages. (a) Rules compare the answer with the tool outputs. They are free and can be fully
explained. (b) Only if no rule objects, the VLM is asked to check its own answer.

The rules are conservative: when a rule does not clearly apply, it says nothing. They trust the
tools, so a wrong tool output can lead to the rejection of a correct answer.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from PIL import Image

from vra.agent.memory import MemoryObject, WorkingMemory
from vra.agent.parsing import ParseError, ask_json
from vra.agent.prompts import TOOL_CAUTION, VERIFIER
from vra.data.normalize import NO_SUCH_OBJECT, normalize_answer
from vra.question import content_tokens, is_plain_count, object_phrases, question_type
from vra.tools.base import BBox
from vra.tools.registry import ToolRegistry
from vra.tools.spatial import box_relations
from vra.vlm.base import VLMBackend

DEPTH_MARGIN = 0.02  # depth differences smaller than this are treated as "cannot tell"


@dataclass
class Verdict:
    supported: bool
    reason: str
    source: str  # which check decided: rule:count, rule:missing_object, rule:relation, vlm
    suggested_tool: str | None = None


# ------------------------------------------------------------------ rule 1: counts

def found_counts(memory: WorkingMemory) -> list[tuple[frozenset[str], int, int]]:
    """(query tokens, number found, call id) for every successful detect or count call."""
    out = []
    for c in memory.tool_calls:
        if "error" in c.output or c.name not in ("detect", "count"):
            continue
        n = c.output["count"] if c.name == "count" else len(c.output["detections"])
        out.append((content_tokens(c.output["query"]), n, c.id))
    return out


def check_count(memory: WorkingMemory, answer: str) -> Verdict | None:
    """Plain question ("How many red cubes are there?"): the answer must EQUAL the tool's count.
    Restricted question ("How many cubes are left of ...?"): the count of all cubes is only an
    UPPER BOUND. Questions with "or" add several groups, so they are not checked."""
    if question_type(memory.question) != "count" or not (phrases := object_phrases(memory.question)):
        return None
    claimed = "0" if normalize_answer(answer) == NO_SUCH_OBJECT else normalize_answer(answer)
    if not claimed.isdigit() or re.search(r"\bor\b", memory.question.lower()):
        return None
    target = content_tokens(phrases[0])
    matching = [(n, i) for tokens, n, i in found_counts(memory) if tokens == target]
    if not matching:
        return None
    n, call_id = matching[-1]  # the most recent measurement
    if is_plain_count(memory.question):
        if int(claimed) != n:
            return Verdict(False, f"the answer is {claimed}, but t{call_id} found {n} "
                                  f"'{phrases[0]}'", "rule:count", "count")
    elif int(claimed) > n:
        return Verdict(False, f"the answer is {claimed}, but t{call_id} found only {n} "
                              f"'{phrases[0]}' in the whole image", "rule:count", "count")
    return None


# ------------------------------------------------------------------ rule 2: missing objects

def missing_call(memory: WorkingMemory, phrase: str) -> int | None:
    """Id of the tool call showing that no object matches `phrase`, if there is one.

    Finding no "metal cylinder" also proves that there is no "large metal cylinder", hence the
    subset test. Finding a "cylinder" proves nothing about the large metal one. If the full
    description was found by any call, the object is not considered missing.
    """
    wanted = content_tokens(phrase)
    if not wanted:  # "thing", "object": too generic to be missing
        return None
    calls = found_counts(memory)
    if any(tokens == wanted and n > 0 for tokens, n, _ in calls):
        return None
    return next((i for tokens, n, i in calls if tokens and tokens <= wanted and n == 0), None)


def check_missing_object(memory: WorkingMemory, answer: str) -> Verdict | None:
    """If an object the question refers to was searched for and not found, the only supported
    answer is "no such object" (or "no" for "Is there a ...?")."""
    question, normalized = memory.question.lower(), normalize_answer(answer)
    kind = question_type(question)
    if normalized == NO_SUCH_OBJECT or kind == "count":  # check_count handles counting
        return None
    if kind == "yesno":
        # Only existence questions: "are there any red cubes ...?" must not be "yes".
        match = re.search(r"\b(?:is|are) there (.*)", question)
        phrases = object_phrases(match.group(1))[:1] if match else []
        expected, wrong = "no", normalized == "yes"
    else:
        phrases = object_phrases(question)
        expected, wrong = NO_SUCH_OBJECT, True
    for phrase in phrases:
        call_id = missing_call(memory, phrase)
        if call_id is not None and wrong:
            return Verdict(False, f"t{call_id} found no '{phrase}' in the image, so the answer "
                                  f"should be '{expected}' unless another tool call finds it",
                           "rule:missing_object", "detect")
    return None


# ------------------------------------------------------------------ rule 3: relations

_DIRECTION = re.compile(
    r"(?:to the |on the )?\b(?P<side>left|right)(?: side)? of\b|\b(?P<front>in front of)\b|\b(?P<behind>behind)\b"
)
_OPPOSITE = {"left": "right", "right": "left", "front": "behind", "behind": "front"}
Claim = tuple[str, str, str]  # (phrase A, direction, phrase B): "A is <direction> B"


def _claims_in_sentence(sentence: str) -> list[Claim]:
    """'The red cube is left of the ball' -> [('red cube', 'left', 'ball')]."""
    if re.search(r"\b(if|whether|not|no|cannot)\b|n't", sentence):
        return []  # hypothetical or negated: not an assertion
    claims = []
    for m in _DIRECTION.finditer(sentence):
        before, after = object_phrases(sentence[:m.start()]), object_phrases(sentence[m.end():])
        if before and after:
            direction = m["side"] or ("front" if m["front"] else "behind")
            claims.append((before[-1], direction, after[0]))
    return claims


def relation_claims(question: str, answer: str, thought: str) -> list[Claim]:
    """Relations asserted by the draft, from its text and from how it answers the question."""
    claims = []
    for sentence in re.split(r"[.;!?\n]", f"{thought}. {answer}".lower()):
        claims += _claims_in_sentence(sentence)
    q, normalized = question.lower(), normalize_answer(answer)
    phrases = object_phrases(q)
    if len(phrases) == 2:
        # "Is the cube left of the ball?" + yes/no
        simple = re.match(r"(is|are) the ", q) and "same" not in q and " or " not in q
        asked = _claims_in_sentence(q) if simple else []
        if len(asked) == 1 and normalized in ("yes", "no"):
            a, direction, b = asked[0]
            claims.append((a, direction if normalized == "yes" else _OPPOSITE[direction], b))
        # "Is the cube left or right of the ball?" + "left"
        bare = normalized.replace("in front", "front").split(" of")[0]
        if bare in _OPPOSITE and bare in q:
            claims.append((phrases[0], bare, phrases[1]))
    return claims


def _unique_object(memory: WorkingMemory, phrase: str) -> MemoryObject | None:
    """The only object in memory with this description; None if there are zero or several."""
    wanted = content_tokens(phrase)
    found = [o for o in memory.objects if wanted and wanted <= content_tokens(o.label)]
    return found[0] if len(found) == 1 else None


def measured_direction(a: MemoryObject, b: MemoryObject, axis: str) -> str | None:
    if axis == "horizontal":
        relations = box_relations(a.bbox, b.bbox)  # the same function as the spatial tool
        return "left" if "left_of" in relations else "right" if "right_of" in relations else None
    if a.depth is None or b.depth is None or abs(a.depth - b.depth) < DEPTH_MARGIN:
        return None
    return "front" if a.depth > b.depth else "behind"


def check_relations(memory: WorkingMemory, answer: str, thought: str) -> Verdict | None:
    """left/right claims must agree with the boxes, front/behind claims with the depths."""
    for phrase_a, claimed, phrase_b in relation_claims(memory.question, answer, thought):
        a, b = _unique_object(memory, phrase_a), _unique_object(memory, phrase_b)
        if a is None or b is None or a is b:
            continue
        axis = "horizontal" if claimed in ("left", "right") else "depth"
        measured = measured_direction(a, b, axis)
        if measured is not None and measured != claimed:
            return Verdict(
                False, f"the answer implies that '{phrase_a}' is {claimed} relative to '{phrase_b}', "
                       f"but the tools measured {measured}",
                "rule:relation", "spatial" if axis == "horizontal" else "depth")
    return None


# ------------------------------------------------------------------ the verifier

# Tried in this order; the first rule that objects decides. Every rule has the signature
# (memory, answer, thought) -> Verdict or None.
RULES = {
    "count": lambda memory, answer, thought: check_count(memory, answer),
    "missing_object": lambda memory, answer, thought: check_missing_object(memory, answer),
    "relation": check_relations,
}


class Verifier:
    def __init__(
        self, vlm: VLMBackend, registry: ToolRegistry, rules: str,
        enabled_rules: list[str] | None = None,
    ) -> None:
        self.vlm = vlm
        self.registry = registry
        self.rules = rules  # the answer-format text for the prompt, not the checks
        self.checks = [RULES[name] for name in (RULES if enabled_rules is None else enabled_rules)]

    def verify(
        self, image: Image.Image, memory: WorkingMemory, answer: str, thought: str = ""
    ) -> Verdict:
        objections = (check(memory, answer, thought) for check in self.checks)  # lazy
        verdict = next((v for v in objections if v is not None), None)
        if verdict is None:
            verdict = self._self_check(image, memory, answer)
        record = {"iteration": memory.iteration, "answer": answer, **asdict(verdict)}
        memory.verification_results.append(record)
        memory.log("verification", **{k: v for k, v in record.items() if k != "iteration"})
        return verdict

    def _self_check(self, image: Image.Image, memory: WorkingMemory, answer: str) -> Verdict:
        # The verifier always reads the full memory, also in config E: E removes the memory of
        # the PLANNER, and changing two things at once would make the ablation meaningless.
        crops = [Image.open(p).convert("RGB") for p in memory.crop_paths()]
        prompt = VERIFIER.format(
            question=memory.question, answer=answer, memory=memory.to_prompt_str(),
            answer_rules=self.rules, caution=TOOL_CAUTION, tool_names=", ".join(self.registry.tools),
        )
        verdict = ask_json(
            self.vlm, prompt, [image] + crops, "supported", self._validate,
            lambda reply, error: memory.log("parse_failure", who="verifier", reply=reply, error=error),
        )
        # An unreadable verdict is no evidence against the answer, so the answer is kept.
        return verdict or Verdict(True, "the self-check gave no readable verdict", "vlm:unreadable")

    def _validate(self, data: dict) -> Verdict:
        supported = data.get("supported")
        if isinstance(supported, str) and supported.lower() in ("true", "false"):
            supported = supported.lower() == "true"
        if not isinstance(supported, bool):
            raise ParseError('"supported" must be true or false')
        tool = data.get("suggested_tool")
        return Verdict(supported, str(data.get("reason") or ""), "vlm",
                       tool if tool in self.registry.tools else None)
