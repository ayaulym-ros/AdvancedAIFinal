"""count(query): the number of detections returned by detect(query)."""
from __future__ import annotations

from typing import Any

from PIL import Image

from vra.tools.base import Tool
from vra.tools.detect import DetectTool


class CountTool(Tool):
    name = "count"
    description = "Count the objects matching a short description. Returns {count, boxes}."
    args_schema = {
        "query": {"type": "string", "required": True,
                  "description": "one object description, e.g. 'small metal sphere'"},
    }

    def __init__(self, detector: DetectTool) -> None:
        self.detector = detector

    def load(self) -> None:
        self.detector.load()

    def run(self, image: Image.Image, query: str = "", **_: Any) -> dict[str, Any]:
        result = self.detector.run(image, query=query)
        boxes = [d["bbox"] for d in result["detections"]]
        return {"query": result["query"], "count": len(boxes), "boxes": boxes,
                "gpu_time_s": result["gpu_time_s"]}
