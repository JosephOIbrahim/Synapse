"""Does SYNAPSE's save do in Houdini what its tests say? Windowless, in a new folder of its own:

    hython scene_save_probe.py --repo <clone> --out scene_save.json

Opens and saves only scenes that it makes itself. No model, no graphics card.
"""
import argparse
import json
import os
import shutil
import stat
import sys
import tempfile
import time
import traceback


def main():
    ask = argparse.ArgumentParser()
    ask.add_argument("--repo", required=True)
    ask.add_argument("--out", required=True)
    args = ask.parse_args()
    sys.path.insert(0, os.path.join(args.repo, "python"))
    import hou
    from synapse.panel import scene_save
    from synapse.prompts import reader
    from synapse.prompts.world import World
    folder, marks = tempfile.mkdtemp(prefix="synapse_save_").replace("\\", "/"), []

    def mark(name, passed, seen=None):
        marks.append({"mark": name, "passed": bool(passed), "seen": seen})
        print("%s  %s" % ("met   " if passed else "MISSED", name))

    def step(name, run):
        try:
            mark(name, *run())
        except Exception:  # noqa: BLE001 -- the next steps still tell something
            mark(name, False, traceback.format_exc()[-900:])

    def plan(line):
        return scene_save.plan(dict(reader.read(line, World()).values), hou)

    def files():
        return {n: os.stat("%s/%s" % (folder, n)).st_mtime_ns for n in sorted(os.listdir(folder)) if n != "backup"}

    def holds(path, node):
        """What the file on disk holds, without leaving the open scene: Houdini writes node names as plain text."""
        with open(path, "rb") as f:
            return node.encode() in f.read()

    def untitled():
        hou.hipFile.clear(suppress_save_prompt=True)
        hou.node("/obj").createNode("geo", "first_thing")
        before = files()
        return plan("save the scene")[2] == scene_save.NEEDS_NAME and plan("save a new version")[2] == scene_save.NEEDS_NAME and files() == before, hou.hipFile.path()

    def named():
        says, kept, nothing = plan('save the scene as "%s/rain_v001"' % folder)
        waited = not files()
        said = scene_save.do(kept, hou)
        path = hou.hipFile.path()
        return waited and not nothing and not kept["itself"] and path == kept["target"] and said == "Saved %s." % path and holds(path, "first_thing"), [
            says, said, str(hou.licenseCategory())]

    def again():
        hou.node("/obj").createNode("geo", "second_thing")
        time.sleep(0.05)
        says, kept, _ = plan("save the scene")
        said = scene_save.do(kept, hou)
        return kept["itself"] and len(files()) == 1 and holds(kept["target"], "second_thing"), [said, bool(hou.hipFile.hasUnsavedChanges())]

    def version():
        old, stamp = hou.hipFile.path(), files()
        hou.node("/obj").createNode("geo", "third_thing")
        says, kept, _ = plan("save a new version")
        waited = files() == stamp
        said = scene_save.do(kept, hou)
        now = files()
        return waited and "rain_v002" in hou.hipFile.path() and all(now[n] == stamp[n] for n in stamp) and not holds(old, "third_thing"), [says, said]

    def taken():
        stamp = files()
        says, kept, _ = plan('save the scene as "%s/rain_v001"' % folder)
        return "is there already" in says and not kept["itself"] and files() == stamp, says

    def changed():
        _says, kept, _ = plan("save the scene")
        os.utime(kept["target"], ns=(1, 1))
        stamp = files()
        said = scene_save.do(kept, hou)
        return "nothing was saved" in said and files() == stamp, said

    def locked():
        _says, kept, _ = plan("save the scene")
        os.chmod(kept["target"], stat.S_IREAD)
        stamp = files()
        try:
            said = scene_save.do(kept, hou)
        finally:
            os.chmod(kept["target"], stat.S_IREAD | stat.S_IWRITE)
        told = said.startswith("The scene was not saved") or "Check it" in said
        return told if files() == stamp else said.startswith("Saved"), said          # some systems replace a locked file

    for name, run in (("an untitled scene is not saved without a name", untitled), ("a named save waits, then writes that file", named),
                      ("save the scene writes the open file again", again), ("a new version goes to a new file, the old one stays", version),
                      ("a file that is there is asked about", taken), ("a file that changed since the question is left alone", changed),
                      ("the reply is true for a file that can't be written", locked)):
        step(name, run)
    hou.hipFile.clear(suppress_save_prompt=True)
    shutil.rmtree(folder, ignore_errors=True)               # made above, by this run
    met = sum(m["passed"] for m in marks)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"houdini": hou.applicationVersionString(), "met": met, "of": len(marks), "marks": marks}, f, indent=1)
    print("%d of %d marks met" % (met, len(marks)))


if __name__ == "__main__":
    main()
