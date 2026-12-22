"""detect(query): open-vocabulary object detection with Grounding DINO, optionally followed by an
attribute check with the VLM.

Why the check: on CLEVR, Grounding DINO finds objects reliably but largely ignores the color,
size, material and even shape words of a query ("cyan cube" returns every object). So, when
`detection.verify_with_vlm` is on, Grounding DINO only PROPOSES candidate boxes (for the query and
for a generic query such as "object"), and the VLM confirms each one by looking at the image with
the box drawn on it plus an enlarged close-up. Only confirmed boxes are returned. The VLM calls
made here are counted in the question's VLM usage like every other call.
"""
from __future__ import annotations

import copy
from functools import lru_cache
from typing import Any

from PIL import Image, ImageDraw

from vra.config import resolve_device
from vra.question import content_tokens
from vra.tools.base import BBox, Tool, ToolError, gpu_timer, iou


@lru_cache(maxsize=1)
def load_grounding_dino(model_name: str, device: str):
    """Loaded on first use, then shared by every caller in this process."""
    from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor

    processor = AutoProcessor.from_pretrained(model_name)
    model = AutoModelForZeroShotObjectDetection.from_pretrained(model_name).to(device).eval()
    return processor, model


def non_max_suppression(detections: list[dict], iou_threshold: float) -> list[dict]:
    """Keep the best-scoring box of every group of strongly overlapping boxes."""
    kept: list[dict] = []
    for det in sorted(detections, key=lambda d: -d["score"]):
        if all(iou(det["bbox"], k["bbox"]) < iou_threshold for k in kept):
            kept.append(det)
    return kept


def drop_large_boxes(detections: list[dict], size: tuple[int, int], max_area: float) -> list[dict]:
    """Remove boxes that cover nearly the whole image: Grounding DINO sometimes returns the
    entire scene as one 'object'."""
    limit = max_area * size[0] * size[1]
    area = lambda b: (b[2] - b[0]) * (b[3] - b[1])  # noqa: E731
    return [d for d in detections if area(d["bbox"]) <= limit]


def check_views(image: Image.Image, bbox: BBox, padding: int = 8, min_side: int = 224
                ) -> list[Image.Image]:
    """The two images the VLM sees to check one candidate: the full image with the box drawn in
    red (keeps the context needed for "small"/"large") and an enlarged close-up of the box."""
    x1, y1, x2, y2 = bbox
    marked = image.copy()
    ImageDraw.Draw(marked).rectangle([x1 - 3, y1 - 3, x2 + 3, y2 + 3], outline=(255, 0, 0), width=3)
    close = image.crop((max(0, x1 - padding), max(0, y1 - padding),
                        min(image.width, x2 + padding), min(image.height, y2 + padding)))
    scale = min_side / max(1, min(close.size))
    if scale > 1:
        close = close.resize((round(close.width * scale), round(close.height * scale)),
                             Image.Resampling.BICUBIC)
    return [marked, close]


class DetectTool(Tool):
    name = "detect"
    description = (
        "Find all objects matching a short description. "
        "Returns a list of {label, bbox, score}; an empty list means nothing was found."
    )
    args_schema = {
        "query": {"type": "string", "required": True,
                  "description": "one object description, e.g. 'red cube'"},
    }

    def __init__(self, cfg: dict, vlm: Any = None) -> None:
        self.cfg = cfg["detection"]
        self.device_setting = cfg["device"]
        # The attribute check needs a VLM; without one (e.g. in most tests) it is skipped.
        self.vlm = vlm if self.cfg.get("verify_with_vlm", False) else None
        # Results for the current image. Tools are deterministic, and the agent often calls
        # detect and count with the same query, so the VLM check is not paid for twice.
        self._cache_image: Image.Image | None = None
        self._cache: dict[str, dict] = {}

    def load(self) -> None:
        self.device = resolve_device(self.device_setting)
        self.device_setting = self.device  # resolve "auto" only once
        self.processor, self.model = load_grounding_dino(self.cfg["model"], self.device)

    def _infer(self, image: Image.Image, query: str) -> tuple[list[tuple[BBox, float]], float]:
        """Raw (bbox, score) pairs and the GPU time. Tests override this method."""
        import torch

        self.load()
        # Grounding DINO expects lower-case phrases that end with a full stop.
        inputs = self.processor(images=image, text=f"{query}.", return_tensors="pt").to(self.device)
        with torch.inference_mode(), gpu_timer(self.device) as timer:
            outputs = self.model(**inputs)
        result = self.processor.post_process_grounded_object_detection(
            outputs, inputs.input_ids,
            threshold=self.cfg["box_threshold"], text_threshold=self.cfg["text_threshold"],
            target_sizes=[(image.height, image.width)],
        )[0]
        return list(zip(result["boxes"].tolist(), result["scores"].tolist())), timer["s"]

    def _propose(self, image: Image.Image, query: str) -> tuple[list[dict], float]:
        """Grounding DINO boxes for `query`, after size filtering and NMS."""
        raw, gpu_time = self._infer(image, query)
        detections = [
            {"label": query, "bbox": [round(v) for v in box], "score": round(score, 3)}
            for box, score in raw
        ]
        detections = drop_large_boxes(detections, image.size, self.cfg["max_box_area"])
        return non_max_suppression(detections, self.cfg["nms_iou"]), gpu_time

    def _confirm(self, image: Image.Image, query: str, bbox: BBox) -> bool:
        from vra.agent.prompts import ATTRIBUTE_CHECK, SYSTEM

        reply = self.vlm.generate(SYSTEM, ATTRIBUTE_CHECK.format(query=query),
                                  check_views(image, bbox)).text
        return reply.strip().lower().startswith("yes")

    def run(self, image: Image.Image, query: str = "", **_: Any) -> dict[str, Any]:
        query = str(query).lower().strip(" .")
        if not query:
            raise ToolError("'query' must be a non-empty string")
        if image is not self._cache_image:
            self._cache_image, self._cache = image, {}
        if query not in self._cache:
            self._cache[query] = self._detect(image, query)
        return copy.deepcopy(self._cache[query])

    def _detect(self, image: Image.Image, query: str) -> dict[str, Any]:
        detections, gpu_time = self._propose(image, query)
        # A generic query ("object", "thing") has nothing to check.
        if self.vlm is None or not content_tokens(query):
            return {"query": query, "detections": detections, "gpu_time_s": gpu_time}
        generic, generic_time = self._propose(image, self.cfg.get("candidate_query", "object"))
        candidates = non_max_suppression(
            detections + [{**d, "label": query} for d in generic], self.cfg["nms_iou"])
        confirmed = [d for d in candidates if self._confirm(image, query, d["bbox"])]
        return {"query": query, "detections": confirmed, "candidates_checked": len(candidates),
                "gpu_time_s": gpu_time + generic_time}
