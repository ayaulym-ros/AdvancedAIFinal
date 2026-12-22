"""depth(bboxes): relative depth of image regions with Depth Anything V2.

SIGN CONVENTION: HIGHER VALUE = CLOSER TO THE CAMERA.
Depth Anything V2 (relative version) predicts inverse depth. Values are rescaled per image to
0..1 (0 = farthest point of this image, 1 = closest), so they can be compared within one image
but not between images, and they are not distances in metres.
"""
from __future__ import annotations

import tempfile
from functools import lru_cache
from typing import Any

import numpy as np
from PIL import Image

from vra.config import resolve_device
from vra.tools.base import BBox, Tool, ToolError, gpu_timer, parse_bbox

CONVENTION = "higher = closer to the camera"


@lru_cache(maxsize=1)
def load_depth_model(model_name: str, device: str):
    from transformers import AutoImageProcessor, AutoModelForDepthEstimation

    processor = AutoImageProcessor.from_pretrained(model_name)
    model = AutoModelForDepthEstimation.from_pretrained(model_name).to(device).eval()
    return processor, model


def median_depth(depth_map: np.ndarray, bbox: BBox) -> float:
    """Median inside the box. The median ignores the background pixels in the corners of the
    box as long as the object fills more than half of it."""
    x1, y1, x2, y2 = (int(round(v)) for v in bbox)
    region = depth_map[y1:max(y2, y1 + 1), x1:max(x2, x1 + 1)]
    return round(float(np.median(region)), 3)


class DepthTool(Tool):
    name = "depth"
    description = (
        "Estimate how close regions are to the camera. Returns one relative depth per bbox, "
        f"0 to 1, {CONVENTION}. Object A is in front of B if A's depth is higher."
    )
    args_schema = {
        "bboxes": {"type": "list of [x1, y1, x2, y2]", "required": True,
                   "description": "boxes taken from detect or count"},
    }

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg["depth"]
        self.device_setting = cfg["device"]

    def load(self) -> None:
        self.device = resolve_device(self.device_setting)
        self.device_setting = self.device
        self.processor, self.model = load_depth_model(self.cfg["model"], self.device)

    def _infer(self, image: Image.Image) -> tuple[np.ndarray, float]:
        """Raw depth map (H x W, higher = closer) and the GPU time. Tests override this."""
        import torch

        self.load()
        inputs = self.processor(images=image, return_tensors="pt").to(self.device)
        with torch.inference_mode(), gpu_timer(self.device) as timer:
            predicted = self.model(**inputs).predicted_depth  # (1, h, w)
            resized = torch.nn.functional.interpolate(
                predicted[:, None], size=(image.height, image.width),
                mode="bicubic", align_corners=False,
            )[0, 0]
        return resized.float().cpu().numpy(), timer["s"]

    def run(self, image: Image.Image, bboxes: Any = None, **_: Any) -> dict[str, Any]:
        if not isinstance(bboxes, (list, tuple)) or not bboxes:
            raise ToolError("'bboxes' must be a non-empty list of [x1, y1, x2, y2]")
        if all(isinstance(v, (int, float)) for v in bboxes) and len(bboxes) % 4 == 0:
            # A frequent VLM slip: [x1, y1, x2, y2, x1, ...] without the inner brackets.
            bboxes = [bboxes[i:i + 4] for i in range(0, len(bboxes), 4)]
        boxes = [parse_bbox(b, image, "bboxes") for b in bboxes]
        raw, gpu_time = self._infer(image)
        depth_map = (raw - raw.min()) / max(float(raw.max() - raw.min()), 1e-8)
        output: dict[str, Any] = {
            "depths": [
                {"bbox": [round(v) for v in b], "depth": median_depth(depth_map, b)} for b in boxes
            ],
            "convention": CONVENTION,
            "gpu_time_s": gpu_time,
        }
        if self.cfg.get("save_map"):
            with tempfile.NamedTemporaryFile(prefix="vra_depth_", suffix=".png", delete=False) as f:
                Image.fromarray((depth_map * 255).astype(np.uint8)).save(f, "PNG")
            output["map_path"] = f.name
        return output
