import random

import pytest

from vra.data.false_premise import exists_in_scene, generate_false_premise, make_false_premise
from vra.data.normalize import ATTRIBUTE_VALUES, is_correct, normalize_answer
from vra.data.prepare_clevr import build_test_set, classify_program
from vra.question import is_plain_count, object_phrases, question_type


@pytest.mark.parametrize("raw, expected", [
    ("Red.", "red"), ("  YES ", "yes"), ("Yes, it is.", "yes"), ("true", "yes"), ("nope", "no"),
    ("No, the cube is red", "no"), ("three", "3"), ("Three.", "3"), ("There are 3.", "3"),
    ("metallic", "metal"), ("It is metallic", "metal"), ("a ball", "sphere"), ("grey", "gray"),
    ("The color is red", "red"), ("tiny", "small"), ("", ""), (None, ""), (3, "3"),
    ("There is no red cube", "no such object"), ("There isn't one", "no such object"),
    ("It is not present in the image", "no such object"), ("None", "no such object"),
    ("No such object.", "no such object"), ("no large metal cylinder", "no such object"),
    ("No, there is no such object", "no such object"), ("does not exist", "no such object"),
    ("red cube", "red cube"),  # two possible values: no guessing
])
def test_normalize_answer(raw, expected):
    assert normalize_answer(raw) == expected


def test_is_correct():
    assert is_correct("Two", "2")
    assert is_correct("none", "0")  # "none" is a valid way to say zero
    assert not is_correct("no such object", "no")
    assert not is_correct("", "no such object")
    assert not is_correct("red", "no such object")


def program(*steps, key="function", args_key="value_inputs"):
    return [{key: name, args_key: list(args), "inputs": []} for name, *args in steps]


@pytest.mark.parametrize("steps, expected", [
    ([("scene",), ("filter_color", "red"), ("count",)], "counting"),
    ([("scene",), ("unique",), ("relate", "front"), ("count",)], "counting"),
    ([("scene",), ("unique",), ("relate", "behind"), ("unique",), ("query_color",)], "depth"),
    ([("scene",), ("relate", "left"), ("relate", "front"), ("exist",)], "depth"),
    ([("scene",), ("unique",), ("relate", "left"), ("unique",), ("query_size",)], "spatial"),
    ([("scene",), ("filter_shape", "cube"), ("unique",), ("query_material",)], "attribute"),
    ([("scene",), ("filter_shape", "cube"), ("exist",)], None),
    ([("scene",), ("count",), ("count",), ("greater_than",)], None),
])
@pytest.mark.parametrize("keys", [("function", "value_inputs"), ("type", "side_inputs")])
def test_classify_program(steps, expected, keys):
    assert classify_program(program(*steps, key=keys[0], args_key=keys[1])) == expected


def random_scene(index: int, rng: random.Random) -> dict:
    return {
        "image_index": index, "image_filename": f"img_{index}.png",
        "objects": [{a: rng.choice(v) for a, v in ATTRIBUTE_VALUES.items()}
                    for _ in range(rng.randint(3, 10))],
    }


def test_false_premise_never_describes_an_existing_object():
    rng = random.Random(0)
    made = 0
    for i in range(1000):
        scene = random_scene(i, rng)
        item = make_false_premise(scene, rng)
        if item is None:
            continue
        made += 1
        described = item["absent_object"]
        assert not exists_in_scene(described, scene)
        assert item["answer"] == "no such object"
        # The words in the question itself must not match any object either.
        words = set(item["question"].lower().rstrip("?").split())
        assert all(v in words for v in described.values())
    assert made > 900


def test_generate_false_premise_is_seeded_and_respects_exclusions():
    rng = random.Random(1)
    scenes = [random_scene(i, rng) for i in range(50)]
    a = generate_false_premise(scenes, 10, seed=3, exclude_images={"img_0.png"})
    assert a == generate_false_premise(scenes, 10, seed=3, exclude_images={"img_0.png"})
    assert len({i["image_filename"] for i in a}) == 10
    assert "img_0.png" not in {i["image_filename"] for i in a}
    with pytest.raises(ValueError):
        generate_false_premise(scenes, 51, seed=3)


def test_build_test_set(tmp_path):
    finals = {"counting": [("count",)], "attribute": [("query_color",)],
              "spatial": [("relate", "left"), ("exist",)], "depth": [("relate", "front"), ("exist",)]}
    questions = [
        {"question_index": 100 * k + i, "image_filename": f"img_{100 * k + i}.png",
         "question": "q", "answer": "a", "program": program(*steps)}
        for k, steps in enumerate(finals.values()) for i in range(10)
    ]
    rng = random.Random(0)
    scenes = [random_scene(i, rng) for i in range(60)]
    items = build_test_set(questions, scenes, tmp_path, per_category=4, n_false_premise=5)
    assert len(items) == 4 * 4 + 5
    assert len({i["image_path"] for i in items}) == len(items)
    other = build_test_set(questions, scenes, tmp_path, per_category=4, n_false_premise=5, seed=7,
                           exclude_images={i["image_path"].split("/")[-1] for i in items})
    assert not {i["image_path"] for i in items} & {i["image_path"] for i in other}
    assert set(items[0]) >= {"id", "image_path", "question", "answer", "category", "source"}


def test_question_parsing():
    assert object_phrases("What color is the large metal cylinder?") == ["large metal cylinder"]
    assert object_phrases("Is the red cube left of the tiny ball?") == ["red cube", "tiny ball"]
    assert question_type("How many cubes are there?") == "count"
    assert question_type("There is a cube; is it red?") == "yesno"
    assert question_type("There is a cube; what is its color?") == "query"
    assert is_plain_count("How many red cubes are there?")
    assert not is_plain_count("How many cubes are left of the ball?")
