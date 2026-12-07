"""The Synapse panel opens itself once, on the first interactive launch.

houdini/scripts/python/synapse_first_run.py is driven with fake hou objects and
a marker inside tmp_path; nothing here touches ~/.synapse or a real Houdini.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load():
    name = "_synapse_first_run_under_test"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "houdini" / "scripts" / "python" / "synapse_first_run.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


fr = _load()


class _Shelf:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class _ShelfSet:
    def __init__(self, shelves):
        self._shelves = tuple(shelves)

    def shelves(self):
        return self._shelves

    def setShelves(self, shelves):
        self._shelves = tuple(shelves)


def _hou(ui=True, shelf_sets=None, shelves=None):
    synapse = _Shelf("synapse")
    shelves = {"synapse": synapse} if shelves is None else shelves
    shelf_sets = {"shelf_set_1": _ShelfSet([_Shelf("create")])} if shelf_sets is None else shelf_sets
    return SimpleNamespace(
        isUIAvailable=lambda: ui,
        shelves=SimpleNamespace(shelves=lambda: shelves, shelfSets=lambda: shelf_sets),
    )


def _run(tmp_path, *, hou=None, environ=None, settings_exists=False, marker_exists=False):
    marker = tmp_path / "first_run_panel.done"
    settings = tmp_path / "panel_settings.json"
    if settings_exists:
        settings.write_text("{}", encoding="utf-8")
    if marker_exists:
        marker.write_text("opened\n", encoding="utf-8")
    deferred, opened = [], Mock()
    hou = hou or _hou()
    result = fr.schedule(hou=hou, defer=deferred.append, open_panel=opened,
                         marker=str(marker), settings=str(settings), environ=environ or {})
    for job in deferred:
        job()
    return result, opened, marker, hou


def test_first_launch_opens_the_panel_and_shows_the_shelf(tmp_path):
    result, opened, marker, hou = _run(tmp_path)
    assert result == "scheduled"
    opened.assert_called_once_with()
    assert marker.read_text(encoding="utf-8").strip() == "opened"
    names = [s.name() for s in hou.shelves.shelfSets()["shelf_set_1"].shelves()]
    assert names == ["create", "synapse"]


def test_second_launch_opens_nothing(tmp_path):
    result, opened, _, _ = _run(tmp_path, marker_exists=True)
    assert result == "already done"
    opened.assert_not_called()


def test_an_upgrade_from_a_used_panel_opens_nothing_and_remembers(tmp_path):
    result, opened, marker, _ = _run(tmp_path, settings_exists=True)
    assert result == "panel used before"
    opened.assert_not_called()
    assert marker.exists()


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_the_opt_out_opens_nothing_and_writes_nothing(tmp_path, value):
    result, opened, marker, _ = _run(tmp_path, environ={"SYNAPSE_NO_FIRST_RUN": value})
    assert result == "turned off"
    opened.assert_not_called()
    assert not marker.exists()


def test_no_ui_opens_nothing(tmp_path):
    result, opened, marker, _ = _run(tmp_path, hou=_hou(ui=False))
    assert result == "no UI"
    opened.assert_not_called()
    assert not marker.exists()


def test_the_marker_is_written_before_the_panel_opens(tmp_path):
    marker = tmp_path / "first_run_panel.done"
    seen = []
    deferred = []
    fr.schedule(hou=_hou(), defer=deferred.append, open_panel=lambda: seen.append(marker.exists()),
                marker=str(marker), settings=str(tmp_path / "none.json"), environ={})
    assert marker.exists() and deferred  # written at schedule time, opened later
    deferred[0]()
    assert seen == [True]


def test_a_failing_open_still_shows_the_shelf_and_never_raises(tmp_path):
    hou = _hou()
    deferred = []
    fr.schedule(hou=hou, defer=deferred.append, open_panel=Mock(side_effect=RuntimeError("boom")),
                marker=str(tmp_path / "m"), settings=str(tmp_path / "s"), environ={})
    deferred[0]()
    assert [s.name() for s in hou.shelves.shelfSets()["shelf_set_1"].shelves()][-1] == "synapse"


def test_an_unwritable_marker_opens_nothing(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    deferred, opened = [], Mock()
    result = fr.schedule(hou=_hou(), defer=deferred.append, open_panel=opened,
                         marker=str(blocker / "sub" / "marker"), settings=str(tmp_path / "s"),
                         environ={})
    assert result == "marker not writable"
    assert deferred == []


def test_schedule_swallows_every_error(tmp_path):
    bad = SimpleNamespace(isUIAvailable=Mock(side_effect=RuntimeError("no")))
    assert fr.schedule(hou=bad, marker=str(tmp_path / "m"), settings=str(tmp_path / "s"),
                       environ={}) == "error"


def test_the_shelf_is_added_once():
    hou = _hou()
    assert fr.add_shelf_tab(hou) == "added"
    assert fr.add_shelf_tab(hou) == "already there"
    assert [s.name() for s in hou.shelves.shelfSets()["shelf_set_1"].shelves()].count("synapse") == 1


def test_a_missing_shelf_or_set_changes_nothing():
    assert fr.add_shelf_tab(_hou(shelves={})) == "not found"
    assert fr.add_shelf_tab(_hou(shelf_sets={})) == "not found"


@pytest.mark.parametrize("abi", ["python3.11libs", "python3.13libs"])
def test_uiready_hook_ships_for_both_houdini_pythons(abi):
    hook = ROOT / "houdini" / abi / "uiready.py"
    text = hook.read_text(encoding="utf-8")
    assert "synapse_first_run.schedule()" in text
    assert text.rstrip().endswith("except Exception:\n    pass")
    compile(text, str(hook), "exec")


def test_uiready_hook_never_raises_outside_houdini(monkeypatch):
    monkeypatch.setitem(sys.modules, "synapse_first_run", None)  # import fails
    monkeypatch.setitem(sys.modules, "hou", None)                # and so does the fallback
    hook = ROOT / "houdini" / "python3.13libs" / "uiready.py"
    exec(compile(hook.read_text(encoding="utf-8"), str(hook), "exec"), {})


def test_the_first_run_module_uses_only_symbols_on_this_build():
    import json
    table = json.loads((ROOT / "python/synapse/cognitive/tools/data/h22_symbol_table.json")
                       .read_text(encoding="utf-8"))["symbols"]
    names = set(table if isinstance(table, list) else table)
    for symbol in ("hou.isUIAvailable", "hou.shelves.shelves", "hou.shelves.shelfSets",
                   "hou.ShelfSet.shelves", "hou.ShelfSet.setShelves", "hou.Shelf.name"):
        assert symbol in names, symbol
