"""crop(bbox, padding): cut out a region so that the VLM can look at it in detail."""
from __future__ import annotations

import tempfile
from typing import Any

from PIL import Image

from vra.tools.base import Tool, ToolError, parse_bbox


class CropTool(Tool):
    name = "crop"
    description = (
        "Zoom in on one region. The enlarged crop is shown to you as an extra image in the next "
        "step. Use it to check the color, material, shape or size of an object."
    )
    args_schema = {
        "bbox": {"type": "[x1, y1, x2, y2]", "required": True, "description": "region to inspect"},
        "padding": {"type": "integer", "required": False,
                    "description": "extra pixels on each side"},
    }

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg["crop"]

    def run(self, image: Image.Image, bbox: Any = None, padding: Any = None, **_: Any) -> dict[str, Any]:
        x1, y1, x2, y2 = parse_bbox(bbox, image, "bbox")
        try:
            pad = self.cfg["padding"] if padding is None else max(0, int(padding))
        except (TypeError, ValueError):
            raise ToolError(f"'padding' must be an integer, got {padding!r}") from None
        box = (int(max(0, x1 - pad)), int(max(0, y1 - pad)),
               int(min(image.width, x2 + pad)), int(min(image.height, y2 + pad)))
        region = image.crop(box)
        # CLEVR objects can be 20 pixels wide. Enlarging gives the VLM more visual tokens.
        scale = self.cfg["min_side"] / min(region.size)
        if scale > 1:
            region = region.resize(
                (round(region.width * scale), round(region.height * scale)), Image.Resampling.BICUBIC
            )
        with tempfile.NamedTemporaryFile(prefix="vra_crop_", suffix=".png", delete=False) as f:
            region.save(f, "PNG")
        return {"bbox": list(box), "crop_path": f.name}
