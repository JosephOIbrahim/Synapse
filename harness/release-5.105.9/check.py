"""The checks behind the PC jobs in graph.json. Exit 0 only when the job is done.

    python check.py captured FOLDER 22.0.508  the capture finished; steps needing a look were reviewed
    python check.py data 22.0.508             shipped data exists and is stamped with that build
    python check.py support 22.0.508 22.0.429 Setup names exactly these builds, in this order,
                                              and farm and lookdev are qualified on one of them
    python check.py live HYTHON BUILD OUT.xml [BASE.xml]   Houdini-only tests, in that build
    python check.py suite BASE.xml NOW.xml    no test fails that did not fail before; the name of
                                              NOW.xml holds the first 12 characters of the commit
    python check.py files FOLDER NAME...      every named file is there and not empty
"""
from __future__ import annotations

import ast
import json
import os
import re
import site
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "python/synapse/cognitive/tools/data"


def _git(*args):
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True)


def _stamps(text):
    return set(re.findall(r'"(?:houdini_version|houdini_build|build|version)"\s*:\s*"h?(2\d\.\d+\.\d+)"', text))


def captured(folder, build):
    """A capture with open steps passes only once review.md beside it says why that is fine."""
    folder = Path(folder)
    if not (folder / "receipt.json").is_file():
        return ["no receipt: run scripts/capture_houdini_build.py first"]
    receipt = json.loads((folder / "receipt.json").read_text(encoding="utf-8"))
    if receipt.get("houdini") != build:
        return ["the receipt is for " + str(receipt.get("houdini"))]
    if receipt["status"] == "complete":
        return []
    if receipt["status"] == "needs_review" and not files(folder, "review.md"):
        return []
    return ["capture status: " + receipt["status"]] + [
        "%s: %s" % (s["name"], s.get("skipped") or "; ".join(s.get("problems", [])))
        for s in receipt["steps"] if s.get("ok") is False]


def data(build):
    faults = []
    for stem in ("symbol_table", "connectivity", "lop_solaris_knowledge"):
        name = "h%s_%s.json" % (build, stem) if stem == "symbol_table" else "%s_%s.json" % (stem, build)
        path = DATA / name
        if not path.is_file():
            faults.append(name + " is missing")
        elif _stamps(path.read_text(encoding="utf-8")) != {build}:
            faults.append(name + " is not stamped only " + build)
    manifest = REPO / "rag/catalog" / ("h" + build) / "_manifest.json"
    if not manifest.is_file():
        faults.append("rag/catalog/h%s has no manifest" % build)
    elif _stamps(manifest.read_text(encoding="utf-8")) != {build}:
        faults.append("the node catalogue is not stamped only " + build)
    if not faults and _git("status", "--porcelain", "--", str(DATA), "rag/catalog").stdout.strip():
        faults.append("the data is not committed")
    return faults


def _constant(path, name):
    for node in ast.parse((REPO / path).read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == name:
            return ast.literal_eval(node.value)


def support(*builds):
    named = _constant("installer/synapse_setup/discovery.py", "TESTED_BUILDS")
    faults = [] if named == builds else ["Setup names %s" % (named,)]
    for path in ("python/synapse/farm/package.py", "python/synapse/server/solaris_lookdev.py"):
        build = _constant(path, "QUALIFIED_BUILD")
        if build not in builds:
            faults.append("%s works only on %s" % (path, build))
    return faults


def outcomes(path):
    """{test: passed | failed | skipped} from a junit file; an error counts as failed."""
    out = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        kinds = {child.tag for child in case}
        name = "%s::%s" % (case.get("classname"), case.get("name"))
        now = "failed" if kinds & {"failure", "error"} else "skipped" if "skipped" in kinds else "passed"
        out[name] = "failed" if "failed" in (now, out.get(name)) else now
    return out


def suite(base, now):
    head = _git("rev-parse", "HEAD").stdout.strip()[:12]
    if not head or head not in Path(now).name:
        return ["%s is not named after this commit (%s)" % (now, head)]
    return compare(base, now)


def compare(base, now):
    """New failures, plus tests that passed before and are now skipped or gone."""
    before, after = outcomes(base), outcomes(now)
    if "passed" not in after.values():
        return ["nothing passed in " + str(now)]
    faults = ["new failure: " + t for t, s in sorted(after.items())
              if s == "failed" and before.get(t) != "failed"]
    faults += ["passed before, now %s: %s" % (after.get(t, "gone"), t)
               for t, s in sorted(before.items())
               if s == "passed" and after.get(t) not in ("passed", "failed")]
    return faults


def live(hython, build, report, base=None):
    """Run the Houdini-only tests with every profile folder pointed at an empty one."""
    with tempfile.TemporaryDirectory() as home:
        env = dict(os.environ, HOME=home, USERPROFILE=home, APPDATA=home,
                   LOCALAPPDATA=home, HOUDINI_USER_PREF_DIR=str(Path(home) / "houdini22.0"))
        env["PYTHONPATH"] = os.pathsep.join(
            p for p in (site.getusersitepackages(), env.get("PYTHONPATH")) if p)
        asked = subprocess.run([hython, "-c", "import hou; print('BUILD', hou.applicationVersionString())"],
                               env=env, capture_output=True, text=True, timeout=600)
        if "BUILD " + build not in asked.stdout.splitlines():
            return ["that hython is not " + build]
        Path(report).unlink(missing_ok=True)
        # Straight to that hython: .synapse/hytest.py would fall back to another build.
        done = subprocess.run([hython, "-m", "pytest", "tests", "-q", "-m", "needs_houdini",
                               "-p", "no:cacheprovider", "--junitxml", str(report)], cwd=REPO, env=env)
    if not Path(report).is_file():
        return ["the test run wrote no report (exit %d)" % done.returncode]
    if base:
        return compare(base, report)
    states = outcomes(report)
    faults = ["failed: " + t for t, s in sorted(states.items()) if s == "failed"]
    return faults if "passed" in states.values() else faults + ["nothing passed"]


def files(folder, *names):
    return ["missing or empty: " + n for n in names
            if not (Path(folder) / n).is_file() or not (Path(folder) / n).stat().st_size]


def main(argv):
    checks = {f.__name__: f for f in (captured, data, support, live, suite, files)}
    if len(argv) < 2 or argv[0] not in checks:
        print(__doc__)
        return 2
    faults = checks[argv[0]](*argv[1:])
    for fault in faults:
        print(fault)
    return 1 if faults else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
