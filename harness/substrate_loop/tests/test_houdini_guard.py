"""The Houdini guard's process list: every Houdini image that holds the GPU
or a live session stops the loop, and targets.json never drops one.

    python -m pytest harness/substrate_loop/tests -q
"""
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import houdini_guard  # noqa: E402

NEW = ("hescape", "hmaster", "hmaster-ng", "karma", "hython3.13", "hedu", "heducation")


@pytest.mark.parametrize("image", ["hescape.exe", "hmaster.exe", "hmaster-ng.exe", "karma.exe",
                                   "husk.exe", "hython3.13.exe", "HEscape.EXE", "Karma"])
def test_each_houdini_image_stops_the_loop(image):
    state, hits = houdini_guard.check(lister=lambda: [n.lower().removesuffix(".exe")
                                                      for n in ["explorer.exe", image]])
    assert state == houdini_guard.RUNNING and hits


def test_karma_and_husk_are_separate_entries():
    """karma.exe launches husk.exe; either alone can hold the GPU."""
    assert {"karma", "husk"} <= set(houdini_guard.DEFAULT_PROCESSES)


@pytest.mark.parametrize("image", ["hserver", "sesinetd", "hkey", "explorer", "karmaview"])
def test_license_daemons_and_lookalikes_stay_clear(image):
    assert houdini_guard.check(lister=lambda: [image])[0] == houdini_guard.CLEAR


def test_targets_json_list_covers_every_default():
    """targets.json overrides the default list, so it must not drop an entry."""
    listed = json.loads((HERE / "targets.json").read_text(encoding="utf-8"))["houdini_processes"]
    assert set(houdini_guard.DEFAULT_PROCESSES) <= set(listed)
    for name in NEW:
        assert name in listed


def test_unreadable_process_list_is_unknown_not_clear():
    def boom():
        raise OSError("tasklist missing")
    assert houdini_guard.check(lister=boom)[0] == houdini_guard.UNKNOWN
