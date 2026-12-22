"""The planner: one VLM call that decides the next step."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from PIL import Image

from vra.agent.memory import WorkingMemory
from vra.agent.parsing import ParseError, ask_json
from vra.agent.prompts import PLANNER, SYSTEM, TOOL_CAUTION, final_answer_prompt
from vra.tools.registry import ToolRegistry
from vra.vlm.base import VLMBackend


@dataclass
class Action:
    kind: str  # "call_tool" or "answer"
    thought: str = ""
    tool: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    answer: str = ""
    evidence: list[int] = field(default_factory=list)


def answer_to_str(value: Any) -> str:
    if isinstance(value, bool):  # {"answer": true}
        return "yes" if value else "no"
    return str(value).strip()


class Planner:
    def __init__(
        self, vlm: VLMBackend, registry: ToolRegistry, rules: str, use_memory: bool = True
    ) -> None:
        self.vlm = vlm
        self.registry = registry
        self.rules = rules
        self.use_memory = use_memory  # False = config E: only the latest tool result is visible

    def _context(self, image: Image.Image, memory: WorkingMemory) -> tuple[str, list[Image.Image]]:
        """The text and the images the planner may see. Config E is enforced here and only here."""
        latest_only = not self.use_memory
        crops = [Image.open(p).convert("RGB") for p in memory.crop_paths(latest_only)]
        return memory.to_prompt_str(latest_only), [image] + crops

    def next_action(
        self, image: Image.Image, memory: WorkingMemory, steps_left: int
    ) -> Action | None:
        """The next action, or None if the VLM failed twice to produce valid JSON."""
        text, images = self._context(image, memory)
        prompt = PLANNER.format(
            question=memory.question, tools=self.registry.describe(), memory=text,
            steps_left=steps_left, answer_rules=self.rules,
            caution=TOOL_CAUTION,
        )
        return ask_json(
            self.vlm, prompt, images, "action", self._validate,
            lambda reply, error: memory.log("parse_failure", who="planner", reply=reply, error=error),
        )

    def _validate(self, data: dict) -> Action:
        action = data.get("action")
        thought = str(data.get("thought") or "")
        if action in self.registry.tools:  # common slip: {"action": "detect", "args": ...}
            data = {**data, "tool": action}
            action = "call_tool"
        if action == "call_tool":
            args = data.get("args") or {}
            if not data.get("tool") or not isinstance(args, dict):
                raise ParseError('"call_tool" needs "tool" (a name) and "args" (an object)')
            # Another common slip: {"action": "count", "query": "cube"}, without "args".
            tool = self.registry.tools.get(str(data["tool"]))
            if tool is not None:
                args = {**{k: data[k] for k in tool.args_schema if k in data}, **args}
            # An unknown tool name is not a parse error: the registry reports it to the planner.
            return Action("call_tool", thought, tool=str(data["tool"]), args=args)
        if action == "answer":
            if data.get("answer") in (None, ""):
                raise ParseError('"answer" must not be empty')
            cited = data.get("evidence") or []
            cited = cited if isinstance(cited, list) else [cited]
            ids = [int(m.group()) for c in cited if (m := re.search(r"\d+", str(c)))]  # 1 or "t1"
            return Action("answer", thought, answer=answer_to_str(data["answer"]), evidence=ids)
        raise ParseError('"action" must be "call_tool" or "answer"')

    def force_answer(self, image: Image.Image, memory: WorkingMemory) -> str:
        """Plain-text answer, used when the steps run out or the JSON cannot be parsed."""
        text, images = self._context(image, memory)
        prompt = final_answer_prompt(memory.question, self.rules, text)
        return self.vlm.generate(SYSTEM, prompt, images).text
