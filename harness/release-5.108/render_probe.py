"""Does the Karma setup render a correct frame? No window. Uses the graphics card for "xpu" only:

    hython harness/release-5.108/render_probe.py render.json cpu
    hython harness/release-5.108/render_probe.py render.json xpu

A crate on a ground, with a camera, a light rig and the Karma settings, each typed as an artist
would. One 320 by 180 frame. It passes when the picture has that size, shows the crate and is
neither black nor blown out.
"""
import os
import sys
import time

import probe
from probe import SCRATCH, ask, finish, hou

sys.path.insert(0, os.path.join(probe.ROOT, "harness", "probes"))
import prompt_build_probe as typed  # noqa: E402


def frame(engine):
    def run():
        typed.scene()
        for line in ("add a 35mm camera on the crate", "give me a light rig for the crate",
                     "set up karma at 320x180 on the %s" % engine):
            row, stage = typed.typed(line)
            if stage is None or row.get("outcome") != "built":
                return {"pass": False, "stopped_at": row}
        settings = [str(p.GetPath()) for p in stage.Traverse() if p.GetTypeName() == "RenderSettings"]
        last = hou.node("/stage").displayNode()
        rop = hou.node("/stage").createNode("usdrender_rop", "frame")
        rop.setInput(0, last)
        choice = [t for t in rop.parm("renderer").menuItems() if "karma" in t.lower() and ("xpu" in t.lower()) == (engine == "xpu")]
        if choice:
            rop.parm("renderer").set(choice[0])      # else the delegate the settings ask for
        rop.parm("rendersettings").set(settings[0])
        picture = "%s/frame_%s.png" % (SCRATCH, engine)
        rop.parm("outputimage").set(picture)
        rop.parm("soho_foreground").set(1)
        began = time.time()
        rop.parm("execute").pressButton()
        out = {"renderer": rop.evalParm("renderer"), "renderers": list(rop.parm("renderer").menuItems()), "settings": settings, "picture": picture, "render_seconds": round(time.time() - began, 1),
               "errors": [e[:300] for e in rop.errors()], "written": os.path.isfile(picture)}
        if not out["written"]:
            return dict(out, **{"pass": False})
        from PySide6 import QtGui
        image = QtGui.QImage(picture)
        wide, high = image.width(), image.height()
        light = [QtGui.qGray(image.pixel(x, y)) for y in range(0, high, 3) for x in range(0, wide, 3)]
        middle = [QtGui.qGray(image.pixel(x, y)) for y in range(high // 3, 2 * high // 3, 3) for x in range(wide // 3, 2 * wide // 3, 3)]
        out.update(size=[wide, high], darkest=min(light), brightest=max(light), mean=round(sum(light) / len(light), 1),
                   blown_out=round(sum(v >= 254 for v in light) / len(light), 3), spread_in_the_middle=max(middle) - min(middle))
        out["pass"] = ([wide, high] == [320, 180] and not out["errors"] and 5 < out["mean"] < 245
                       and out["blown_out"] < 0.25 and out["spread_in_the_middle"] > 15)
        return out
    return run


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[2] not in ("cpu", "xpu"):
        raise SystemExit("usage: hython render_probe.py result.json cpu|xpu")
    ask("one Karma frame on the %s" % sys.argv[2], frame(sys.argv[2]))
    print("Look at the picture too: %s" % SCRATCH)
    sys.exit(finish(sys.argv[1]))
