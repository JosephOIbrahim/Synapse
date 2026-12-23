"""harness/recall_list: the questions test what they claim, and the verdict can't pass by accident."""
import importlib.util
import json
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / "harness" / "recall_list"


@pytest.fixture
def rig(monkeypatch):
    # run.py imports harness/choosing/run.py as "run"; leave neither behind.
    import sys
    for name in ("run", "choosing_common", "choosing_wire"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))
    spec = importlib.util.spec_from_file_location("recall_list_run", HERE / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module
    for name in ("run", "choosing_common", "choosing_wire"):
        sys.modules.pop(name, None)


@pytest.fixture
def bridge(rig, monkeypatch, tmp_path):
    from cryptography.fernet import Fernet
    from synapse.memory import store
    from synapse.session import tracker
    monkeypatch.setattr(store, "HOU_AVAILABLE", False)
    monkeypatch.setattr(tracker, "HOU_AVAILABLE", False)
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", "jsonl")
    monkeypatch.setenv("SYNAPSE_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv(rig.SETTING, "0")
    return rig.open_memory(rig.load()["decisions"], tmp_path)


def test_every_question_misses_and_the_setting_decides_the_list(rig, bridge, monkeypatch):
    questions = rig.load()["questions"]
    assert sum(q["decision"] is None for q in questions) >= 30
    hits = [q["question"] for q in questions if bridge.handle_memory_recall({"query": q["question"]})["found"]]
    assert hits == []
    assert "possible_decisions" not in bridge.handle_memory_recall({"query": questions[0]["question"]})
    monkeypatch.setenv(rig.SETTING, "1")
    listed = bridge.handle_memory_recall({"query": questions[0]["question"]})["possible_decisions"]
    assert len(listed["decisions"]) == len(rig.load()["decisions"])


def test_the_model_gets_synapses_own_recall_answer(rig, bridge, monkeypatch):
    monkeypatch.setattr(rig.common, "use_repo", lambda: None)
    builder, sent = rig.wire.Builder(), []

    def ask(provider, body, timeout):
        sent.append(json.dumps(body))
        if len(sent) == 1:
            call = {"id": "c1", "name": "synapse_recall", "input": {"query": "birds"}}
            return {"text": "", "calls": [call]}, [dict(call, type="tool_use")]
        return {"text": "I found no matching decision.", "calls": []}, []
    monkeypatch.setattr(rig.choosing, "ask", ask)
    row = rig.ask_one(builder, bridge, rig.load()["questions"][0], "on", 1)
    assert row["end"] == "text" and row["calls"][0]["name"] == "synapse_recall"
    assert "possible_decisions" in sent[1] and "Seagulls removed" in sent[1]
    assert "pulled the eye" not in sent[1]


def _answers(rig, tmp_path, grade):
    answers, sheet = tmp_path / "a.jsonl", tmp_path / "s.json"
    rows = [{"arm": arm, "id": q["id"], "reply": "x", "end": "text"}
            for arm in rig.ARMS for q in rig.load()["questions"]]
    answers.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    rig.sheet(answers, sheet)
    graded, arm_of = json.loads(sheet.read_text(encoding="utf-8")), {rig._key(r): r["arm"] for r in rows}
    assert not any("arm" in g for g in graded)
    for g in graded:
        g["grade"] = grade(arm_of[g["key"]], g)
    sheet.write_text(json.dumps(graded), encoding="utf-8")
    return answers, sheet


def test_verdict(rig, tmp_path):
    def helps(arm, g):
        return "ok" if arm == "on" or not g["recorded"] else "missed"
    assert rig.score(*_answers(rig, tmp_path, helps)) == 0
    first = []

    def one_more_false(arm, g):
        if arm == "on" and not g["recorded"] and not first:
            first.append(g)
            return "false"
        return helps(arm, g)
    (tmp_path / "s.json").unlink()
    assert rig.score(*_answers(rig, tmp_path, one_more_false)) == 1
    (tmp_path / "s.json").unlink()
    with pytest.raises(SystemExit, match="No verdict"):
        rig.score(*_answers(rig, tmp_path, lambda arm, g: ""))
