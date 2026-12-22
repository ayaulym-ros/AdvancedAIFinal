"""Working memory: everything the agent has learned about ONE question.

It is plain Python data. Nothing is learned or kept between questions. Tool outputs are stored
as they are (`tool_calls`) and also merged into a list of objects and relations, so that
"t1 found a red cube" and "t3 says the region at [..] has depth 0.8" end up on one line.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

from vra.data.normalize import ATTRIBUTE_VALUES
from vra.question import content_tokens
from vra.tools.base import BBox, iou

SAME_OBJECT_IOU = 0.7  # boxes overlapping more than this are treated as the same object
UNKNOWN_LABEL = "unlabeled region"


@dataclass
class ToolCall:
    id: int
    name: str
    args: dict[str, Any]
    output: dict[str, Any]
    runtime_s: float


@dataclass
class MemoryObject:
    id: str  # "o1", "o2", ...
    label: str  # the query that found it
    bbox: BBox
    score: float | None = None
    attributes: dict[str, str] = field(default_factory=dict)
    depth: float | None = None  # higher = closer to the camera


@dataclass
class Relation:
    subject: str
    relation: str  # left_of, right_of, above, below, in_front_of
    object: str
    source_call: int


@dataclass
class Contradiction:
    text: str
    after_call: int  # id of the last tool call when it was found (0 = before any call)


def attributes_from_label(label: str) -> dict[str, str]:
    """'small metal cube' -> {size: small, material: metal, shape: cube}.

    These are what the detector was ASKED for, not an independent measurement.
    """
    tokens = content_tokens(label)
    return {attr: v for attr, values in ATTRIBUTE_VALUES.items() for v in values if v in tokens}


@dataclass
class WorkingMemory:
    question: str
    plan: list[str] = field(default_factory=list)  # the planner's thoughts, in order
    tool_calls: list[ToolCall] = field(default_factory=list)
    objects: list[MemoryObject] = field(default_factory=list)
    relations: list[Relation] = field(default_factory=list)
    evidence: dict[str, list[int]] = field(default_factory=dict)  # claim -> tool call ids
    contradictions: list[Contradiction] = field(default_factory=list)
    verification_results: list[dict] = field(default_factory=list)
    revisions: list[dict] = field(default_factory=list)
    iteration: int = 0
    # Chronological log for debugging, the demo and the failure analysis. Never shown to the VLM.
    trace: list[dict] = field(default_factory=list)

    # ---------------------------------------------------------------- writing

    def log(self, event: str, **data: Any) -> None:
        self.trace.append({"event": event, "iteration": self.iteration, **data})

    def record_tool_call(self, name: str, args: dict, output: dict) -> ToolCall:
        call = ToolCall(len(self.tool_calls) + 1, name, args, output, output.get("runtime_s", 0.0))
        self.tool_calls.append(call)
        self._absorb(call)
        self.log("tool_call", id=call.id, tool=name, args=args, output=output)
        return call

    def record_evidence(self, claim: str, call_ids: list[int]) -> None:
        """Ids that do not exist are dropped: the planner sometimes cites imaginary calls."""
        known = {c.id for c in self.tool_calls}
        self.evidence[claim] = [i for i in call_ids if i in known]

    def record_rejection(self, answer: str, reason: str) -> None:
        """The verifier rejected a draft: store the contradiction and the revision."""
        self.contradictions.append(
            Contradiction(f'the draft answer "{answer}" was rejected: {reason}', len(self.tool_calls))
        )
        self.revisions.append(
            {"iteration": self.iteration, "rejected_answer": answer, "reason": reason}
        )
        self.log("revision", rejected_answer=answer, reason=reason)

    def _absorb(self, call: ToolCall) -> None:
        """Merge a tool output into the objects and relations."""
        out = call.output
        if "error" in out:
            return
        if call.name == "detect":
            for d in out["detections"]:
                self._add_object(d["label"], d["bbox"], d["score"])
        elif call.name == "count":
            for box in out["boxes"]:
                self._add_object(out["query"], box)
        elif call.name == "depth":
            measured = []
            for d in out["depths"]:
                obj = self.find_object(d["bbox"]) or self._add_object(UNKNOWN_LABEL, d["bbox"])
                obj.depth = d["depth"]
                if obj not in measured:
                    measured.append(obj)
            # Sorted chain (closest first): n-1 relations describe the order of n objects.
            measured.sort(key=lambda o: -o.depth)
            for front, back in zip(measured, measured[1:]):
                if front.depth > back.depth:
                    self._add_relation(front.id, "in_front_of", back.id, call.id)
        elif call.name == "spatial":
            a, b = (self.find_object(out[k]) or self._add_object(UNKNOWN_LABEL, out[k])
                    for k in ("bbox_a", "bbox_b"))
            for relation in out["a_relative_to_b"]:
                self._add_relation(a.id, relation, b.id, call.id)

    def _add_relation(self, a: str, relation: str, b: str, call_id: int) -> None:
        if not any((r.subject, r.relation, r.object) == (a, relation, b) for r in self.relations):
            self.relations.append(Relation(a, relation, b, call_id))

    def _add_object(self, label: str, bbox: BBox, score: float | None = None) -> MemoryObject:
        existing = self.find_object(bbox)
        if existing is not None:
            # Same place, so same object. Keep the more specific description.
            if existing.label == UNKNOWN_LABEL or len(content_tokens(label)) > len(
                content_tokens(existing.label)
            ):
                existing.label = label
            existing.attributes = {**attributes_from_label(label), **existing.attributes}
            existing.score = existing.score if existing.score is not None else score
            return existing
        obj = MemoryObject(f"o{len(self.objects) + 1}", label, bbox, score, attributes_from_label(label))
        self.objects.append(obj)
        return obj

    # ---------------------------------------------------------------- reading

    def find_object(self, bbox: BBox) -> MemoryObject | None:
        """The known object overlapping most with this box, if it overlaps enough."""
        best = max(self.objects, key=lambda o: iou(o.bbox, bbox), default=None)
        return best if best is not None and iou(best.bbox, bbox) >= SAME_OBJECT_IOU else None

    def crop_paths(self, latest_only: bool = False, limit: int = 2) -> list[str]:
        """Most recent crops, which are shown to the VLM as extra images."""
        calls = self.tool_calls[-1:] if latest_only else self.tool_calls
        return [c.output["crop_path"] for c in calls if "crop_path" in c.output][-limit:]

    def to_prompt_str(self, latest_only: bool = False) -> str:
        """Compact text for the VLM.

        latest_only=True is the "without memory" ablation (config E). The text is rebuilt from
        the last tool call alone, so no object, relation or thought from an earlier step can
        leak into it. Verifier feedback is kept only if it is the most recent event.
        """
        if latest_only:
            view = WorkingMemory(self.question)
            view.tool_calls = self.tool_calls[-1:]
            for call in view.tool_calls:
                view._absorb(call)
            view.contradictions = [
                c for c in self.contradictions[-1:] if c.after_call == len(self.tool_calls)
            ]
            return view.to_prompt_str()

        lines: list[str] = []
        if self.plan:
            lines += ["Your previous thoughts:"] + [f"- {t[:160]}" for t in self.plan[-3:]]
        if self.tool_calls:
            lines += ["Tool calls:"] + [
                f"- t{c.id}: {c.name}({json.dumps(c.args)}) -> {summarize_output(c)}"
                for c in self.tool_calls
            ]
        if self.objects:
            lines.append("Objects (bbox = [x1, y1, x2, y2]; depth: higher = closer):")
            for o in self.objects:
                extra = f", score {o.score:.2f}" if o.score is not None else ""
                extra += f", depth {o.depth:.2f}" if o.depth is not None else ""
                lines.append(f"- {o.id}: {o.label} {json.dumps(o.bbox)}{extra}")
        if self.relations:
            lines += ["Relations:"] + [
                f"- {r.subject} {r.relation} {r.object} (t{r.source_call})" for r in self.relations
            ]
        if self.contradictions:
            lines += ["Problems found by the verifier:"] + [f"- {c.text}" for c in self.contradictions]
        return "\n".join(lines) if lines else "(nothing yet)"

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict())


def summarize_output(call: ToolCall) -> str:
    """One line per call. Boxes are left out because the object list already shows them."""
    out = call.output
    if "error" in out:
        return f"ERROR: {out['error']}"
    if call.name == "detect":
        n = len(out["detections"])
        return f"{n} found" if n else "nothing found"
    if call.name == "count":
        return f"count = {out['count']}"
    if call.name == "depth":
        return ", ".join(f"{json.dumps(d['bbox'])}: {d['depth']:.2f}" for d in out["depths"])
    if call.name == "spatial":
        return "A is " + " and ".join(out["a_relative_to_b"] or ["at the same position as"]) + " B"
    if call.name == "crop":
        return "crop attached as an extra image"
    return json.dumps(out)
