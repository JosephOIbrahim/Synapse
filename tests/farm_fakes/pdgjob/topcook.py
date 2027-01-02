"""Cooks one fake frame. A cook stays open a moment after its last item, as Houdini's does."""
import json
from pathlib import Path
import time
from types import SimpleNamespace

import hou


class Context:
    until = 0

    @property
    def cooking(self):
        return time.monotonic() < Context.until

    def waitAllEvents(self):
        pass


def cookTopNode(path, verbosity=0, print_logs=False):
    asked, node = hou.control(), hou.node(path)
    frame, target = int(node.values["rangex"]), Path(node.values["outputpath"])
    with (hou.HOME / "cooks.log").open("a") as log:
        log.write(json.dumps({"frame": frame, "overlap": Context().cooking, "existed": target.exists()}) + "\n")
    target.parent.mkdir(exist_ok=True)
    slow = asked.get("slow", {}).get(str(frame), asked.get("seconds", 0))
    if slow:
        target.write_text("half a picture")
        time.sleep(slow)
    failed = frame in asked.get("fail", [])
    if not failed:
        size = [8, 8] if frame in asked.get("wrong_size", []) else [node.values["resolutionspecificx"], node.values["resolutionspecificy"]]
        target.write_text(json.dumps({"size": size, "frame": frame, "at": time.time()}))
    node.item.state = "workItemState.CookedFail" if failed else "workItemState.CookedSuccess"
    Context.until = time.monotonic() + 0.1
    return failed, SimpleNamespace(getPDGGraphContext=Context)
