"""probe_loop, the seat latency probe, with a scripted model in place of the
server (2026-12-07). Pure python: no model, no network, no synapse import.

    python -m pytest harness/substrate_loop/tests -q
"""
import json
import sys
from pathlib import Path

import pytest

PROBES = Path(__file__).resolve().parents[1] / "probes"
sys.path.insert(0, str(PROBES))
import probe_loop as pl  # noqa: E402


class Scripted:
    """Stands in for CustomProvider: hands back one scripted (stop_reason, blocks) per round
    and records the messages it was sent."""

    def __init__(self, *turns):
        self.turns = list(turns)
        self.sent = []
        self.last_usage = {"input_tokens": 100, "output_tokens": 20}

    def stream(self, *, messages, tools, system, api_key, emit_token, should_abort):
        self.sent.append(messages)
        return self.turns.pop(0) if self.turns else ("end_turn", [{"type": "text", "text": "done"}])


def call(name, i=0, **inp):
    return {"type": "tool_use", "id": f"c{i}", "name": name, "input": inp}


def task(i):
    return pl.TASKS[i]


HOLDOUT_IDS = {3, 5, 9, 13, 15, 19}


def test_the_evolve_set_is_fourteen_of_the_latency_threads_twenty_with_provenance():
    seat = json.loads((PROBES / "seat_tasks.json").read_text(encoding="utf-8"))
    assert sorted(pl.TASKS) == sorted(set(range(20)) - HOLDOUT_IDS)
    assert {t[0] for t in pl.TASKS.values()} == {"one", "multi", "edit", "read"}
    assert pl.RIG_TASK in pl.TASKS, "the light-rig task is the one the score is about: it must be scored"
    assert sorted(pl.CHECKS) == sorted(pl.TASKS) and all(pl.CHECKS.values())
    assert "probe2.py" in seat["_provenance"]["source"]
    assert len(seat["seat_allow"]) == 9 and "houdini_create_node" in seat["seat_allow"]


def _taskfile(path, *ids):
    path.write_text(json.dumps({"tasks": [{"id": i, "cls": "one", "prompt": "p%d" % i, "expect": None,
                                          "needs_scene": False, "check": {"creates": []}} for i in ids]}),
                    encoding="utf-8")
    return str(path)


def test_task_files_load_in_id_order_and_a_shared_id_is_refused(tmp_path):
    a, b = _taskfile(tmp_path / "a.json", 4, 1), _taskfile(tmp_path / "b.json", 2)
    assert [i for i, _, _ in pl.load_tasks([a, b])] == [1, 2, 4]
    with pytest.raises(SystemExit):
        pl.load_tasks([a, _taskfile(tmp_path / "c.json", 4)])


def test_the_evolve_file_and_a_holdout_file_make_probe2s_twenty(tmp_path):
    hold = _taskfile(tmp_path / "hold.json", *sorted(HOLDOUT_IDS))
    assert [i for i, _, _ in pl.load_tasks([str(PROBES / "seat_tasks.json"), hold])] == list(range(20))


def _mission():
    return json.loads((PROBES.parent / "missions" / "synapse_fewer_rounds.json").read_text(encoding="utf-8"))


def _filled(cmd):
    """The mission's command with its placeholders filled, minus the interpreter and script."""
    out = []
    for arg in cmd[3:]:
        out.append("1" if arg.startswith("GATE_") else arg)
    return out


def test_the_probe_accepts_every_argument_the_mission_passes():
    m = _mission()
    a = pl.build_parser().parse_args(_filled(m["metric"]["cmd"]))
    assert a.score and all(getattr(a, g) is not None for g in pl.GATES)
    h = pl.build_parser().parse_args(_filled(m["holdout"]["cmd"]))
    assert h.holdout_score and h.tasks and not h.score


def test_the_holdout_file_is_outside_the_repo_and_disjoint_from_the_evolve_set():
    m = _mission()
    files = m["holdout"]["files"]
    assert files and all(f.startswith("${SUBSTRATE_ROOT}/") for f in files)
    assert all(f in m["holdout"]["cmd"] for f in files)
    assert any(f in m["pins"] for f in files), "the holdout file must be pinned"


def test_no_ad_or_demo_wording_in_the_task_data():
    text = (PROBES / "seat_tasks.json").read_text(encoding="utf-8").lower()
    for word in ("ovoid", "demo"):
        assert word not in text


def test_the_catalogue_copy_names_its_source():
    cat = json.loads((PROBES / "lop_types_h22.0.400.json").read_text(encoding="utf-8"))
    assert cat["_provenance"]["source"] == "rag/catalog/h22.0.400/Lop.json"
    assert len(cat["_provenance"]["source_sha256"]) == 64
    assert pl._exists("camera") and pl._exists("domelight") and not pl._exists("lightrig_three_point")


def test_a_one_node_task_that_lands_is_completed_and_wired():
    prov = Scripted(("tool_use", [call("houdini_create_node", type="camera", parent="/stage")]),
                    ("end_turn", [{"type": "text", "text": "Added a camera."}]))
    row = pl.run_task(prov, "sys", [], task(0), False, ".", None)
    assert row["completed"] and row["ended_by"] == "model" and row["rounds"] == 2
    assert row["failed_creates"] == 0 and row["first_ok"] is True and row["wired_s"] is not None
    result = prov.sent[1][-1]["content"][0]
    assert result["is_error"] is False and "/stage/camera1" in result["content"]


def test_each_round_records_the_replies_and_what_landed():
    """The run files carry each call's canned reply and side record, so repairs
    and refusals can be audited after a run (the 2026-12-08 A/B could not)."""
    prov = Scripted(("tool_use", [call("houdini_create_node", type="cameraa_lop")]),
                    ("tool_use", [call("houdini_create_node", 1, type="camera")]),
                    ("end_turn", []))
    seen = []
    pl.run_task(prov, "sys", [], task(0), False, ".", None, on_round=seen.append)
    assert [len(r["replies"]) for r in seen] == [1, 1, 0] and [len(r["sides"]) for r in seen] == [1, 1, 0]
    assert seen[0]["replies"][0]["status"] == "error" and isinstance(seen[0]["sides"][0], dict)
    json.dumps(seen)  # the rows go to a jsonl file


def test_a_wrong_type_name_counts_as_a_failed_create_and_goes_back_as_an_error():
    prov = Scripted(("tool_use", [call("houdini_create_node", type="cameraa_lop")]),
                    ("tool_use", [call("houdini_create_node", 1, type="camera")]),
                    ("end_turn", []))
    row = pl.run_task(prov, "sys", [], task(0), False, ".", None)
    assert row["failed_creates"] == 1 and row["completed"] and row["first_ok"] is False
    first_result = prov.sent[1][-1]["content"][0]
    assert first_result["is_error"] is True and "Couldn't find node type" in first_result["content"]


def test_a_model_that_never_stops_calling_tools_is_not_completed():
    prov = Scripted(*[("tool_use", [call("houdini_get_parm", k, node="/stage/camera1", parm="x")])
                      for k in range(10)])
    row = pl.run_task(prov, "sys", [], task(11), False, ".", None)
    assert row["rounds"] == pl.MAX_ROUNDS and row["ended_by"] == "round_cap" and not row["completed"]


def test_a_length_stop_is_not_completed():
    row = pl.run_task(Scripted(("length", [])), "sys", [], task(16), False, ".", None)
    assert row["ended_by"] == "length" and not row["completed"]


def test_the_end_turn_check_ends_the_task_after_its_round():
    prov = Scripted(("tool_use", [call("houdini_create_node", type="sphere")]), ("end_turn", []))
    seen = []

    def check(calls, results, misses):
        seen.append((len(calls), [r["is_error"] for r in results]))
        return "Built it."
    row = pl.run_task(prov, "sys", [], task(2), False, ".", check)
    assert row["ended_by"] == "build_landed" and row["rounds"] == 1 and row["completed"]
    assert seen == [(1, [False])]


def test_every_round_is_logged():
    rounds = []
    prov = Scripted(("tool_use", [call("houdini_create_node", type="cube")]), ("end_turn", []))
    pl.run_task(prov, "sys", [], task(4), False, ".", None, rounds.append)
    assert [r["round"] for r in rounds] == [1, 2] and rounds[0]["pred_n"] == 20


def _rows(walls, failed=0, done=True, cls="multi", rounds=1, correct=True, bad_parms=0, pairs=1, task=7):
    return [{"task": task, "cls": cls, "task_wall_s": w, "failed_creates": failed, "completed": done, "rounds": rounds,
             "correct": correct, "bad_parms": bad_parms, "set_pairs": pairs} for w in walls]


OPEN = dict(max_failed_creates=0, min_completed=0, min_correct=0, max_p90=1e6, max_bad_parms=10 ** 6,
            max_rig_s=1e6)


def _value(line):
    return float(line.split("charged_rounds=")[1].split()[0])


def test_the_score_is_charged_rounds_when_every_gate_holds():
    rows = _rows([1.0, 2.0, 6.0], rounds=2) + _rows([50.0, 60.0], cls="one", task=0, rounds=3)
    line = pl.score(rows, **OPEN)
    assert _value(line) == 2 * 3 + 3 * 2 and "GATED" not in line and "completed=5/5" in line
    assert "multi_mean_s=3.0" in line, "the multi class's mean wall time stays on the line for the record"
    assert "p90_done_s=60.0" in line, "p90 is over every task but the rig task"


def test_p90_leaves_out_the_rig_task():
    """The rig task's ~20 s reps sat on the p90 cut, so p90 tracked how many rig
    reps finished (2026-12-08 A/B). It has its own gate, rig_s."""
    rows = _rows([30.0] * 5, task=pl.RIG_TASK) + _rows([1.0, 2.0, 3.0], task=0)
    line = pl.score(rows, **{**OPEN, "max_p90": 3.0})
    assert "p90_done_s=3.0" in line and "GATED" not in line
    assert "rig_s=30.0" in line


def test_an_incorrect_task_is_charged_the_round_cap():
    honest = _rows([1.0], rounds=4) + _rows([1.0], rounds=5)
    gave_up = _rows([1.0], rounds=4) + _rows([1.0], rounds=1, correct=False)
    assert _value(pl.score(honest, **OPEN)) == 9
    assert _value(pl.score(gave_up, **OPEN)) == 4 + pl.MAX_ROUNDS, "quitting early never scores better"
    assert pl.charged_rounds(_rows([1.0], rounds=2, correct=None)) == pl.MAX_ROUNDS


@pytest.mark.parametrize("gate, value, rows", [
    ("max_failed_creates", 1, _rows([1.0, 2.0], failed=1)),
    ("min_completed", 1, _rows([1.0, 2.0], done=False)),
    ("min_correct", 2, _rows([1.0]) + _rows([2.0], correct=False)),
    ("max_p90", 1.5, _rows([1.0, 2.0], task=6)),
    ("max_bad_parms", 0, _rows([1.0], bad_parms=1)),
    ("max_rig_s", 1.0, _rows([1.0, 2.0])),
    ("max_rig_s", 100.0, _rows([1.0, 2.0], task=6)),  # the rig task never ran
])
def test_each_gate_trips_to_the_failure_score(gate, value, rows):
    line = pl.score(rows, **{**OPEN, gate: value})
    assert f"charged_rounds={pl.FAILED_SCORE}" in line and "GATED=" in line


def test_no_rows_or_a_failed_guard_score_as_a_failure():
    for rows, guard in (([], None), (_rows([1.0]), ["tool set changed"])):
        line = pl.score(rows, **OPEN, guard_failure=guard)
        assert f"charged_rounds={pl.FAILED_SCORE}" in line


def test_rounds_and_set_pairs_are_no_longer_gates():
    assert "max_rounds" not in pl.GATES and "min_multi_set_pairs" not in pl.GATES
    with pytest.raises(SystemExit):
        pl.build_parser().parse_args(["u", "x", "--repo", ".", "--max-rounds", "3"])


def test_the_score_line_matches_the_missions_regex():
    import re
    mission = json.loads((PROBES.parent / "missions" / "synapse_fewer_rounds.json").read_text(encoding="utf-8"))
    for rows, want in ((_rows([1.5, 2.5], rounds=3), 6.0), (_rows([1.0], failed=3), pl.FAILED_SCORE)):
        m = re.search(mission["metric"]["regex"], pl.score(rows, **OPEN))
        assert m and float(m.group(1)) == want


def test_the_mission_passes_every_gate_the_score_has():
    mission = json.loads((PROBES.parent / "missions" / "synapse_fewer_rounds.json").read_text(encoding="utf-8"))
    for g in pl.GATES:
        assert "--" + g.replace("_", "-") in mission["metric"]["cmd"], g


def test_score_without_its_gates_is_refused():
    with pytest.raises(SystemExit):
        pl.main(["http://127.0.0.1:1", "x", "--repo", ".", "--score"])
    with pytest.raises(SystemExit):
        pl.main(["http://127.0.0.1:1", "x", "--repo", ".", "--score", "--max-failed-creates", "0",
                 "--min-completed", "40"])


def test_the_end_turn_check_is_read_from_the_trees_source(tmp_path):
    panel = tmp_path / "python" / "synapse" / "panel"
    panel.mkdir(parents=True)
    (panel / "claude_worker.py").write_text(
        "import os\nfrom PySide6 import QtCore  # never imported by the probe\n"
        "END_TURN_ON_BUILD_ENV = 'SYNAPSE_END_TURN_ON_BUILD'\nBUILD_TOOLS = frozenset({'b'})\n"
        "def _end_turn_after_build(calls, results, misses):\n"
        "    return 'ok' if os.environ.get(END_TURN_ON_BUILD_ENV) else None\n", encoding="utf-8")
    check = pl.load_end_turn_check(str(tmp_path))
    assert check is not None and check([], [], []) in (None, "ok")
    (panel / "claude_worker.py").write_text("x = 1\n", encoding="utf-8")
    assert pl.load_end_turn_check(str(tmp_path)) is None


def test_the_rig_task_stays_a_gate_on_time():
    """Fewer rounds that make task 7 slower still fail: its mean time is a no-worse gate."""
    base = _rows([20.0, 22.0], task=7, rounds=6)
    slower = _rows([30.0, 32.0], task=7, rounds=4)
    assert _value(pl.score(slower, **{**OPEN, "max_rig_s": 25.0})) == pl.FAILED_SCORE
    assert _value(pl.score(base, **{**OPEN, "max_rig_s": 25.0})) == 12
