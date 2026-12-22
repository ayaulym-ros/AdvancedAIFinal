import json

import pytest

from tests.conftest import SUPPORTED, answer, call_tool
from vra.run_experiment import run
from vra.systems import CONFIG_NAMES
from vra.vlm.mock import MockBackend

REQUIRED = {
    "id", "category", "question", "gt", "initial_answer", "final_answer", "correct", "tool_path",
    "num_tool_calls", "num_vlm_calls", "input_tokens", "output_tokens", "latency_s", "gpu_time_s",
    "iterations", "verifier_triggered", "revised", "memory",
}


@pytest.fixture
def test_set(tmp_path, image):
    image.save(tmp_path / "img.png")
    items = [{"id": f"q{i}", "image_path": str(tmp_path / "img.png"), "question": "What color is the cube?",
              "answer": "red", "category": "attribute", "source": "clevr"} for i in range(4)]
    path = tmp_path / "test_set.json"
    path.write_text(json.dumps(items))
    return path


def script(prompt: str) -> str:
    if "Draft answer" in prompt:
        return SUPPORTED
    if "Steps left" in prompt:
        return answer("red", [1]) if "t1:" in prompt else call_tool("detect", query="cube")
    return "Red."


def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.mark.parametrize("config", sorted(CONFIG_NAMES))
def test_schema_for_every_config(config, cfg, registry, test_set, tmp_path):
    out = tmp_path / "out" / f"{config}.jsonl"
    run(config, cfg, test_set, out, limit=2, vlm=MockBackend(script), registry=registry)
    written = rows(out)
    assert [r["id"] for r in written] == ["q0", "q1"]
    for row in written:
        assert REQUIRED <= set(row)
        assert row["correct"] is True and row["config"] == config
        assert row["num_tool_calls"] == len(row["tool_path"]) == len(row["memory"]["tool_calls"])
    expected_calls = {"A": 1, "B": 1, "C": 2, "D": 3, "E": 3}
    assert written[0]["num_vlm_calls"] == written[1]["num_vlm_calls"] == expected_calls[config]
    assert (written[0]["gpu_time_s"] > 0) == (config != "A")  # the fake tools report GPU time


def test_resume_skips_done_ids_and_repairs_a_broken_last_line(cfg, registry, test_set, tmp_path):
    out = tmp_path / "A.jsonl"
    run("A", cfg, test_set, out, limit=2, vlm=MockBackend(script), registry=registry)
    with open(out, "a") as f:
        f.write('{"id": "q2", "categ')  # the process died while writing
    vlm = MockBackend(script)
    run("A", cfg, test_set, out, resume=True, vlm=vlm, registry=registry)
    assert [r["id"] for r in rows(out)] == ["q0", "q1", "q2", "q3"]
    assert len(vlm.calls) == 2


def test_never_overwrites_or_mixes_results(cfg, registry, test_set, tmp_path):
    out = tmp_path / "A.jsonl"
    run("A", cfg, test_set, out, limit=1, vlm=MockBackend(script), registry=registry)
    before = out.read_text()
    with pytest.raises(SystemExit, match="already has results"):
        run("A", cfg, test_set, out, vlm=MockBackend(script), registry=registry)
    cfg["detection"]["box_threshold"] = 0.9
    with pytest.raises(SystemExit, match="other settings"):
        run("A", cfg, test_set, out, resume=True, vlm=MockBackend(script), registry=registry)
    assert out.read_text() == before


def test_a_failing_question_is_logged_and_retried(cfg, registry, test_set, tmp_path):
    out = tmp_path / "A.jsonl"
    replies = iter(["red", RuntimeError("out of memory"), "red", "red"])

    def flaky(prompt):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return reply

    run("A", cfg, test_set, out, vlm=MockBackend(flaky), registry=registry)
    assert [r["id"] for r in rows(out)] == ["q0", "q2", "q3"]
    assert "out of memory" in rows(tmp_path / "A.errors.jsonl")[0]["error"]
    run("A", cfg, test_set, out, resume=True, vlm=MockBackend(script), registry=registry)
    assert {r["id"] for r in rows(out)} == {"q0", "q1", "q2", "q3"}
