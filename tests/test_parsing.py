import pytest

from tests.conftest import SUPPORTED, answer
from vra.agent.memory import WorkingMemory
from vra.agent.parsing import ParseError, extract_json
from vra.agent.planner import Planner
from vra.vlm.mock import MockBackend

GOOD = '{"action": "answer", "answer": "red"}'


@pytest.mark.parametrize("text", [
    GOOD,
    f"```json\n{GOOD}\n```",
    f"```\n{GOOD}\n```",
    f"Sure! Here is my {{step}}:\n{GOOD}\nI hope this helps {{really}}.",
    '{"action": "answer", "answer": "red",}',
    "{'action': 'answer', 'answer': 'red'}",
])
def test_extract_json_is_robust(text):
    assert extract_json(text, "action") == {"action": "answer", "answer": "red"}


@pytest.mark.parametrize("text", [
    "", "I think it is red", '{"action": "answer"', "[1, 2]", SUPPORTED,
    '{"action": "call_tool" "args": {"query": "cube"}}',  # must not return the inner object
])
def test_extract_json_rejects(text):
    with pytest.raises(ParseError):
        extract_json(text, "action")


def plan(registry, image, *replies):
    vlm, memory = MockBackend(list(replies)), WorkingMemory("What color is the cube?")
    return Planner(vlm, registry, "rules").next_action(image, memory, 5), vlm, memory


def test_retry_once_and_log_the_failure(registry, image):
    action, vlm, memory = plan(registry, image, "not json", answer("red"))
    assert action.answer == "red"
    assert len(vlm.calls) == 2
    assert "could not be used" in vlm.calls[1]["prompt"]
    assert [e["event"] for e in memory.trace] == ["parse_failure"]


def test_gives_up_after_the_second_failure(registry, image):
    action, vlm, memory = plan(registry, image, "bad", "bad again", answer("never used"))
    assert action is None
    assert len(vlm.calls) == 2
    assert len(memory.trace) == 2


def test_common_slips_are_accepted(registry, image):
    action, *_ = plan(registry, image, '{"action": "detect", "args": {"query": "cube"}}')
    assert (action.kind, action.tool, action.args) == ("call_tool", "detect", {"query": "cube"})
    action, *_ = plan(registry, image, '{"action": "count", "query": "cube"}')
    assert (action.tool, action.args) == ("count", {"query": "cube"})
    action, *_ = plan(registry, image, '{"action": "answer", "answer": true, "evidence": ["t2", 3]}')
    assert (action.answer, action.evidence) == ("yes", [2, 3])
    action, *_ = plan(registry, image, '{"action": "answer", "answer": 0}')
    assert action.answer == "0"


def test_standalone_prompt_is_unchanged():
    """Config A's prompt must stay exactly as in the first experiment run."""
    from vra.agent.prompts import final_answer_prompt

    assert final_answer_prompt("Q?", "RULES") == (
        "Question: Q?\n\nRULES\n\nReply with the final answer only, without any explanation.")


def test_evidence_prompt_repeats_question_after_tools():
    from vra.agent.prompts import final_answer_prompt

    text = final_answer_prompt("What shape is it?", "RULES", "t1 count: 2")
    assert text.index("t1 count") < text.rindex("What shape is it?")
