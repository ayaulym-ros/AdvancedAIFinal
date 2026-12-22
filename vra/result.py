"""What every configuration (A-E) returns for one question."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from vra.agent.memory import WorkingMemory

MAX_IMAGE_SIDE = 1280  # larger uploads (demo) are shrunk; CLEVR images are 480x320


@dataclass
class RunResult:
    initial_answer: str  # first draft, before any verification
    final_answer: str
    iterations: int
    memory: WorkingMemory
    verifier_triggered: bool = False  # the verifier rejected at least one draft
    tool_path: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.tool_path = [c.name for c in self.memory.tool_calls]


def load_image(source: str | Path | Image.Image) -> Image.Image:
    image = source if isinstance(source, Image.Image) else Image.open(source)
    image = image.convert("RGB")
    image.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE))  # keeps the aspect ratio, never enlarges
    return image
