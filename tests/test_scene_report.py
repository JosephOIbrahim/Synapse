"""The scene report: plain code reads, says what is broken and what was not read.

Pure Python: no hou. The probe harness/probes/deep_look_probe.py runs it in Houdini.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from synapse.panel import report_action
from synapse.server import deep_look, introspection, scene_report
from tests.test_deep_look import Node, copper, scene, vop

HEAD = {"file": "/show/shot.hip", "name": "shot.hip", "build": "22.0.508", "unsaved": True,
        "frames": (1001.0, 1048.0), "read_at": "2026-12-23 15:00"}


def gather(top, **head):
    return scene_report.gather(top, introspection._node_issues, {**HEAD, **head})


def test_it_names_what_is_broken_and_keeps_houdini_apart_from_the_checks(tmp_path):
    top = scene(copper(tmp_path), Node("bad", "attribwrangle", errors=["Syntax error"]))
    report = gather(top)
    assert [r["path"] for r in report["houdini"]] == ["/stage/materiallibrary1/bad"]
    assert any(r["path"].endswith("/copper/rough_tex") for r in report["checks"])
    assert not any("SYNAPSE check" in r["text"] for r in report["checks"])
    text = scene_report.chat_text(report, "/r/shot.html")
    assert text.startswith("**Houdini reports errors on 1 node; SYNAPSE's own checks found ")
    assert "every level" in text and "`/r/shot.html`" in text


def test_it_counts_what_is_there_by_network(tmp_path):
    report = gather(scene(copper(tmp_path)))
    assert report["networks"] == [{"path": "/stage", "nodes": 10, "inside_assets": 0,
                                   "problems": report["networks"][0]["problems"]}]
    assert report["types"][0] == {"category": "Vop", "type": "mtlximage", "count": 5}


def test_a_clean_scene_is_not_called_right():
    report = gather(scene(Node("ok", "null")))
    assert scene_report.SAFE_WORDS in scene_report.chat_text(report)
    assert "nothing was rendered" in scene_report.chat_text(report)


def test_a_reading_cut_short_says_where_and_never_claims_every_level(monkeypatch):
    monkeypatch.setattr(scene_report, "NODE_CAP", 3)
    report = gather(scene(*[Node("n%d" % i) for i in range(9)]))
    text = scene_report.chat_text(report)
    assert "not all of the scene" in text and "every level" not in text
    assert "Reading stopped at the node limit after 3 nodes. /stage/materiallibrary1/n0" in text
    assert "/stage/materiallibrary1/n8" in scene_report.as_html(report)


def test_uncooked_nodes_and_textures_not_looked_for_are_listed(monkeypatch, tmp_path):
    monkeypatch.setattr(deep_look.shader_read, "DISK_SECONDS", -1)
    page = scene_report.as_html(gather(scene(copper(tmp_path), Node("slow", uncooked=True))))
    assert "1 node has not cooked" in page and "/stage/materiallibrary1/slow" in page
    assert "gone.exr" in page or "copper_metal.exr" in page


def test_a_locked_assets_own_fault_says_it_is_inside():
    asset = Node("asset1", "thing", locked=True, errors=["inner failed"],
                 children=[Node("core", errors=["divide by zero"])])
    page = scene_report.as_html(gather(scene(asset)))
    assert "inside the locked asset /stage/materiallibrary1/asset1" in page


def test_text_from_the_scene_cannot_become_markup():
    page = scene_report.as_html(gather(scene(Node("x", errors=["<script>alert(1)</script>"])),
                                       name="<b>.hip"))
    assert "<script>" not in page and "&lt;script&gt;" in page and "<b>.hip" not in page


def test_a_saved_report_never_replaces_one(tmp_path, monkeypatch):
    monkeypatch.setattr(report_action.time, "strftime", lambda _f: "20261223-150000")
    report = gather(scene(Node("ok")), name="a b/../c.hip")
    first, second = report_action.save(report, tmp_path), report_action.save(report, tmp_path)
    assert first != second and first.parent == second.parent == tmp_path
    assert first.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


def test_a_report_that_cannot_be_saved_is_still_shown(monkeypatch):
    monkeypatch.setattr(report_action, "read_scene", lambda: gather(scene(Node("ok"))))
    monkeypatch.setattr(report_action, "save", lambda _r: (_ for _ in ()).throw(OSError("disk full")))
    text = report_action.make(lambda fn, timeout: fn())
    assert "could not be saved: disk full" in text and "Full report:" not in text


# -- the panel ----------------------------------------------------------------

@pytest.fixture
def panel(monkeypatch):
    from tests.qt_stub_window import qt_stub_window
    with qt_stub_window():
        from synapse.panel import synapse_panel as sp
    said, answers = [], []
    monkeypatch.setattr("synapse.server.main_thread.run_on_main", lambda fn, **_kw: fn())
    monkeypatch.setattr(sp, "_ACTIVE_PANEL_WORKERS", set())
    self = SimpleNamespace(
        _messages=[], _worker=None, _report_launch=lambda fn: fn(),
        _chat=SimpleNamespace(append_system_message=said.append,
                              append_synapse_message=lambda text, signed=None: answers.append((text, signed))))
    for name in ("_run_report", "_report_worker", "_report_done", "_spatial_remember"):
        setattr(self, name, getattr(sp.SynapsePanel, name).__get__(self))
    monkeypatch.setattr("synapse.server.session_store.save_conversation_pinned", lambda *_a: None)
    return SimpleNamespace(self=self, said=said, answers=answers, sp=sp)


def test_report_is_answered_without_the_model(panel, monkeypatch):
    monkeypatch.setattr(report_action, "make", lambda _run: "the report")
    assert panel.sp.SynapsePanel._send(panel.self, " /Report ") is True
    assert panel.answers == [("the report", report_action.SIGNED)]
    assert [m["role"] for m in panel.self._messages] == ["user", "assistant"]
    assert panel.self._report_running is False


def test_a_failed_read_says_why_and_can_be_asked_again(panel, monkeypatch):
    monkeypatch.setattr(report_action, "make", lambda _run: (_ for _ in ()).throw(RuntimeError("busy")))
    assert panel.self._run_report() is True
    assert "could not be read: busy" in panel.said[-1] and not panel.answers
    assert panel.self._report_running is False


def test_it_waits_for_a_running_task(panel):
    panel.sp._ACTIVE_PANEL_WORKERS.add(object())
    assert panel.self._run_report() is False
    assert panel.said == [report_action.BUSY]


def rows(*texts, level="error"):
    return [{"path": path, "level": level, "text": text} for path, text in texts]


def shown(*texts):
    report = gather(scene(Node("ok", "null")))
    report["houdini"] = rows(*texts)
    return [line for line in scene_report.chat_text(report).splitlines() if line.startswith("- ")]


OTHERS = [("/stage/n%s" % word, "%s went wrong" % word) for word in ("one", "two", "three", "four", "five", "six")]


def test_errors_of_one_kind_take_one_line_and_a_missing_file_is_always_seen():
    looks = [("/", "Unknown node type 'pxr%d', using a stand-in." % n) for n in range(12)]
    gone = [("/obj/geo1/file%d" % n, "Broken, its file isn't on disk: /show/a%d.bgeo.sc" % n) for n in (1, 2)]
    lines = shown(*looks, *OTHERS, *gone)
    assert lines[0] == ("- /obj/geo1/file1: Broken, its file isn't on disk: /show/a1.bgeo.sc "
                        "(and 1 more like it: /show/a2.bgeo.sc on /obj/geo1/file2)")
    assert lines[1] == ("- /: Unknown node type 'pxr0', using a stand-in. (and 11 more like it: 'pxr1'; 'pxr2'; 'pxr3' and 8 more)")
    assert lines[-1] == "- 3 more in the full report"


@pytest.mark.parametrize("text", ['Unable to read file "/show/tex/wood.rat".', "Cannot open /show/a.bgeo.sc: no such file",
                                  "Couldn't find file C:/show/a.abc", "Texture wood.rat not found"])
def test_houdinis_own_words_for_a_missing_file_come_first_too(text):
    assert shown(*OTHERS, ("/mat/wood", text))[0] == "- /mat/wood: " + text


@pytest.mark.parametrize("texts,groups", [
    (("Syntax error in line 3", "Syntax error in line 9", "No geometry"), [2, 1]),
    (("Can't find the camera. It can't be rendered.", "Can't open the grid. It can't be rendered."), [1, 1]),
    (("a" * 700 + "1", "a" * 700 + "2"), [1, 1])])
def test_messages_that_differ_in_their_words_stay_apart(texts, groups):
    assert [len(kind) for kind in scene_report.by_kind(rows(*(("/a", t) for t in texts)))] == groups


def test_every_name_two_messages_differ_in_is_shown():
    line, = shown(("/a", 'Missing attribute "Cd" (3, expected 4)'), ("/a", 'Missing attribute "uv" (2, expected 1)'))
    assert '"Cd"' in line and '"uv", 2, 1' in line


def test_a_long_message_is_compared_quickly():
    import time
    began = time.perf_counter()
    scene_report.by_kind(rows(*(("/a", "x.-~$" * 8000 + str(n)) for n in range(50))))
    assert time.perf_counter() - began < 1


def test_what_houdini_may_keep_from_another_scene_is_one_line_that_says_so():
    top = Node("", errors=["Unknown node type 'pxr1'", "Unknown node type 'pxr2'", "No geometry"])
    new, saved = (scene_report.gather(top, introspection._node_issues, {**HEAD, "new_file": n}) for n in (True, False))
    row, = new["houdini"]
    assert row["level"] == "warning" and "holds 3 messages" in row["text"] and "may be about a scene that was open before" in row["text"]
    assert "pxr1" in row["text"] and len(saved["houdini"]) == 3
