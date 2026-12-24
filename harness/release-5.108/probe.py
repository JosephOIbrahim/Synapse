"""Shared by the 5.108 probes. Import it first: it sets the scratch folder before SYNAPSE loads.

Each probe works in its own process on a scene it builds itself. It never opens or
saves a scene, and nothing reaches a Houdini that is already open on the machine.
"""
import json
import os
import sys
import tempfile
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "python"))
SCRATCH = tempfile.mkdtemp(prefix="synapse_5108_").replace("\\", "/")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["SYNAPSE_USAGE_LEDGER"] = SCRATCH + "/usage.jsonl"
if not os.environ.get("HOUDINI_TEMP_DIR"):
    raise SystemExit("Set HOUDINI_TEMP_DIR to a new empty folder first: an unsaved scene's memory is kept there.")

import hou  # noqa: E402

from synapse.core.protocol import SynapseCommand  # noqa: E402
from synapse.server.handlers import SynapseHandler  # noqa: E402

HANDLER = SynapseHandler()
RESULTS = []


def call(kind, **payload):
    """One command, the way a tool call reaches Houdini. ``(data, error)``."""
    done = HANDLER.handle(SynapseCommand(type=kind, id="probe", payload=payload))
    return (done.data or {}, None) if done.success else (done.data or {}, str(done.error))


def did(kind, **payload):
    data, error = call(kind, **payload)
    if error:
        raise RuntimeError("%s: %s" % (kind, error))
    return data


def clear():
    for net in ("/stage", "/obj"):
        for child in hou.node(net).children():
            child.destroy()


def ask(name, fn):
    """Run one question on an empty scene and keep what Houdini answered."""
    began = time.time()
    try:
        clear()
        answer = fn()
    except Exception as exc:  # noqa: BLE001 -- the answer is that it raised
        answer = {"pass": False, "raised": "%s: %s" % (type(exc).__name__, exc), "trace": traceback.format_exc()}
    answer["question"], answer["seconds"] = name, round(time.time() - began, 3)
    RESULTS.append(answer)
    print(json.dumps(answer, default=str)[:900], flush=True)


def finish(out):
    with open(out, "w", encoding="utf-8") as handle:
        json.dump({"build": hou.applicationVersionString(), "results": RESULTS}, handle, indent=1, default=str)
    failed = [r["question"] for r in RESULTS if not r.get("pass")]
    print("FAILED %d of %d: %s" % (len(failed), len(RESULTS), failed) if failed else "ALL %d PASSED" % len(RESULTS))
    return 1 if failed else 0


def out_path():
    if len(sys.argv) != 2:
        raise SystemExit("usage: hython %s result.json" % os.path.basename(sys.argv[0]))
    return sys.argv[1]
