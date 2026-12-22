"""Tool interface. A tool takes an image plus arguments and returns a JSON-serialisable dict."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from contextlib import contextmanager
from typing import Any

from PIL import Image

BBox = list[float]  # [x1, y1, x2, y2] in pixels, origin at the top-left corner


class ToolError(ValueError):
    """Bad arguments. The message is shown to the planner so that it can correct itself."""


class Tool(ABC):
    name: str
    description: str  # shown to the planner
    args_schema: dict[str, dict[str, Any]]  # arg name -> {type, required, description}

    @abstractmethod
    def run(self, image: Image.Image, **args: Any) -> dict[str, Any]:
        """Do the work. May include "gpu_time_s"; `__call__` adds "runtime_s"."""

    def load(self) -> None:
        """Load model weights now (they are otherwise loaded on first use)."""

    def __call__(self, image: Image.Image, **args: Any) -> dict[str, Any]:
        start = time.perf_counter()
        output = self.run(image, **args)
        output["runtime_s"] = round(time.perf_counter() - start, 4)
        return output


@contextmanager
def gpu_timer(device: str):
    """Time a block of GPU work. CUDA calls return before the work is finished, so we
    synchronise before reading the clock on both sides. Yields a dict filled on exit."""
    import torch

    sync = torch.cuda.synchronize if device.startswith("cuda") else (lambda *_: None)
    result = {"s": 0.0}
    sync(device)
    start = time.perf_counter()
    try:
        yield result
    finally:
        sync(device)
        result["s"] = time.perf_counter() - start


def parse_bbox(value: Any, image: Image.Image, arg: str) -> BBox:
    """Validate a bbox coming from the VLM and clip it to the image."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ToolError(f"'{arg}' must be [x1, y1, x2, y2], got {value!r}")
    try:
        x1, y1, x2, y2 = (float(v) for v in value)
    except (TypeError, ValueError):
        raise ToolError(f"'{arg}' must contain four numbers, got {value!r}") from None
    width, height = image.size
    x1, x2 = max(0.0, min(x1, width)), max(0.0, min(x2, width))
    y1, y2 = max(0.0, min(y1, height)), max(0.0, min(y2, height))
    if x2 - x1 < 1 or y2 - y1 < 1:
        raise ToolError(f"'{arg}'={value!r} is empty or outside the {width}x{height} image")
    return [x1, y1, x2, y2]


def iou(a: BBox, b: BBox) -> float:
    """Intersection over union of two boxes."""
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    area = lambda box: (box[2] - box[0]) * (box[3] - box[1])  # noqa: E731
    return inter / (area(a) + area(b) - inter)
