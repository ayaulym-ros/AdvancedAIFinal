import math

import pytest

from vra.eval import metrics as m
from vra.eval.failure_cases import export
from vra.eval.plots import make_plots


def row(i, correct, config="D", initial=None, category="attribute", final="red"):
    return {"id": f"q{i}", "config": config, "category": category, "question": "q?", "gt": "x",
            "image_path": "img.png", "initial_answer": "a", "final_answer": final,
            "correct": correct, "initial_correct": correct if initial is None else initial,
            "latency_s": 1.0 + i, "gpu_time_s": 0.5, "num_tool_calls": i, "num_vlm_calls": 2,
            "input_tokens": 100, "output_tokens": 10, "tool_path": ["detect"] * i,
            "memory": {"trace": [{"event": "final_answer", "iteration": 1, "answer": final}]}}


def test_accuracy_and_costs():
    rows = [row(0, True), row(1, True), row(2, False), row(3, True)]
    summary = m.summary_row("D", rows)
    assert summary["accuracy"] == 0.75
    assert summary["latency_s"] == 2.5
    assert summary["tool_calls"] == 1.5
    assert summary["distinct_tool_paths"] == 4
    assert math.isnan(m.accuracy([]))


def test_hallucination_and_false_abstention_rates():
    finals = ["red", "no such object", "There is no cube", "metal", "", "No."]
    rows = [row(i, False, category="hallucination", final=f) for i, f in enumerate(finals)]
    assert m.hallucination_rate(rows) == 2 / 6  # red, metal
    real = [row(10, False, final="no such object"), row(11, True, final="none"), row(12, True), row(13, False)]
    assert m.hallucination_rate(rows + real) == 2 / 6  # real questions do not count
    assert m.false_abstention_rate(rows + real) == 1 / 4
    assert math.isnan(m.hallucination_rate(real))


def test_error_recovery_and_harm_rates():
    rows = [row(0, True, initial=False), row(1, False, initial=False), row(2, False, initial=False),
            row(3, True, initial=True), row(4, False, initial=True)]
    assert m.error_recovery_rate(rows) == pytest.approx(1 / 3)
    assert m.harm_rate(rows) == 1 / 2
    assert math.isnan(m.error_recovery_rate([row(0, True)]))  # nothing to recover
    assert math.isnan(m.summary_row("C", rows)["error_recovery_rate"])  # C has no verifier


def test_bootstrap_ci():
    values = [True] * 70 + [False] * 30
    low, high = m.bootstrap_ci(values)
    assert 0 <= low < 0.7 < high <= 1
    # Close to the normal approximation 0.7 +- 1.96 * sqrt(0.7 * 0.3 / 100)
    assert low == pytest.approx(0.61, abs=0.015) and high == pytest.approx(0.79, abs=0.015)
    assert m.bootstrap_ci(values) == (low, high)  # seeded
    assert m.bootstrap_ci([True] * 5) == (1.0, 1.0)
    wide = m.bootstrap_ci([True] * 7 + [False] * 3)
    assert wide[1] - wide[0] > high - low  # fewer questions, wider interval


def test_mcnemar_and_holm():
    a = [row(i, i < 8) for i in range(10)]  # right on 0-7
    b = [row(i, i == 0) for i in range(10)]  # right on 0 only
    result = m.mcnemar(a, b)
    assert (result["only_first_correct"], result["only_second_correct"]) == (7, 0)
    assert result["p_value"] == pytest.approx(2 * 0.5 ** 7)
    assert m.mcnemar(a, a)["p_value"] == 1.0
    assert m.holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])


def toy_results():
    return {c: [row(i, (i + k) % 3 > 0, config=c, category=m.CATEGORIES[i % 5]) for i in range(20)]
            for k, c in enumerate("ABCDE")}


def test_tables_plots_and_failure_export(tmp_path):
    results = toy_results()
    m.write_table([m.summary_row(c, r) for c, r in results.items()], tmp_path / "summary", "Summary")
    text = (tmp_path / "summary.md").read_text()
    assert "n/a" in text and "nan" not in text
    assert (tmp_path / "summary.csv").read_text().count("\n") == 6
    written = make_plots(results, tmp_path)
    assert len(written) == 6 and all(p.stat().st_size > 1000 for p in written)
    md = export("D", results["D"], 3, tmp_path).read_text()
    assert md.count("\n## ") == 3


def test_load_results_rejects_duplicates_and_warns_on_different_questions(tmp_path, capsys):
    import json
    a, b = tmp_path / "A.jsonl", tmp_path / "B.jsonl"
    a.write_text("".join(json.dumps(row(i, True, "A")) + "\n" for i in range(3)))
    b.write_text("".join(json.dumps(row(i, True, "B")) + "\n" for i in range(2)))
    m.load_results([a, b])
    assert "WARNING" in capsys.readouterr().out
    with pytest.raises(ValueError, match="duplicate"):
        m.load_results([a, a])
