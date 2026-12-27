"""The record on a node and this computer's log: what is kept, what is held back, what gives a forgery away."""
import json

import pytest

from synapse.touched import ledger, record


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "HOME", tmp_path)
    ledger._read.clear()
    yield tmp_path
    ledger._read.clear()


class Node:
    def __init__(self):
        self.held = {}

    def userData(self, key):
        return self.held.get(key)

    def setUserData(self, key, value):
        self.held[key] = value


def change(scene, **more):
    return {"id": record.new_id(), "scene": scene, "when": "2026-12-27T14:20:00Z", "tool": "set_parm", "by": "local",
            "made": False, "set": {"exposure": [3.0, 5.0]}, **more}


def kept(scene, ch):
    ledger.write(scene, "change", id=ch["id"], record=record.digest(ch))
    return ch


def test_a_record_comes_back_and_the_log_knows_it():
    scene, node = record.new_id(), Node()
    record.add(node, kept(scene, change(scene)))
    held = record.load(node)["changes"][-1]
    assert held["set"] == {"exposure": [3.0, 5.0]} and ledger.check(held) and ledger.whole(scene)


@pytest.mark.parametrize("field, value", [("when", "2026-12-28T00:00:00Z"), ("by", "cloud"), ("set", {"exposure": [3.0, 6.0]}),
                                          ("id", "0" * 32), ("scene", "f" * 32), ("scene", "../../etc/passwd")])
def test_a_record_changed_by_hand_is_not_ours(field, value):
    scene = record.new_id()
    ch = kept(scene, change(scene))
    assert ledger.check({**ch, field: value}) is None


def test_a_line_changed_taken_out_or_put_in_breaks_the_log(home, opener):
    text, line = opener
    scene = record.new_id()
    for _ in range(3):
        kept(scene, change(scene))
    path = home / (scene + ".jsonl")
    good = path.read_text().splitlines()

    def after(rows):
        path.write_text("\n".join(rows) + "\n")
        ledger._read.clear()
        return ledger.whole(scene)
    assert after(good)
    assert not after([good[0], good[2]]) and not after([good[1], good[2]])
    edited = [good[0], line(json.dumps({**json.loads(text(good[1])), "id": "x"})), good[2]]
    assert not after(edited) and len(ledger.lines(scene)) == 2


def test_a_second_program_can_add_to_the_same_log(home):
    scene = record.new_id()
    kept(scene, change(scene))
    mine = ledger._read.copy()
    ledger._read.clear()
    kept(scene, change(scene))
    ledger._read.clear()
    ledger._read.update(mine)
    kept(scene, change(scene))
    assert ledger.whole(scene) and len(ledger.lines(scene)) == 3


@pytest.mark.parametrize("text", ["nonsense", "[]", '{"v": 1}', '{"v": 1, "changes": [{"id": 4}]}', "[" * 200000, '{"v": 2, "changes": []}'],
                         ids=("words", "a list", "no changes", "a change of the wrong kind", "too deep", "a later version"))
def test_user_data_that_is_not_a_record(text):
    node = Node()
    node.setUserData(record.KEY, text)
    held = record.load(node)
    assert held["changes"] == [] and held["unreadable"]


def test_only_plain_numbers_go_on_the_node():
    assert record.shown({"raw": 5.0, "keys": []}) == 5.0
    for state in ({"raw": "/jobs/client/tex.exr", "keys": []}, {"raw": None, "keys": [[1, 2]]}, {"raw": "ab", "keys": [], "opaque": True}):
        assert record.shown(state) == record.HELD_BACK


def test_the_oldest_records_go_first_and_are_counted():
    scene, node = record.new_id(), Node()
    for i in range(record.MOST_CHANGES + 3):
        record.add(node, change(scene, set={"i": [i, i + 1]}))
    held = record.load(node)
    assert held["dropped"] == 3 and held["changes"][0]["set"] == {"i": [3, 4]}


def test_an_encrypted_log_reads_the_same_and_shows_nothing(home, opener):
    scene = record.new_id()
    held = kept(scene, change(scene))
    ledger._read.clear()
    assert ledger.check(held) and ledger.whole(scene)
    raw = (home / (scene + ".jsonl")).read_text()
    assert ('"kind": "change"' in raw) == (opener == (str, str))
