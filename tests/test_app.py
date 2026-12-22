from tests.conftest import BLUE_SPHERE, RED_CUBE, SUPPORTED, answer, call_tool
from vra.agent.agent import Agent
from vra.app import build_demo, render
from vra.vlm.mock import MockBackend


def test_render_shows_every_step(registry, image):
    registry.tools["depth"].cfg = {"save_map": True}
    agent = Agent(MockBackend([
        call_tool("detect", query="cube"), call_tool("count", query="object"),
        call_tool("depth", bboxes=[RED_CUBE, BLUE_SPHERE]), call_tool("crop", bbox=RED_CUBE),
        call_tool("spatial", bbox_a=RED_CUBE, bbox_b=BLUE_SPHERE), call_tool("fly"),
        answer("5"), answer("2", [2]), SUPPORTED,
    ]), registry, "RULES", max_iter=8)
    text, steps, pictures, memory = render(image, agent.run(image, "How many objects are there?"))
    assert "## 2" in text and "5" in text
    for expected in ("planner", "`detect(", "NOT supported", "Revision", "unknown tool", "Final answer"):
        assert expected in steps
    assert len(pictures) == 6  # detect, count, depth boxes, depth map, crop, spatial
    assert "trace" not in memory and len(memory["tool_calls"]) == 6


def test_demo_builds_without_loading_models(cfg):
    assert build_demo(cfg) is not None
