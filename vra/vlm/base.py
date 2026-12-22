"""The interface every vision-language model backend implements."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass

from PIL import Image


@dataclass
class VLMResponse:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0
    gpu_time_s: float = 0.0
    latency_s: float = 0.0


@dataclass
class Usage:
    """Totals since the last reset. The runner resets it before each question."""
    num_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    gpu_time_s: float = 0.0


class VLMBackend(ABC):
    """To add an API backend: subclass this, implement `_generate`, set gpu_time_s to 0, and add
    a branch to `build_backend`. Nothing else in the code depends on the concrete backend."""

    def __init__(self) -> None:
        self.usage = Usage()

    @abstractmethod
    def _generate(self, system: str, prompt: str, images: list[Image.Image]) -> VLMResponse:
        """One stateless, deterministic (greedy) generation."""

    def load(self) -> None:
        """Load weights now instead of on the first call."""

    def generate(self, system: str, prompt: str, images: list[Image.Image]) -> VLMResponse:
        start = time.perf_counter()
        response = self._generate(system, prompt, images)
        response.latency_s = time.perf_counter() - start
        self.usage.num_calls += 1
        self.usage.input_tokens += response.input_tokens
        self.usage.output_tokens += response.output_tokens
        self.usage.gpu_time_s += response.gpu_time_s
        return response

    def reset_usage(self) -> None:
        self.usage = Usage()


def build_backend(cfg: dict) -> VLMBackend:
    kind = cfg["vlm"]["backend"]
    if kind == "qwen":
        from vra.vlm.qwen import LocalQwenBackend

        return LocalQwenBackend(cfg)
    # Extension point: `if kind == "my_api": return MyApiBackend(cfg)`
    raise ValueError(f"Unknown VLM backend '{kind}'")
