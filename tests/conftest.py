"""Shared fixtures. Nothing here (or in any test) loads or downloads a model."""
from __future__ import annotations

import json
import os

os.environ["HF_HUB_OFFLINE"] = "1"  # a test that tried to download something would fail loudly

import numpy as np
import pytest
from PIL import Image

from vra.config import load_config
from vra.tools.count import CountTool
from vra.tools.crop import CropTool
from vra.tools.depth import DepthTool
from vra.tools.detect import DetectTool
from vra.tools.registry import ToolRegistry
from vra.tools.spatial import SpatialTool

# The fake scene (200x100): a red cube on the left, a blue sphere on the right and closer.
RED_CUBE = [10, 20, 40, 50]
BLUE_SPHERE = [120, 40, 160, 80]
CANNED = {
    "red cube": [(RED_CUBE, 0.9)],
    "cube": [(RED_CUBE, 0.8)],
    "blue sphere": [(BLUE_SPHERE, 0.85)],
    "sphere": [(BLUE_SPHERE, 0.8)],
    "object": [(RED_CUBE, 0.7), (BLUE_SPHERE, 0.6)],
}


class FakeDetect(DetectTool):
    """The real post-processing with canned model output. Unknown queries find nothing."""

    def load(self) -> None:
        pass

    def _infer(self, image, query):
        return [(list(map(float, b)), s) for b, s in CANNED.get(query, [])], 0.01


class FakeDepth(DepthTool):
    def load(self) -> None:
        pass

    def _infer(self, image):
        # Depth grows from left to right, so the blue sphere is closer.
        return np.tile(np.linspace(0, 10, image.width), (image.height, 1)), 0.02


@pytest.fixture
def cfg() -> dict:
    cfg = load_config()
    cfg["device"] = "cpu"
    return cfg


@pytest.fixture
def registry(cfg) -> ToolRegistry:
    detector = FakeDetect(cfg)
    return ToolRegistry([detector, CountTool(detector), FakeDepth(cfg), CropTool(cfg), SpatialTool()])


@pytest.fixture
def image() -> Image.Image:
    return Image.new("RGB", (200, 100), "gray")


def call_tool(tool: str, thought: str = "look", **args) -> str:
    return json.dumps({"thought": thought, "action": "call_tool", "tool": tool, "args": args})


def answer(text, evidence=(), thought: str = "done") -> str:
    return json.dumps(
        {"thought": thought, "action": "answer", "answer": text, "evidence": list(evidence)}
    )


SUPPORTED = json.dumps({"supported": True, "reason": "ok", "suggested_tool": None})
REJECTED = json.dumps({"supported": False, "reason": "look closer", "suggested_tool": "crop"})
