import json

import numpy as np
import pytest
from PIL import Image

from tests.conftest import BLUE_SPHERE, RED_CUBE
from vra.tools.base import iou
from vra.tools.depth import median_depth
from vra.tools.detect import drop_large_boxes, non_max_suppression
from vra.tools.spatial import box_relations


def test_every_tool_returns_json_with_runtime(registry, image):
    calls = {
        "detect": {"query": "red cube"}, "count": {"query": "object"},
        "depth": {"bboxes": [RED_CUBE, BLUE_SPHERE]}, "crop": {"bbox": RED_CUBE},
        "spatial": {"bbox_a": RED_CUBE, "bbox_b": BLUE_SPHERE},
    }
    assert set(calls) == set(registry.tools)
    for name, args in calls.items():
        out = registry.call(name, image, args)
        assert "error" not in out
        assert out["runtime_s"] >= 0
        json.dumps(out)


def test_count_matches_detections(registry, image):
    assert registry.call("count", image, {"query": "object"})["count"] == 2
    assert registry.call("count", image, {"query": "green cylinder"})["count"] == 0


def test_depth_higher_means_closer(registry, image):
    out = registry.call("depth", image, {"bboxes": [RED_CUBE, BLUE_SPHERE]})
    far, near = (d["depth"] for d in out["depths"])
    assert 0 <= far < near <= 1
    assert "higher = closer" in out["convention"]


def test_depth_accepts_boxes_without_inner_brackets(registry, image):
    out = registry.call("depth", image, {"bboxes": RED_CUBE + BLUE_SPHERE})
    assert [d["bbox"] for d in out["depths"]] == [RED_CUBE, BLUE_SPHERE]


def test_median_depth_ignores_outliers():
    depth_map = np.full((10, 10), 0.5)
    depth_map[0, :] = 1.0
    assert median_depth(depth_map, [0, 0, 10, 10]) == 0.5


def test_crop_pads_clips_and_enlarges(registry, image):
    out = registry.call("crop", image, {"bbox": [0, 0, 20, 20], "padding": 10})
    assert out["bbox"] == [0, 0, 30, 30]
    assert min(Image.open(out["crop_path"]).size) == 224


def test_spatial_relations():
    assert box_relations(RED_CUBE, BLUE_SPHERE) == ["left_of", "above"]
    assert box_relations(BLUE_SPHERE, RED_CUBE) == ["right_of", "below"]
    assert box_relations(RED_CUBE, RED_CUBE) == []


def test_nms_and_large_box_filter():
    dets = [{"bbox": [0, 0, 10, 10], "score": 0.5}, {"bbox": [0, 0, 10, 11], "score": 0.9},
            {"bbox": [50, 50, 60, 60], "score": 0.4}]
    assert [d["score"] for d in non_max_suppression(dets, 0.5)] == [0.9, 0.4]
    assert drop_large_boxes([{"bbox": [0, 0, 100, 95], "score": 1}], (100, 100), 0.8) == []
    assert iou([0, 0, 10, 10], [20, 20, 30, 30]) == 0


@pytest.mark.parametrize("name, args", [
    ("fly", {}), ("detect", {}), ("detect", {"query": ""}), ("detect", {"query": "x", "foo": 1}),
    ("depth", {"bboxes": []}), ("depth", {"bboxes": ["o1"]}), ("crop", {"bbox": [5, 5, 5, 5]}),
    ("crop", {"bbox": [0, 0, 9, 9], "padding": "big"}),
    ("spatial", {"bbox_a": RED_CUBE, "bbox_b": [1, 2, "x", 4]}),
])
def test_planner_mistakes_become_error_messages(registry, image, name, args):
    assert "error" in registry.call(name, image, args)


def test_registry_description_lists_every_tool_and_argument(registry):
    text = registry.describe()
    for tool in registry.tools.values():
        assert tool.name in text
        assert all(arg in text for arg in tool.args_schema)


# ------------------------------------------------------------------ attribute check with the VLM

def _checked_detector(cfg, replies):
    """FakeDetect with the attribute check on; the mock VLM answers by prompt."""
    from tests.conftest import FakeDetect
    from vra.vlm.mock import MockBackend

    cfg = {**cfg, "detection": {**cfg["detection"], "verify_with_vlm": True}}
    vlm = MockBackend(replies)
    return FakeDetect(cfg, vlm), vlm


def test_vlm_check_keeps_only_confirmed_boxes(cfg, image):
    # Candidates for "red cube": its own box plus both "object" boxes (merged by NMS) = 2.
    # The VLM confirms the first one it is shown and rejects the second.
    detector, vlm = _checked_detector(cfg, ["Yes.", "no"])
    out = detector.run(image, query="red cube")
    assert out["candidates_checked"] == 2
    assert [d["bbox"] for d in out["detections"]] == [[10, 20, 40, 50]]
    assert len(vlm.calls) == 2 and all(c["n_images"] == 2 for c in vlm.calls)
    assert "red cube" in vlm.calls[0]["prompt"]


def test_vlm_check_can_find_nothing(cfg, image):
    # An absent object: Grounding DINO returns boxes, the VLM rejects them all.
    detector, _ = _checked_detector(cfg, lambda prompt: "no")
    assert detector.run(image, query="cyan cube")["detections"] == []


def test_vlm_check_skips_generic_queries(cfg, image):
    detector, vlm = _checked_detector(cfg, [])  # any VLM call would fail
    assert len(detector.run(image, query="object")["detections"]) == 2
    assert vlm.calls == []


def test_detect_results_are_cached_per_image(cfg, image):
    detector, vlm = _checked_detector(cfg, lambda prompt: "yes")
    first = detector.run(image, query="red cube")
    first["detections"].clear()  # callers may modify their copy
    again = detector.run(image, query="red cube")
    assert len(again["detections"]) == 2 and len(vlm.calls) == 2
    other = image.copy()
    detector.run(other, query="red cube")  # a new image is checked again
    assert len(vlm.calls) == 4


def test_check_is_off_without_vlm_or_switch(cfg, image):
    from tests.conftest import FakeDetect
    from vra.vlm.mock import MockBackend

    off = {**cfg, "detection": {**cfg["detection"], "verify_with_vlm": False}}
    assert FakeDetect(off, MockBackend([])).vlm is None
    assert FakeDetect(cfg).vlm is None


def test_check_views_shapes(image):
    from vra.tools.detect import check_views

    marked, close = check_views(image, [10, 20, 40, 50])
    assert marked.size == image.size
    assert min(close.size) >= 224
