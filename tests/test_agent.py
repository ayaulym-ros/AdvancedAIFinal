import json

import pytest

from tests.conftest import BLUE_SPHERE, RED_CUBE, REJECTED, SUPPORTED, answer, call_tool
from vra.agent.agent import Agent
from vra.agent.memory import WorkingMemory
from vra.baselines.fixed_pipeline import FixedPipeline
from vra.baselines.standalone import StandaloneVLM
from vra.vlm.mock import MockBackend


def make_agent(registry, replies, **kwargs):
    vlm = MockBackend(replies)
    return Agent(vlm, registry, "RULES", **kwargs), vlm


def test_stops_at_max_iter_and_forces_an_answer(registry, image):
    # A planner that wants to call tools forever, with a new query each time.
    queries = iter(range(100))

    def script(prompt):
        return call_tool("detect", query=f"cube {next(queries)}") if "Steps left" in prompt else "red"

    agent, vlm = make_agent(registry, script, max_iter=4)
    result = agent.run(image, "What color is the cube?")
    assert result.iterations == 4
    assert result.tool_path == ["detect"] * 4
    assert result.final_answer == result.initial_answer == "red"
    assert len(vlm.calls) == 5  # 4 planner steps + 1 forced answer


def test_stops_when_the_verifier_never_agrees(registry, image):
    drafts = iter(["red", "green", "cyan"])

    def script(prompt):
        if "Draft answer" in prompt:
            return REJECTED
        return answer(next(drafts)) if "Steps left" in prompt else "blue"

    agent, vlm = make_agent(registry, script, max_iter=3)
    result = agent.run(image, "What color is the cube?")
    assert result.iterations == 3
    assert (result.initial_answer, result.final_answer) == ("red", "blue")
    assert len(result.memory.revisions) == 3
    assert len(vlm.calls) == 3 * 2 + 1


def test_stops_early_if_the_planner_insists_on_a_rejected_answer(registry, image):
    agent, vlm = make_agent(registry, [answer("red"), REJECTED, answer("Red."), "blue"])
    result = agent.run(image, "What color is the cube?")
    assert (result.iterations, result.final_answer, len(vlm.calls)) == (2, "blue", 4)
    # With new evidence in between, the same answer is verified again.
    agent, vlm = make_agent(registry, [
        answer("red"), REJECTED, call_tool("detect", query="cube"), answer("red", [1]), SUPPORTED])
    assert agent.run(image, "What color is the cube?").final_answer == "red"


def test_stops_early_if_the_planner_keeps_repeating_a_call(registry, image):
    agent, vlm = make_agent(registry, [call_tool("detect", query="cube")] * 3 + ["red"])
    result = agent.run(image, "What color is the cube?")
    assert (result.iterations, result.final_answer, len(vlm.calls)) == (3, "red", 4)


def test_different_questions_give_different_tool_paths(registry, image):
    agent, _ = make_agent(registry, [
        call_tool("count", query="object"), answer("2", [1]),
        call_tool("detect", query="red cube"), call_tool("detect", query="blue sphere"),
        call_tool("spatial", bbox_a=RED_CUBE, bbox_b=BLUE_SPHERE), answer("yes", [3]),
    ], use_verifier=False)
    first = agent.run(image, "How many objects are there?")
    second = agent.run(image, "Is the red cube left of the blue sphere?")
    assert first.tool_path == ["count"]
    assert second.tool_path == ["detect", "detect", "spatial"]


def test_agent_can_answer_without_tools(registry, image):
    agent, vlm = make_agent(registry, [answer("red")], use_verifier=False)
    result = agent.run(image, "What color is the cube?")
    assert (result.tool_path, result.final_answer, len(vlm.calls)) == ([], "red", 1)


def test_count_mismatch_triggers_a_successful_revision(registry, image):
    agent, _ = make_agent(registry, [
        call_tool("count", query="object"),
        answer("5", [1]),  # wrong: the tool found 2; rejected by the rule, without a VLM call
        answer("2", [1]), SUPPORTED,
    ])
    result = agent.run(image, "How many objects are there?")
    assert (result.initial_answer, result.final_answer) == ("5", "2")
    assert result.verifier_triggered
    assert [v["source"] for v in result.memory.verification_results] == ["rule:count", "vlm"]


def test_memory_records_everything(registry, image):
    agent, _ = make_agent(registry, [
        call_tool("detect", thought="find the cylinder", query="green cylinder"),
        answer("rubber", [1, 99]),  # nothing was detected, so this is a hallucination
        answer("no such object", [1]), SUPPORTED,
    ])
    result = agent.run(image, "What material is the green cylinder?")
    memory = result.memory
    assert (result.initial_answer, result.final_answer) == ("rubber", "no such object")
    assert [(c.id, c.name, c.args) for c in memory.tool_calls] == [(1, "detect", {"query": "green cylinder"})]
    assert memory.evidence["answer: rubber"] == [1]  # the imaginary id 99 was dropped
    assert "rubber" in memory.contradictions[0].text
    assert memory.revisions[0]["rejected_answer"] == "rubber"
    assert memory.revisions[0]["iteration"] == 2
    assert [v["supported"] for v in memory.verification_results] == [False, True]
    assert memory.verification_results[0]["source"] == "rule:missing_object"
    assert memory.plan[0] == "find the cylinder"
    assert json.loads(memory.to_json())["iteration"] == 3


def test_planner_sees_verifier_feedback(registry, image):
    agent, vlm = make_agent(registry, [answer("red"), REJECTED, answer("blue"), SUPPORTED])
    agent.run(image, "What color is the cube?")
    assert "look closer" in vlm.calls[2]["prompt"]


@pytest.mark.parametrize("use_memory", [True, False])
def test_repeated_visible_call_is_refused(registry, image, use_memory):
    agent, vlm = make_agent(registry, [
        call_tool("detect", query="cube"), call_tool("count", query="cube"),
        call_tool("count", query="cube"),  # repeats the latest call: refused in every config
        call_tool("detect", query="cube"),  # repeats an older call: E cannot know that
        answer("red"),  # for C and D this is the forced answer after the second refusal
    ], use_verifier=False, use_memory=use_memory)
    calls = agent.run(image, "What color is the cube?").memory.tool_calls
    assert "t2 was the same call and returned: count = 1" in calls[2].output["error"]
    assert "count = 1" in vlm.calls[3]["prompt"]
    assert ("error" in calls[3].output) == use_memory


def test_unreadable_planner_falls_back_to_a_plain_answer(registry, image):
    agent, vlm = make_agent(registry, ["garbage", "garbage", "red"])
    result = agent.run(image, "What color is the cube?")
    assert result.final_answer == "red"
    assert len(vlm.calls) == 3


def test_tool_error_is_shown_to_the_planner(registry, image):
    agent, vlm = make_agent(registry, [call_tool("fly"), answer("red")], use_verifier=False)
    agent.run(image, "What color is the cube?")
    assert "unknown tool 'fly'" in vlm.calls[1]["prompt"]


def test_crop_is_attached_as_an_extra_image(registry, image):
    agent, vlm = make_agent(registry, [call_tool("crop", bbox=RED_CUBE), answer("red")],
                            use_verifier=False)
    agent.run(image, "What color is the cube?")
    assert [c["n_images"] for c in vlm.calls] == [1, 2]


# ------------------------------------------------------------------- memory and config E

STEPS = [
    call_tool("detect", thought="SECRET THOUGHT", query="red cube"), call_tool("crop", bbox=RED_CUBE),
    call_tool("detect", query="blue sphere"), answer("red"), SUPPORTED,
]


def test_config_e_hides_the_memory_from_the_planner(registry, image):
    question = "What color is the thing?"
    with_memory, vlm_d = make_agent(registry, STEPS)
    without_memory, vlm_e = make_agent(registry, STEPS, use_memory=False)
    with_memory.run(image, question)
    result = without_memory.run(image, question)
    # The last planner call comes after three tool calls.
    seen_d, seen_e = vlm_d.calls[3], vlm_e.calls[3]
    # Only the memory part: the tool descriptions themselves use "red cube" as an example.
    memory_d, memory_e = (
        s["prompt"].split("What you know so far:")[1].split("Steps left")[0] for s in (seen_d, seen_e)
    )
    for old in ("red cube", "SECRET THOUGHT", "t1", "t2"):
        assert old in memory_d
        assert old not in memory_e
    assert "blue sphere" in memory_e  # the latest result is visible
    assert (seen_d["n_images"], seen_e["n_images"]) == (2, 1)  # the old crop is hidden too
    # E still records everything, and its verifier reads everything.
    assert len(result.memory.tool_calls) == 3
    assert "red cube" in vlm_e.calls[4]["prompt"]


def test_config_e_shows_feedback_only_while_it_is_the_latest_event():
    memory = WorkingMemory("q")
    memory.record_tool_call("count", {"query": "cube"}, {"query": "cube", "count": 1, "boxes": [RED_CUBE]})
    memory.record_rejection("5", "BAD COUNT")
    assert "BAD COUNT" in memory.to_prompt_str(latest_only=True)
    memory.record_tool_call("count", {"query": "cube"}, {"query": "cube", "count": 1, "boxes": [RED_CUBE]})
    assert "BAD COUNT" not in memory.to_prompt_str(latest_only=True)
    assert "BAD COUNT" in memory.to_prompt_str()


def test_memory_merges_tool_outputs(registry, image):
    memory = WorkingMemory("q")
    for name, args in [("detect", {"query": "cube"}), ("detect", {"query": "red cube"}),
                       ("detect", {"query": "blue sphere"}),
                       ("depth", {"bboxes": [RED_CUBE, BLUE_SPHERE]}),
                       ("spatial", {"bbox_a": RED_CUBE, "bbox_b": BLUE_SPHERE})]:
        memory.record_tool_call(name, args, registry.call(name, image, args))
    cube, sphere = memory.objects  # "cube" and "red cube" are the same box, so one object
    assert (cube.label, cube.attributes) == ("red cube", {"color": "red", "shape": "cube"})
    assert sphere.depth > cube.depth
    relations = {(r.subject, r.relation, r.object) for r in memory.relations}
    assert relations == {("o2", "in_front_of", "o1"), ("o1", "left_of", "o2"), ("o1", "above", "o2")}


# ------------------------------------------------------------------- baselines

def test_standalone_makes_one_call_without_tools(image):
    vlm = MockBackend(["red"])
    result = StandaloneVLM(vlm, "RULES").run(image, "What color is the cube?")
    assert (result.final_answer, result.tool_path, len(vlm.calls)) == ("red", [], 1)
    assert "RULES" in vlm.calls[0]["prompt"] and "Tool results" not in vlm.calls[0]["prompt"]


@pytest.mark.parametrize("question, path", [
    ("Is the red cube left of the blue sphere?",
     ["detect", "detect", "count", "count", "depth", "spatial"]),
    ("What color is the green cylinder?", ["detect", "count"]),  # nothing found, nothing to measure
])
def test_fixed_pipeline_order(registry, image, question, path):
    vlm = MockBackend(["yes"])
    result = FixedPipeline(vlm, registry, "RULES").run(image, question)
    assert result.tool_path == path
    assert len(vlm.calls) == 1
    assert "Tool results" in vlm.calls[0]["prompt"]
