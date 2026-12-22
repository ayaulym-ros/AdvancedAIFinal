"""spatial(bbox_a, bbox_b): 2D relations between two boxes. Pure geometry, no model.

Only image-plane relations are computed. "In front of" and "behind" need the depth tool.
"""
from __future__ import annotations

from typing import Any

from PIL import Image

from vra.tools.base import BBox, Tool, parse_bbox


def box_relations(a: BBox, b: BBox) -> list[str]:
    """Relations of A with respect to B, from the box centres. y grows downwards in images."""
    ax, ay = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    bx, by = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    relations = []
    if ax != bx:
        relations.append("left_of" if ax < bx else "right_of")
    if ay != by:
        relations.append("above" if ay < by else "below")
    return relations


class SpatialTool(Tool):
    name = "spatial"
    description = (
        "Compare the 2D positions of two boxes. Returns the relations of A with respect to B: "
        "left_of or right_of, above or below. For front/behind use depth instead."
    )
    args_schema = {
        "bbox_a": {"type": "[x1, y1, x2, y2]", "required": True, "description": "box A"},
        "bbox_b": {"type": "[x1, y1, x2, y2]", "required": True, "description": "box B"},
    }

    def run(self, image: Image.Image, bbox_a: Any = None, bbox_b: Any = None, **_: Any) -> dict[str, Any]:
        a, b = parse_bbox(bbox_a, image, "bbox_a"), parse_bbox(bbox_b, image, "bbox_b")
        return {
            "bbox_a": [round(v) for v in a], "bbox_b": [round(v) for v in b],
            "a_relative_to_b": box_relations(a, b),
        }
