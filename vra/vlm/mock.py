"""Scripted backend for tests: no model, no GPU, no download."""
from __future__ import annotations

from typing import Callable

from PIL import Image

from vra.vlm.base import VLMBackend, VLMResponse


class MockBackend(VLMBackend):
    """`script` is either a list of replies used in order, or a function prompt -> reply.
    Every call is recorded in `calls`, so tests can check what the VLM was shown."""

    def __init__(self, script: list[str] | Callable[[str], str]) -> None:
        super().__init__()
        self.script = script if callable(script) else list(script)
        self.calls: list[dict] = []

    def _generate(self, system: str, prompt: str, images: list[Image.Image]) -> VLMResponse:
        self.calls.append({"system": system, "prompt": prompt, "n_images": len(images)})
        if callable(self.script):
            text = self.script(prompt)
        elif self.script:
            text = self.script.pop(0)
        else:
            raise AssertionError("MockBackend ran out of scripted replies")
        return VLMResponse(text, input_tokens=len(prompt.split()), output_tokens=len(text.split()))
