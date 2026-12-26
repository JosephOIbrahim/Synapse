"""The script that measures the model step on the PC: grading, totals, and nothing sent off the machine."""
import importlib.util
import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
_spec = importlib.util.spec_from_file_location("dive_pick_run", Path(__file__).resolve().parents[1] / "scripts/dive_pick_run.py")
R = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(R)
SCENE = {"name": "a", "network": "/obj/g", "selection": ["/obj/g/OUT"], "nodes": [["/obj/g/CTRL", "null"], ["/obj/g/OUT", "null"]],
         "settings": {"/obj/g/CTRL": ["gain", "Gain"]}, "attributes": {"/obj/g/OUT": ["Cd"]},
         "lines": [{"line": "gain at CTRL, any idea whose business that is", "question": "reach", "node": ["/obj/g/CTRL"], "what": ["gain"]},
                   {"line": "where does Cd come from", "question": "trace", "node": ["/obj/g/OUT"], "what": ["Cd"]},
                   {"line": "is it lunch yet", "question": "none"},
                   {"line": "make a box", "question": "none"}]}


@pytest.mark.parametrize("answer, second", [({"question": "reach", "node": "CTRL", "what": "gain"}, "RIGHT"), ({"question": "why", "node": "CTRL", "what": "gain"}, "WRONG"),
                                            ({"question": "none", "node": None, "what": None}, "CHAT"), (TimeoutError("late"), "CHAT")])
def test_the_model_is_asked_only_where_the_reader_is_silent(answer, second):
    asked = []

    def ask(line):
        asked.append(line)
        if line.startswith("is it"):
            return {"question": "none"}
        if isinstance(answer, Exception):
            raise answer
        return answer
    got = R.run({"scenes": [SCENE]}, ask)
    assert asked == ["gain at CTRL, any idea whose business that is", "is it lunch yet"]
    assert [(r["off"], r["on"]) for r in got["lines"]] == [("CHAT", second), ("RIGHT", "RIGHT"), ("CHAT", "CHAT"), ("CHAT", "CHAT")]
    assert "gain at" not in json.dumps(got) and got["sorted_lines"]["count"] == 2


def test_the_next_chat_is_timed_with_and_without_a_sorted_line():
    got = R.run({"scenes": []}, None, lambda after: 0.9 if after else 0.2)
    assert got["next_chat"]["added"] == pytest.approx(0.7) and got["marks"]["next_chat"] is False


def test_a_faulty_file_or_another_machine_ends_it(tmp_path, capsys):
    bad = {"scenes": [{**SCENE, "lines": [{"line": "x", "question": "trace", "node": ["/obj/g/gone"]}, {"line": "y", "question": "how"}]}]}
    (tmp_path / "bad.json").write_text(json.dumps(bad))
    (tmp_path / "good.json").write_text(json.dumps({"scenes": [SCENE]}))
    assert R.main(["--lines", str(tmp_path / "bad.json"), "--check"]) == 1 and "2 faults" in capsys.readouterr().out
    assert R.main(["--lines", str(tmp_path / "good.json"), "--check"]) == 0
    assert R.main(["--lines", str(tmp_path / "good.json"), "--endpoint", "https://example.com/v1", "--model", "m", "--out", str(tmp_path / "o.json")]) == 2
    assert not (tmp_path / "o.json").exists()


def test_a_server_that_only_refuses_passes_no_mark():
    def refuse(_line):
        raise OSError("HTTP 400")
    got = R.run({"scenes": [SCENE]}, refuse)
    assert got["no_answer"] and not any(got["marks"].values())


def test_every_mark_is_listed_and_the_counts_are_checked():
    right = {"question": "reach", "node": "CTRL", "what": "gain"}
    lines = [dict(SCENE["lines"][0]) for _ in range(20)]
    good = R.run({"scenes": [{**SCENE, "lines": lines}]}, lambda _l: right, lambda _a: 0.1)
    assert set(good["marks"]) == {*R.MARKS, *R.COUNTS} and all(good["marks"].values())
    assert good["counted"] == {"more_right": 20, "more_wrong": 0, "others_taken": 0}
    fewer = R.run({"scenes": [{**SCENE, "lines": lines[1:]}]}, lambda _l: right)
    assert fewer["marks"]["more_right"] is False
    wrong = R.run({"scenes": [{**SCENE, "lines": lines[:4]}]}, lambda _l: {**right, "question": "why"})
    assert wrong["counted"]["more_wrong"] == 4 and wrong["marks"]["more_wrong"] is False
    other = R.run({"scenes": [{**SCENE, "lines": [{**SCENE["lines"][0], "question": "none"}]}]}, lambda _l: right)
    assert other["counted"]["others_taken"] == 1 and other["marks"]["others_taken"] is False


def test_the_marks_are_the_ones_set_before_the_run():
    assert R.MARKS == {"half": 0.8, "most": 1.5, "all": 2.75, "next_chat": 0.3} and R.COUNTS == {"more_right": 20, "more_wrong": 3, "others_taken": 0}
