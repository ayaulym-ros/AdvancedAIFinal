"""Config B: detect -> count -> depth -> spatial for every question, then one VLM call.

The order never depends on the question. Only the detection queries do: they are the object
phrases found by a word-list heuristic. `crop` is not part of the pipeline, because choosing
what to zoom in on is a decision, and this baseline makes none.
"""
from __future__ import annotations

from itertools import combinations

from PIL import Image

from vra.agent.memory import WorkingMemory
from vra.agent.prompts import SYSTEM, final_answer_prompt
from vra.question import object_phrases
from vra.result import RunResult
from vra.tools.registry import ToolRegistry
from vra.vlm.base import VLMBackend


class FixedPipeline:
    def __init__(
        self, vlm: VLMBackend, registry: ToolRegistry, rules: str,
        max_objects: int = 8, max_pairs: int = 6,
    ) -> None:
        self.vlm = vlm
        self.registry = registry
        self.rules = rules
        self.max_objects = max_objects
        self.max_pairs = max_pairs

    def run(self, image: Image.Image, question: str) -> RunResult:
        memory = WorkingMemory(question, iteration=1)

        def call(tool: str, args: dict) -> None:
            memory.record_tool_call(tool, args, self.registry.call(tool, image, args))

        phrases = object_phrases(question) or ["object"]
        for phrase in phrases:
            call("detect", {"query": phrase})
        for phrase in phrases:
            call("count", {"query": phrase})
        objects = sorted(memory.objects, key=lambda o: -(o.score or 0))[: self.max_objects]
        # With no detections there is nothing to measure, so depth and spatial are skipped.
        if objects:
            call("depth", {"bboxes": [o.bbox for o in objects]})
        for a, b in list(combinations(objects, 2))[: self.max_pairs]:
            call("spatial", {"bbox_a": a.bbox, "bbox_b": b.bbox})

        prompt = final_answer_prompt(question, self.rules, memory.to_prompt_str())
        answer = self.vlm.generate(SYSTEM, prompt, [image]).text
        memory.log("final_answer", answer=answer)
        return RunResult(answer, answer, iterations=1, memory=memory)
