import pytest

from tests.conftest import BLUE_SPHERE, RED_CUBE, REJECTED, SUPPORTED
from vra.agent.memory import WorkingMemory
from vra.agent.verifier import Verifier, check_count, check_missing_object, check_relations
from vra.vlm.mock import MockBackend


def memory_after(registry, image, question, *calls) -> WorkingMemory:
    memory = WorkingMemory(question)
    for name, args in calls:
        memory.record_tool_call(name, args, registry.call(name, image, args))
    return memory


@pytest.mark.parametrize("question, query, answer, flagged", [
    ("How many objects are there?", "object", "2", False),
    ("How many objects are there?", "object", "3", True),
    ("How many objects are there?", "object", "two", False),
    ("How many green cylinders are there?", "green cylinder", "1", True),
    ("How many green cylinders are there?", "green cylinder", "0", False),
    ("How many green cylinders are there?", "green cylinder", "none", False),
    # Restricted questions: the count is only an upper bound.
    ("How many cubes are left of the blue sphere?", "cube", "0", False),
    ("How many cubes are left of the blue sphere?", "cube", "2", True),
    # A count of something else says nothing about the answer.
    ("How many objects are there?", "red cube", "3", False),
    ("How many things are cubes or spheres?", "object", "7", False),
])
def test_count_rule(registry, image, question, query, answer, flagged):
    memory = memory_after(registry, image, question, ("count", {"query": query}))
    verdict = check_count(memory, answer)
    assert (verdict is not None) == flagged


MISSING = "What color is the large metal cylinder?"


@pytest.mark.parametrize("question, queries, answer, flagged", [
    (MISSING, ["large metal cylinder"], "red", True),
    (MISSING, ["big shiny cylinder"], "red", True),  # synonyms
    (MISSING, ["cylinder"], "red", True),  # no cylinder at all, so no large metal one
    (MISSING, ["large metal cylinder"], "no such object", False),
    (MISSING, [], "red", False),  # never searched: nothing to say
    ("What color is the red cube?", ["red cube"], "red", False),
    ("What color is the red cube?", ["green cube", "red cube"], "red", False),  # irrelevant miss
    ("Are there any green cylinders?", ["green cylinder"], "yes", True),
    ("Are there any green cylinders?", ["green cylinder"], "no", False),
])
def test_missing_object_rule(registry, image, question, queries, answer, flagged):
    memory = memory_after(registry, image, question, *[("detect", {"query": q}) for q in queries])
    verdict = check_missing_object(memory, answer)
    assert (verdict is not None) == flagged


BOTH = [("detect", {"query": "red cube"}), ("detect", {"query": "blue sphere"}),
        ("depth", {"bboxes": [RED_CUBE, BLUE_SPHERE]})]  # the cube is left of and behind the sphere


@pytest.mark.parametrize("question, answer, thought, flagged", [
    ("Is the red cube left of the blue sphere?", "yes", "", False),
    ("Is the red cube left of the blue sphere?", "no", "", True),
    ("Is the red cube to the right of the blue sphere?", "yes", "", True),
    ("Is the red cube in front of the blue sphere?", "yes", "", True),
    ("Is the red cube behind the blue sphere?", "yes", "", False),
    ("Is the red cube left or right of the blue sphere?", "right", "", True),
    ("What is this?", "cube", "The blue sphere is left of the red cube.", True),
    ("What is this?", "cube", "I must check if the blue sphere is left of the red cube.", False),
    ("Is the red cube left of the green cylinder?", "yes", "", False),  # unknown object
])
def test_relation_rule(registry, image, question, answer, thought, flagged):
    memory = memory_after(registry, image, question, *BOTH)
    assert (check_relations(memory, answer, thought) is not None) == flagged


def verify(registry, image, memory, answer, replies, **kwargs):
    vlm = MockBackend(replies)
    return Verifier(vlm, registry, "RULES", **kwargs).verify(image, memory, answer), vlm


def test_vlm_is_asked_only_if_no_rule_objects(registry, image):
    memory = memory_after(registry, image, "How many objects are there?", ("count", {"query": "object"}))
    verdict, vlm = verify(registry, image, memory, "3", [])
    assert (verdict.supported, verdict.source, len(vlm.calls)) == (False, "rule:count", 0)
    verdict, vlm = verify(registry, image, memory, "2", [REJECTED])
    assert (verdict.supported, verdict.source, verdict.suggested_tool) == (False, "vlm", "crop")
    assert len(memory.verification_results) == 2


def test_rules_can_be_switched_off(registry, image):
    memory = memory_after(registry, image, "How many objects are there?", ("count", {"query": "object"}))
    verdict, vlm = verify(registry, image, memory, "3", [SUPPORTED], enabled_rules=[])
    assert verdict.supported and len(vlm.calls) == 1


def test_unreadable_verdict_keeps_the_answer(registry, image):
    verdict, vlm = verify(registry, image, WorkingMemory("q"), "red", ["??", "??"])
    assert verdict.supported and verdict.source == "vlm:unreadable"
    assert len(vlm.calls) == 2
