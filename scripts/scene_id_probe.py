"""What only real Houdini can answer about the scene id on /obj. Run: hython scripts/scene_id_probe.py

Saves only into a new temp folder, which it removes. Prints one JSON line per check;
ok is true where Houdini does what memory_lifecycle.py relies on."""
import json
import os
import shutil
import sys
import tempfile

import hou

KEY = "synapse_scene_id"
ID = "0123456789abcdef0123456789abcdef"
OTHER = "f" * 32


def obj():
    return hou.node("/obj")


def read():
    return obj().userData(KEY)


def new():
    hou.hipFile.clear(suppress_save_prompt=True)


def save(path):
    hou.hipFile.save(file_name=path.replace("\\", "/"))


def load(path):
    hou.hipFile.load(path.replace("\\", "/"), suppress_save_prompt=True, ignore_load_warnings=True)


def check(name, expected, measure):
    try:
        measured = measure()
        row = {"check": name, "ok": measured == expected, "measured": measured}
    except Exception as exc:  # noqa: BLE001 -- the other checks still run
        row = {"check": name, "ok": False, "measured": "%s: %s" % (type(exc).__name__, exc)}
    print(json.dumps(row, sort_keys=True), flush=True)


def main():
    if hou.isUIAvailable():
        sys.exit("Run this with hython: it clears the open scene.")
    folder = tempfile.mkdtemp(prefix="synapse_scene_id_")
    first, second, plain = (os.path.join(folder, n + ".hip") for n in ("first", "second", "plain"))

    def survives_save_and_load():
        new()
        obj().setUserData(KEY, ID)
        save(first)
        new()
        load(first)
        return read()

    def survives_save_as():
        load(first)
        save(second)
        here = read()
        new()
        load(second)
        return [here, read()]

    def marks_unsaved():
        new()
        save(plain)
        before = hou.hipFile.hasUnsavedChanges()
        obj().setUserData(KEY, ID)
        return [before, hou.hipFile.hasUnsavedChanges()]

    def cleared_by_file_new():
        new()
        obj().setUserData(KEY, ID)
        new()
        return read()

    def merged_into_a_scene_without_one():
        new()
        hou.hipFile.merge(first.replace("\\", "/"), ignore_load_warnings=True)
        return read()

    def merged_into_a_scene_with_its_own():
        new()
        obj().setUserData(KEY, OTHER)
        hou.hipFile.merge(first.replace("\\", "/"), ignore_load_warnings=True)
        return read()

    def heard(call):
        events = []
        note = lambda event: events.append(str(event).rsplit(".", 1)[-1])  # noqa: E731
        hou.hipFile.addEventCallback(note)
        try:
            call()
        finally:
            hou.hipFile.removeEventCallback(note)
        return [e for e in events if e in ("BeforeMerge", "AfterMerge", "BeforeSave", "AfterSave")]

    def merge_tells_before_and_after():
        new()
        return heard(lambda: hou.hipFile.merge(first.replace("\\", "/"), ignore_load_warnings=True))

    def id_given_before_save_is_in_the_file():
        load(first)

        def give(event):
            if event == hou.hipFileEventType.BeforeSave:
                obj().setUserData(KEY, OTHER)
        hou.hipFile.addEventCallback(give)
        try:
            save(second)
        finally:
            hou.hipFile.removeEventCallback(give)
        changed = hou.hipFile.hasUnsavedChanges()
        new()
        load(second)
        return [read(), changed]

    try:
        check("survives_save_and_load", ID, survives_save_and_load)
        check("survives_save_as", [ID, ID], survives_save_as)
        check("set_marks_scene_unsaved", [False, True], marks_unsaved)
        check("file_new_clears_it", None, cleared_by_file_new)
        check("merge_brings_none_in", None, merged_into_a_scene_without_one)
        check("merge_keeps_own", OTHER, merged_into_a_scene_with_its_own)
        check("merge_tells_before_and_after", ["BeforeMerge", "AfterMerge"], merge_tells_before_and_after)
        check("id_given_before_save_is_in_the_file", [OTHER, False], id_given_before_save_is_in_the_file)
    finally:
        new()
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    main()
