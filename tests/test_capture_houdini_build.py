"""scripts/capture_houdini_build.py end to end, with a stand-in for hython.

The stand-in answers for an invented build (22.0.999) by restamping the measured
22.0.400 files inside the test's temporary folder and planting known changes.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "capture_houdini_build.py"
BUILD = "22.0.999"

FAKE = r'''
import json, os, sys, time
from pathlib import Path
REPO, CFG = Path(@REPO@), json.loads(Path(@CFG@).read_text())
script, args = Path(sys.argv[1]).name, sys.argv[2:]
DATA = REPO / "python/synapse/cognitive/tools/data"
NOTES = REPO / "harness/notes"
B = CFG["build"]

def seen():
    with open(CFG["seen"], "a") as f:
        f.write(json.dumps({"script": script, "env": dict(os.environ), "cwd": os.getcwd()}) + "\n")
seen()
def opt(name):
    return Path(args[args.index(name) + 1])
def dump(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
def restamp(source, target, key):
    data = json.loads(source.read_text(encoding="utf-8")); data[key] = B; dump(target, data)

if script == "identity.py":
    print("a banner line")
    prefs = os.environ["HOUDINI_USER_PREF_DIR"].replace("__HVER__", "22.0")
    print("SYNAPSE_CAPTURE " + json.dumps({"houdini": CFG["houdini"], "python": CFG["python"], "preferences": prefs,
                                         "apex_sops": CFG["apex_sops"]}))
elif script == "introspect_runtime.py":
    restamp(DATA / "h22_symbol_table.json", opt("--out"), "houdini_version")
elif script == "build_node_catalog.py":
    out = opt("--out")
    for f in (REPO / "rag/catalog/h22.0.400").glob("*.json"):
        if f.name in ("_audit.json", "_docs_report.json"):
            continue
        data = json.loads(f.read_text(encoding="utf-8")); data["build"] = B
        if f.name == "Sop.json":
            del data["types"]["scatter::2.0"]
            node = data["types"]["polyreduce::2.0"]
            node["parms"] = [p for p in node["parms"] if p["name"] != "percentage"]
            node["max_inputs"] = 7
            data["types"]["brandnewpython"] = {"parms": [
                {"name": "zzcode", "label": "Python Code", "data_type": "String", "default": [""]},
                {"name": "zztagged", "label": "Rule", "data_type": "String", "default": [""]}]}
            data["types"]["brandnewshell"] = {"parms": [
                {"name": "zzrun", "label": "Shell Command", "data_type": "String", "default": [""]}]}
        if f.name == "_manifest.json":
            data["total_probe_errors"] = CFG.get("probe_errors", 0)
        dump(out / f.name, data)
elif script == "audit_node_catalog.py":
    assert args[0] == "--dir"
    dump(Path(args[1]) / "_audit.json", {"build": B, "total_mismatches": 0})
elif script == "introspect_connectivity.py":
    if CFG.get("hang"):
        time.sleep(120)
    assert opt("--emitted").exists()
    data = json.loads((NOTES / "verified_connectivity_22.0.400.json").read_text(encoding="utf-8"))
    data["houdini_version"] = B
    key = CFG["swap"]
    data["entries"][key]["input_labels"] = data["entries"][key]["input_labels"][::-1]
    dump(opt("--out"), data)
elif script == "introspect_nodetypes.py":
    dump(opt("--out"), {"houdini_version": B, "probe_errors": []})
elif script == "h22_api_delta.py":
    assert "22.0.400" in str(opt("--baseline-encodings"))
    dump(opt("--out"), {}); opt("--out").with_suffix(".md").write_text("x"); dump(opt("--encodings-out"), {})
elif script == "introspect_code_parms.py":
    dump(opt("--out"), {"build": B, "probe_errors": [], "parms": [
        {"category": "Sop", "type": "brandnewpython", "parm": "zztagged", "language": "python"}]})
else:
    sys.exit("unexpected " + script)
'''


@pytest.fixture
def hython(tmp_path):
    entries = json.loads((REPO / "harness/notes/verified_connectivity_22.0.400.json").read_text(encoding="utf-8"))["entries"]
    swap = next(k for k, v in sorted(entries.items())
                if len(set(v.get("input_labels") or [])) > 1 and v["input_labels"] != v["input_labels"][::-1])

    def make(**config):
        folder = tmp_path / "fake install" / "bin"
        folder.mkdir(parents=True)
        packages = folder.parent / "packages"
        for name in ("apex", "kinefx", "demo_without_json"):
            (packages / name).mkdir(parents=True)
        for name in ("apex", "kinefx", "package_dirs"):         # the last names add-on folders, such as Labs
            (packages / (name + ".json")).write_text("{}", encoding="utf-8")
        cfg = {"build": BUILD, "houdini": BUILD, "python": "3.13.10", "apex_sops": 19, "seen": str(tmp_path / "seen.jsonl"),
               "swap": swap, **config}
        (folder / "cfg.json").write_text(json.dumps(cfg), encoding="utf-8")
        body = FAKE.replace("@REPO@", repr(str(REPO))).replace("@CFG@", repr(str(folder / "cfg.json")))
        (folder / "fake.py").write_text(body, encoding="utf-8")
        if os.name == "nt":
            shim = folder / "hython.bat"
            shim.write_text(f'@"{sys.executable}" -B "{folder / "fake.py"}" %*\r\n', encoding="utf-8")
        else:
            shim = folder / "hython"
            shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{folder / "fake.py"}" "$@"\n', encoding="utf-8")
            shim.chmod(0o755)
        make.swap = swap
        return shim
    return make


def _run(tmp_path, shim, *extra, out=None):
    home = tmp_path / "real_home"
    (home / "houdini22.0").mkdir(parents=True)
    (home / ".synapse").mkdir()
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "HOUDINI_USER_PREF_DIR": str(home / "houdini22.0"),
           "SECRET_API_KEY": "do-not-pass-on", "SYNAPSE_DATA_DIR": str(home / ".synapse"),
           "PYTHONDONTWRITEBYTECODE": "1"}
    out = out or tmp_path / "capture"
    done = subprocess.run([sys.executable, str(SCRIPT), "--hython", str(shim), "--expect", BUILD, "--out", str(out), *extra],
                          capture_output=True, text=True, env=env, cwd=tmp_path, timeout=300)
    assert [p for p in home.rglob("*") if p.is_file()] == [], "the real home was written to"
    receipt = out / "receipt.json"
    return done, out, json.loads(receipt.read_text(encoding="utf-8")) if receipt.exists() else None


def _seen(tmp_path):
    return [json.loads(x) for x in (tmp_path / "seen.jsonl").read_text(encoding="utf-8").splitlines()]


def test_one_command_captures_the_build(tmp_path, hython):
    done, out, receipt = _run(tmp_path, hython())
    steps = {s["name"]: s for s in receipt["steps"]}
    assert list(steps) == ["identity", "symbol_table", "node_catalog", "catalog_audit", "emitted_types", "connectivity",
                           "lop_knowledge", "lop_knowledge_check", "node_types", "api_delta", "code_parms", "compare"]
    assert receipt["houdini"] == BUILD and receipt["python"] == "3.13.10"
    assert receipt["repository_files_changed"] == [] and receipt["temporary_folder_removed"]
    assert receipt["packages"] == ["kinefx", "apex"]
    # The planted loss of scatter::2.0 makes the emitted-type audit fail; the run still finishes and says so.
    bad = {n: s["problems"] for n, s in steps.items() if s.get("ok") is False}
    assert set(bad) <= {"emitted_types"}, (bad, {n: steps[n]["tail"] for n in bad})
    assert receipt["status"] == ("needs_review" if bad else "complete")
    assert done.returncode == (1 if bad else 0), done.stdout + done.stderr

    data = out / "drop_in/python/synapse/cognitive/tools/data"
    assert sorted(p.name for p in data.iterdir()) == [
        f"connectivity_{BUILD}.json", f"h{BUILD}_symbol_table.json", f"lop_solaris_knowledge_{BUILD}.json"]
    for path in data.iterdir():
        assert json.loads(path.read_text(encoding="utf-8"))["houdini_version"] == BUILD
    assert "drop_in/python/synapse/cognitive/tools/data/connectivity_22.0.999.json" in steps["connectivity"]["outputs"]
    assert all(len(h) == 64 for s in steps.values() for h in s.get("outputs", {}).values())

    for call in _seen(tmp_path):
        env = call["env"]
        assert "SECRET_API_KEY" not in env and "SYNAPSE_DATA_DIR" not in env
        assert env["HOUDINI_PACKAGE_SKIP"] == "1" and env["HOUDINI_NO_ENV_FILE"] == "1"
        *shipped, rest = env["HOUDINI_PATH"].split(os.pathsep)
        assert [Path(p).name for p in shipped] == receipt["packages"] and rest == "&"
        assert all(Path(p).is_dir() for p in shipped)
        assert "real_home" not in json.dumps({k: v for k, v in env.items() if k != "PATH"})
        assert not Path(env["HOME"]).exists(), "the temporary folder was left behind"


def test_delta_names_what_synapse_relies_on(tmp_path, hython):
    _, out, _ = _run(tmp_path, hython())
    delta = json.loads((out / "delta.json").read_text(encoding="utf-8"))
    emitted = {r["type"]: r for r in delta["node_types"]}
    changes = [c for c in emitted["polyreduce"]["changes"] if c["where"] == "Sop/polyreduce::2.0"]
    assert [c["removed"] for c in changes if c["field"] == "parms"] == [["percentage"]]
    assert any(c["field"] == "max_inputs" and c["new"] == 7 for c in changes)
    assert "Sop/scatter::2.0" in emitted["scatter"]["removed_versions"]
    assert [r["type"] for r in delta["inputs"]] == [hython.swap]
    types = {r["type"]: r for r in delta["code"]["types_not_blocked"] if r["new_in_this_build"]}
    parms = {r["parm"] for r in delta["code"]["parms_not_blocked"] if r["new_in_this_build"]}
    from synapse.panel import worker_policy as policy
    assert not policy.is_python_node_type("brandnewpython") and "Sop/brandnewpython" in types
    assert "Sop/brandnewshell" in types
    assert not any(policy.is_code_parm_name(r["parm"]) for r in delta["code"]["parms_not_blocked"])
    assert {"zzcode", "zztagged", "zzrun"} <= parms
    text = (out / "delta.md").read_text(encoding="utf-8")
    assert "`zztagged`" in text and "percentage" in text and len(text) < 40_000


@pytest.mark.parametrize("config, words", [
    ({"houdini": "22.0.400"}, "22.0.400, not 22.0.999"), ({"python": "3.11.7"}, "3.11.7"),
    ({"apex_sops": 0}, "no apex:: SOP types")])
def test_stops_before_any_step_on_the_wrong_version(tmp_path, hython, config, words):
    done, out, receipt = _run(tmp_path, hython(**config))
    assert done.returncode == 2 and receipt["status"] == "stopped" and words in receipt["reason"]
    assert [c["script"] for c in _seen(tmp_path)] == ["identity.py"]
    assert not (out / "drop_in").exists()


def test_a_hung_step_is_ended_and_later_steps_still_run(tmp_path, hython):
    # Only the hung step gets a short limit, so a busy machine cannot time out the others.
    done, _, receipt = _run(tmp_path, hython(hang=True, probe_errors=3), "--limit", "connectivity=0.1")
    steps = {s["name"]: s for s in receipt["steps"]}
    assert done.returncode == 1 and receipt["status"] == "needs_review"
    assert steps["connectivity"]["timed_out"] and steps["connectivity"]["seconds"] < 60
    assert steps["lop_knowledge"]["skipped"].startswith("needs verified_connectivity")
    assert steps["code_parms"]["ok"]
    assert steps["node_catalog"]["probe_errors"] == 3 and not steps["node_catalog"]["ok"]
    assert receipt["total_probe_errors"] == 3


@pytest.mark.parametrize("limit", ["conectivity=5", "connectivity", "connectivity=0", "connectivity=nan"])
def test_a_limit_that_names_no_step_or_no_time_is_refused(tmp_path, limit):
    done = subprocess.run([sys.executable, str(SCRIPT), "--hython", "unused", "--out", str(tmp_path / "out"),
                           "--limit", limit], capture_output=True, text=True, timeout=60)
    assert done.returncode == 2 and "use STEP=MINUTES" in done.stderr and not (tmp_path / "out").exists()


def test_refuses_a_folder_in_the_repository_or_one_in_use(tmp_path, hython):
    shim = hython()
    inside = REPO / "capture_should_not_exist"
    done, _, _ = _run(tmp_path, shim, out=inside)
    assert done.returncode == 2 and "outside this repository" in done.stdout and not inside.exists()
    used = tmp_path / "used"
    used.mkdir()
    (used / "keep.txt").write_text("mine", encoding="utf-8")
    done = subprocess.run([sys.executable, str(SCRIPT), "--hython", str(shim), "--out", str(used)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 2 and sorted(p.name for p in used.iterdir()) == ["keep.txt"]


def test_code_parm_sweep_reads_the_editor_tag_inside_folders(tmp_path, monkeypatch):
    import importlib.util
    from types import SimpleNamespace as NS

    def parm(name, language=None):
        return NS(name=lambda: name, tags=lambda: {"editorlang": language} if language else {})

    folder = NS(name=lambda: "f", tags=dict, parmTemplates=lambda: [parm("inner", "Python")])
    good = NS(parmTemplateGroup=lambda: NS(entries=lambda: [parm("plain"), folder, parm("snippet", "vex")]))
    broken = NS()
    hou = NS(applicationVersionString=lambda: BUILD,
             nodeTypeCategories=lambda: {"Sop": NS(nodeTypes=lambda: {"good": good, "broken": broken})})
    monkeypatch.setitem(sys.modules, "hou", hou)
    spec = importlib.util.spec_from_file_location("introspect_code_parms", REPO / "host" / "introspect_code_parms.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    result = module.build()
    assert [(r["parm"], r["language"]) for r in result["parms"]] == [("inner", "python"), ("snippet", "vex")]
    assert len(result["probe_errors"]) == 1 and result["probe_errors"][0].startswith("Sop/broken")
