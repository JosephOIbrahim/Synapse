"""SYNAPSE saves the scene file when the artist asks, says where, and never writes over another file or under a
new name without a yes."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from synapse.panel import scene_save
from synapse.prompts import reader, scene_file
from synapse.prompts.world import World


class HipFile:
    def __init__(self, path, new=False):
        self.at, self.new, self.saves, self.fails = Path(path).as_posix(), new, [], None        # Houdini gives its paths so

    def path(self):
        return self.at

    def isNewFile(self):
        return self.new

    def save(self, file_name=None):
        if self.fails:
            raise RuntimeError(self.fails)
        self.at, self.new = file_name or self.at, False
        self.saves.append(self.at)
        with open(self.at, "w") as f:
            f.write("scene %d" % len(self.saves) + "." * len(self.saves))


def houdini(path, new=False, licence="Commercial"):
    return SimpleNamespace(hipFile=HipFile(path, new), licenseCategory=lambda: "licenseCategoryType." + licence,
                           getenv=lambda name: Path(path).parent.as_posix() if name == "HIP" else None)


@pytest.fixture
def shot(tmp_path):
    file = tmp_path / "shot_v003.hip"
    file.write_text("old")
    return file


def asks(hou, **values):
    says, kept, nothing = scene_save.plan(values, hou)
    assert not nothing, nothing
    return says, kept


# -- which lines ask for it ------------------------------------------------------------------------

@pytest.mark.parametrize("line", ["save the scene", "Save my work please", "can you save the file?", "ctrl+s", "nice. save the hip",
                                  "save the scene before I break it", "save, houdini keeps freezing"])
def test_a_plain_order_needs_no_yes(line):
    got = reader.read(line, World())
    assert (got.route, got.action) == ("act", "scene_save") and not reader.waits(got) and reader.might(line)


@pytest.mark.parametrize("line, values", [
    ("save it", {"how": "over"}), ("save the scene?", {"how": "over"}), ("I need to save the scene", {"how": "over"}),
    ("save a new version", {"how": "next"}), ("version up the scene", {"how": "next"}), ("save and increment", {"how": "next"}),
    ("save as v012", {"how": "number", "name": "012"}), ("save the scene as Backlight_Test.hip", {"how": "as", "name": "Backlight_Test"}),
    (r"save as D:\shots\Hero Shot\pass 2.hiplc", {"how": "as", "name": "D:/shots/Hero Shot/pass 2"}),
    ("save the scene as wide shot in /mnt/show/a", {"how": "as", "name": "/mnt/show/a/wide shot"})])
def test_anything_less_plain_or_a_new_file_waits_for_a_yes(line, values):
    got = reader.read(line, World())
    assert got.action == "scene_save" and reader.waits(got)
    assert {k: got.values.get(k) for k in values} == values          # the name as it was typed, "Backlight" too


def test_save_as_alone_asks_for_the_name():
    assert reader.read("save the scene under a new name", World()).asks == "name"


@pytest.mark.parametrize("line", [
    "can I save the scene?", "did you save the scene?", "don't save the scene", "save the scene when the sim is done",
    "if it looks good, save the scene", "save the scene, the key needs to be redder", "save the scene and add a light", "save the render as beauty.exr",
    "save the scene as usd", "save the scene as soon as the cache is done", "save this look", "save this as hero lights", "save a new version of the light",
    "I saved the scene", "overwrite the exposure on the key", "save the camera", "how do I save as a new version", "save time on the render"])
def test_a_line_that_only_speaks_of_saving_saves_nothing(line):
    got = reader.read(line, World())
    assert got.action != "scene_save"


def test_the_model_is_told_that_it_cannot_save():
    assert "never say that it was saved" in scene_file.for_the_model("make the key warmer and save the scene")
    assert not scene_file.for_the_model("make the key warmer") and not scene_file.for_the_model("how do I save time on this render")


def test_no_tool_that_the_panel_gives_the_model_saves_the_scene():
    from synapse.panel.worker_policy import is_tool_advertised_for_worker
    assert not is_tool_advertised_for_worker("houdini_execute_python")


# -- the file ----------------------------------------------------------------------------------------

def test_the_open_file_is_saved_and_named(shot):
    hou = houdini(shot)
    says, kept = asks(hou, how="over")
    assert kept["itself"] and shot.read_text() == "old"
    assert scene_save.do(kept, hou) == "Saved %s." % shot.as_posix() and hou.hipFile.saves == [shot.as_posix()]


def test_an_untitled_scene_needs_a_name(tmp_path):
    hou = houdini(tmp_path / "untitled.hip", new=True)
    for how in ("over", "next"):
        assert scene_save.plan({"how": how}, hou)[2] == scene_save.NEEDS_NAME
    says, kept = asks(hou, how="as", name="first")
    assert (tmp_path / "first.hip").as_posix() in says and not kept["itself"]


def test_a_new_version_follows_the_highest_and_goes_over_nothing(shot, tmp_path):
    (tmp_path / "shot_v007.hiplc").write_text("later")
    hou = houdini(shot)
    says, kept = asks(hou, how="next")
    assert kept["target"] == (tmp_path / "shot_v008.hip").as_posix() and "shot_v003.hip stays" in says
    assert scene_save.do(kept, hou) == "Saved %s." % (tmp_path / "shot_v008.hip").as_posix() and shot.read_text() == "old"


def test_a_file_that_is_there_is_named_as_one(shot, tmp_path):
    (tmp_path / "other.hip").write_text("somebody's")
    says, kept = asks(houdini(shot), how="as", name="other")
    assert "is there already" in says and "is lost" in says and not kept["itself"]
    assert asks(houdini(shot), how="number", name="7")[1]["target"].endswith("shot_v007.hip")


def test_nothing_is_written_when_the_file_or_the_scene_changed_since_the_question(shot, tmp_path):
    hou = houdini(shot)
    _says, new = asks(hou, how="as", name="next")
    (tmp_path / "next.hip").write_text("somebody was faster")
    assert "Nothing was saved" in scene_save.do(new, hou)
    _says, over = asks(hou, how="over")
    shot.write_text("changed by somebody")
    assert "changed on disk" in scene_save.do(over, hou)
    _says, over = asks(hou, how="over")
    hou.hipFile.at = (tmp_path / "another.hip").as_posix()
    assert scene_save.do(over, hou) == scene_save.MOVED and hou.hipFile.saves == []


def test_a_limited_licence_writes_its_own_ending_and_that_is_asked(shot, tmp_path):
    hou = houdini(shot, licence="Indie")
    (tmp_path / "shot_v003.hiplc").write_text("yesterday's")
    says, kept = asks(hou, how="over")
    assert kept["target"].endswith(".hiplc") and not kept["itself"] and "is there already" in says


def test_a_folder_that_is_missing_and_an_error_are_told(shot, tmp_path):
    hou = houdini(shot)
    assert "There is no folder" in scene_save.plan({"how": "as", "name": "/no/such/place/a"}, hou)[2]
    assert asks(hou, how="as", name="$HIP/b")[1]["target"] == (tmp_path / "b.hip").as_posix()
    hou.hipFile.fails = "Permission denied"
    said = scene_save.do(asks(hou, how="over")[1], hou)
    assert "was not saved" in said and "Permission denied" in said


# -- through the panel ---------------------------------------------------------------------------------

from test_prompt_panel import NO_MODEL, panel  # noqa: E402,F401


@pytest.fixture
def scene(panel, monkeypatch, shot):  # noqa: F811
    from synapse.panel import prompt_drive
    hou = houdini(shot)
    monkeypatch.setattr(prompt_drive, "_hou", lambda: hou)
    return SimpleNamespace(send=panel._send, said=panel.said, hou=hou, saves=hou.hipFile.saves, panel=panel)


def test_save_the_scene_saves_it(scene, shot):
    assert scene.send("save the scene") is True
    assert scene.saves == [shot.as_posix()] and scene.said == ["Saved %s." % shot.as_posix()]


def test_a_new_version_waits_and_a_no_writes_nothing(scene, tmp_path):
    scene.send("save a new version")
    assert not scene.saves and "shot_v004.hip" in scene.said[-1]
    scene.send("no")
    scene.send("yes")
    assert not scene.saves and not (tmp_path / "shot_v004.hip").exists()
    scene.send("save a new version")
    scene.send("yes")
    assert scene.saves == [(tmp_path / "shot_v004.hip").as_posix()]


def test_an_untitled_scene_asks_for_the_name_then_shows_the_path(scene, tmp_path):
    scene.hou.hipFile.new, scene.hou.hipFile.at = True, (tmp_path / "untitled.hip").as_posix()
    scene.send("save the scene")
    assert "What should the file be called?" in scene.said[-1]
    scene.send("rainy street 2")
    assert (tmp_path / "rainy street 2.hip").as_posix() in scene.said[-1] and not scene.saves
    scene.send("yes")
    assert scene.saves == [(tmp_path / "rainy street 2.hip").as_posix()]


def test_another_name_can_be_given_at_the_question(scene, tmp_path):
    scene.send("save the scene as a_01")
    scene.send("call it b_02")
    assert "b_02.hip" in scene.said[-1] and not scene.saves
    scene.send("yes")
    assert scene.saves == [(tmp_path / "b_02.hip").as_posix()]


def test_an_existing_file_waits_for_its_own_yes(scene, tmp_path):
    (tmp_path / "other.hip").write_text("somebody's")
    scene.send("save the scene as other")
    assert "is there already" in scene.said[-1] and (tmp_path / "other.hip").read_text() == "somebody's"
    scene.send("make the lamp red")
    assert not scene.saves and (tmp_path / "other.hip").read_text() == "somebody's"


def test_an_order_is_no_file_name(scene, tmp_path):
    scene.hou.hipFile.new, scene.hou.hipFile.at = True, (tmp_path / "untitled.hip").as_posix()
    scene.send("save the scene")
    scene.send("why is my chair so dark?")
    scene.send("yes")
    assert not scene.saves and NO_MODEL in scene.said


def test_save_it_belongs_to_a_question_of_the_models(scene):
    scene.panel._messages[:] = [{"role": "assistant", "content": "Should I keep this look?"}]
    scene.send("save it")
    assert not scene.saves and scene.said == [NO_MODEL]
