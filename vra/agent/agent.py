"""The agent loop. Configs C, D and E are this class with different switches:

    C: use_verifier=False, use_memory=True
    D: use_verifier=True,  use_memory=True
    E: use_verifier=True,  use_memory=False
"""
from __future__ import annotations

import logging

from PIL import Image

from vra.agent.memory import WorkingMemory, summarize_output
from vra.agent.planner import Action, Planner
from vra.agent.verifier import Verifier
from vra.data.normalize import normalize_answer
from vra.result import RunResult
from vra.tools.registry import ToolRegistry
from vra.vlm.base import VLMBackend

log = logging.getLogger(__name__)


class Agent:
    def __init__(
        self, vlm: VLMBackend, registry: ToolRegistry, rules: str, max_iter: int = 5,
        use_memory: bool = True, use_verifier: bool = True,
        verifier_rules: list[str] | None = None,
    ) -> None:
        self.registry = registry
        self.max_iter = max_iter
        self.planner = Planner(vlm, registry, rules, use_memory)
        self.verifier = Verifier(vlm, registry, rules, verifier_rules) if use_verifier else None

    def _repeated_call(self, memory: WorkingMemory, action: Action) -> dict | None:
        """Refuse a call whose result the planner can already see. Tools are deterministic, so it
        would return the same thing again; without this the VLM tends to repeat itself until the
        steps run out. Config E is only told about its latest call: anything more would give it
        back part of the memory that the ablation removes."""
        visible = memory.tool_calls if self.planner.use_memory else memory.tool_calls[-1:]
        for call in visible:
            if (call.name, call.args) == (action.tool, action.args) and not call.output.get("repeated"):
                return {"error": f"not executed, t{call.id} was the same call and returned: "
                                 f"{summarize_output(call)}. Do something else or answer.",
                        "repeated": True, "runtime_s": 0.0}
        return None

    @staticmethod
    def _already_rejected(memory: WorkingMemory, answer: str) -> bool:
        """True if this answer was rejected before and no tool was called since. Verifying it again
        with the same evidence would only give the same verdict."""
        return any(
            normalize_answer(r["rejected_answer"]) == normalize_answer(answer)
            and c.after_call == len(memory.tool_calls)
            for r, c in zip(memory.revisions, memory.contradictions)
        )

    def run(self, image: Image.Image, question: str) -> RunResult:
        memory = WorkingMemory(question)
        initial: str | None = None  # the first draft
        final: str | None = None
        refused = 0  # repeated tool calls

        # A `for` loop over a fixed range: whatever the VLM replies, it ends after max_iter steps.
        for iteration in range(1, self.max_iter + 1):
            memory.iteration = iteration
            action = self.planner.next_action(image, memory, self.max_iter - iteration + 1)
            if action is None:
                break  # unreadable twice; decoding is greedy, so asking again would not help

            memory.plan.append(action.thought)
            memory.log("thought", text=action.thought, action=action.kind)

            if action.kind == "call_tool":
                output = self._repeated_call(memory, action) or self.registry.call(
                    action.tool, image, action.args)
                memory.record_tool_call(action.tool, action.args, output)
                if output.get("repeated"):
                    refused += 1
                    if refused == 2:
                        memory.log("stuck", reason="the planner keeps repeating a known tool call")
                        break
                continue

            # The planner proposes an answer.
            memory.record_evidence(f"answer: {action.answer}", action.evidence)
            memory.log("draft_answer", answer=action.answer, evidence=action.evidence)
            if initial is None:
                initial = action.answer
            if self._already_rejected(memory, action.answer):
                memory.log("stuck", reason="the same answer was rejected and there is no new evidence")
                break
            if self.verifier is None:
                final = action.answer
                break
            verdict = self.verifier.verify(image, memory, action.answer, action.thought)
            if verdict.supported:
                final = action.answer
                break
            hint = f" Suggested tool: {verdict.suggested_tool}." if verdict.suggested_tool else ""
            memory.record_rejection(action.answer, verdict.reason + hint)
            # ... and back to the planner, which now sees the problem.

        if final is None:  # out of steps, stuck, or unreadable replies
            final = self.planner.force_answer(image, memory)
            memory.log("forced_answer", answer=final)
            if initial is None:
                initial = final
        memory.log("final_answer", answer=final)

        result = RunResult(
            initial_answer=initial, final_answer=final, iterations=memory.iteration,
            memory=memory, verifier_triggered=bool(memory.revisions),
        )
        log.info("tool path: %s", " > ".join(result.tool_path) or "(no tools)")
        return result
