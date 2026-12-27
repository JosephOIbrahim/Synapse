"""An earlier save and an earlier decision are not lost without a word."""
import errno
import importlib
import pathlib

import pytest

pytest.importorskip("PySide6")
from synapse.memory import store                                                            # noqa: E402
from synapse.panel import decision_action                                                   # noqa: E402
from synapse.prompts import decisions, scene_file                                           # noqa: E402
from test_decisions_said import standing, studio                                            # noqa: E402,F401
from test_go_back_and_again import held                                                     # noqa: E402,F401
from test_prompt_panel import panel                                                         # noqa: E402,F401
from test_save_beside_decisions import both, saved, waits                                   # noqa: E402,F401
from test_scene_save import shot                                                            # noqa: E402,F401

ASK = "what have we decided so far?"


@pytest.mark.parametrize("line", ["don't overwrite, save the scene", "save the scene so the old one stays", "save so i keep the old one",
                                  "don\u2019t overwrite the old one, save", "save the file so i have a backup"])
def test_the_old_file_is_kept_when_the_line_says_so(both, line):                    # noqa: F811
    both._send(line)
    assert waits(both) == "scene_save" and saved(both) == [] and "shot_v004.hip" in both.said[-1]
    both._send("yes")
    assert saved(both) == ["shot_v004.hip"]


@pytest.mark.parametrize("line", ["save the scene", "save over the old one", "save the scene before i lose it", "overwrite the old file",
                                  "save the scene, last time it crashed", "save the scene because i have a meeting"])
def test_a_plain_save_is_still_one(line):
    assert scene_file.read(line) == ("scene_save", {"how": "over", "sure": True})


def _reopen(studio, tmp_path):                                                      # noqa: F811
    studio.bridge._synapse.store.retire()
    studio.bridge._synapse = store.SynapseMemory(str(tmp_path))


@pytest.mark.parametrize("good", [0, 1])
def test_a_damaged_file_is_not_an_empty_one(studio, tmp_path, monkeypatch, good):   # noqa: F811
    studio._send("the key stays at 5.5")
    studio._send("the fill stays at 2")
    studio.bridge._synapse.store.flush()
    file = next(pathlib.Path(tmp_path).rglob("memory.jsonl"))
    lines = file.read_text().splitlines()
    file.write_text("\n".join(lines[:good] + [line[:40] for line in lines[good:]]) + "\n")
    _reopen(studio, tmp_path)
    studio._send(ASK)
    assert "Some saved decisions can't be read" in studio.said[-1] and decision_action.NONE_YET not in studio.said[-1]
    assert ("key stays at 5.5" in studio.said[-1]) == bool(good)


def test_what_a_second_houdini_saved_counts_at_once(studio, tmp_path):              # noqa: F811
    first, second = studio.bridge._synapse, store.SynapseMemory(str(tmp_path))
    studio._send("the key stays at 5.5")
    first.store.flush()
    studio.bridge._synapse = second
    studio._send(ASK)
    assert "The key stays at 5.5" in studio.said[-1]
    assert [d["guards"] for d in standing(studio)][0]


def test_a_file_that_is_half_written_is_read_later(studio, tmp_path):               # noqa: F811
    first, second = studio.bridge._synapse, store.SynapseMemory(str(tmp_path))
    studio._send("the key stays at 5.5")
    first.store.flush()
    file = next(pathlib.Path(tmp_path).rglob("memory.jsonl"))
    whole = file.read_text()
    file.write_text(whole[:-60])
    assert second.standing_decisions() == [] and second.standing_decisions() == []
    file.write_text(whole)
    assert len(second.standing_decisions()) == 1


def test_a_full_disk_is_not_called_saved(studio, monkeypatch):                      # noqa: F811
    writer = importlib.import_module("synapse.cognitive.tools.write_report")

    def full(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(writer, "write_report", full)
    studio._send("the fill stays at 2")
    card = studio.said[-1]
    assert "not on disk yet" in card and "**Decision saved**" not in card and "Kept in" not in card


@pytest.mark.parametrize("line", ["only render for 1 hour", "only render frames 1 to 24", "only simulate 50 frames"])
def test_how_far_a_run_goes_is_no_decision(line):
    assert decisions.read(line).kind not in (decisions.SAVE, decisions.BOTH)


@pytest.mark.parametrize("line", ["we only render at 2k", "only render frames 1 to 24 from now on", "only render 1001-1100, the client signed it off",
                                  "only sim 1 to 120, that's approved", "only render on the farm, never more than 30 minutes per frame"])
def test_a_rule_for_runs_still_is_one(line):
    assert decisions.read(line).kind in (decisions.SAVE, decisions.BOTH)
