"""Config A: the VLM alone. One call, no tools."""
from __future__ import annotations

from PIL import Image

from vra.agent.memory import WorkingMemory
from vra.agent.prompts import SYSTEM, final_answer_prompt
from vra.result import RunResult
from vra.vlm.base import VLMBackend


class StandaloneVLM:
    def __init__(self, vlm: VLMBackend, rules: str) -> None:
        self.vlm = vlm
        self.rules = rules

    def run(self, image: Image.Image, question: str) -> RunResult:
        memory = WorkingMemory(question, iteration=1)  # stays empty; it only holds the trace
        answer = self.vlm.generate(SYSTEM, final_answer_prompt(question, self.rules), [image]).text
        memory.log("final_answer", answer=answer)
        return RunResult(answer, answer, iterations=1, memory=memory)
