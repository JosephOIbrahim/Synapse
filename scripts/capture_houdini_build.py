"""Capture everything SYNAPSE needs to know about one Houdini build, in one command.

    py scripts\\capture_houdini_build.py ^
        --hython "C:\\Program Files\\Side Effects Software\\Houdini 22.0.508\\bin\\hython.exe" ^
        --expect 22.0.508 --out D:\\captures\\h22.0.508

Runs on stock Python (standard library only). It first asks that Houdini for its
version and Python version and stops if either is not the expected one. Then it
runs the generators in order, each with a time limit, and compares the result
with the 22.0.400 catalogue.

Everything is written under --out, which must be a new or empty folder outside
this repository:

    receipt.json    versions, and per step: exit code, probe errors, file hashes
    delta.md        what changed among the names SYNAPSE uses (delta.json: all of it)
    drop_in/        files laid out as in the repository, ready to review and copy
    work/, logs/    intermediate files and each step's output

Houdini runs with an empty temporary preference folder, only the packages that
ship inside it (APEX, KineFX and so on; no SideFX Labs), and none of this user's environment. The real preference folder
and .synapse are never read or written. Nothing here says a build is supported.

Exit code: 0 every step clean, 1 finished but a step needs a look, 2 stopped.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASELINE_BUILD = "22.0.400"
BASELINE = REPO / "rag" / "catalog" / f"h{BASELINE_BUILD}"
DATA = "python/synapse/cognitive/tools/data"
NOTES = "harness/notes"
REQUIRED_PYTHON = "3.13"
MARK = "SYNAPSE_CAPTURE "
_IDENTITY = (
    "import hou, json, sys\n"
    "home = hou.homeHoudiniDirectory() if hasattr(hou, 'homeHoudiniDirectory') else None\n"
    "print('" + MARK + "' + json.dumps({'houdini': hou.applicationVersionString(),"
    " 'python': '%d.%d.%d' % sys.version_info[:3], 'preferences': home,"
    " 'apex_sops': sum(n.startswith('apex::') for n in hou.nodeTypeCategories()['Sop'].nodeTypes())}))\n")


# ---------------------------------------------------------------------------
# Running a step
# ---------------------------------------------------------------------------

def factory_packages(hython: Path) -> list:
    """The package folders that ship inside this Houdini, in the order it lists them."""
    root = hython.parent.parent / "packages"
    return sorted((p.with_suffix("") for p in root.glob("*.json") if p.with_suffix("").is_dir()), reverse=True)


def isolated_environment(hython: Path, scratch: Path) -> dict:
    """An allowlist, modelled on the farm worker's: no user preferences, add-on packages,
    credentials or SYNAPSE settings reach the child process."""
    for name in ("prefs", "temp", "appdata", "localappdata"):
        (scratch / name).mkdir(parents=True, exist_ok=True)
    keep = ("SystemRoot", "WINDIR", "COMSPEC", "COMPUTERNAME", "USERNAME",
            "ProgramData", "ProgramFiles", "ProgramFiles(x86)")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    path = [str(hython.parent)]
    git = shutil.which("git")
    if git:
        path.append(str(Path(git).parent))
    path.append(str(Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32") if os.name == "nt" else "/usr/bin")
    env.update({
        "PATH": os.pathsep.join(path),
        "HOUDINI_USER_PREF_DIR": str(scratch / "prefs" / "houdini__HVER__"),
        # The skip keeps add-ons out but also drops Houdini's own packages, so those are named here.
        "HOUDINI_PATH": os.pathsep.join([p.as_posix() for p in factory_packages(hython)] + ["&"]),
        "HOUDINI_PACKAGE_SKIP": "1", "HOUDINI_NO_ENV_FILE": "1",
        "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUTF8": "1",
        "TEMP": str(scratch / "temp"), "TMP": str(scratch / "temp"), "TMPDIR": str(scratch / "temp"),
        "HOME": str(scratch), "USERPROFILE": str(scratch),
        "APPDATA": str(scratch / "appdata"), "LOCALAPPDATA": str(scratch / "localappdata"),
    })
    return env


def _kill(process) -> None:
    """End the process and everything it started."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait()


def run_step(command, log: Path, env: dict, cwd: Path, timeout: float) -> dict:
    log.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    timed_out = False
    try:
        with log.open("wb") as stream:
            process = subprocess.Popen(
                [str(x) for x in command], stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT,
                cwd=str(cwd), env=env, start_new_session=os.name != "nt")
            try:
                code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill(process)
                code, timed_out = None, True
            except BaseException:       # Ctrl+C must not leave Houdini running
                _kill(process)
                raise
    except OSError as exc:
        log.write_text(f"could not start: {exc}\n", encoding="utf-8")
        code = None
    tail = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-12:]
    return {"exit_code": code, "timed_out": timed_out, "seconds": round(time.monotonic() - started, 1), "tail": tail}


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _hashes(root: Path, paths) -> dict:
    files = []
    for path in paths:
        files += [p for p in path.rglob("*") if p.is_file()] if path.is_dir() else [path] if path.is_file() else []
    return {p.relative_to(root).as_posix(): _sha256(p) for p in sorted(files)}


def _errors_in(path: Path):
    """Probe errors a generator recorded in its own output, or None."""
    data = _json(path)
    if not isinstance(data, dict):
        return None
    if "total_probe_errors" in data:
        return data["total_probe_errors"]
    if "total_mismatches" in data:
        return data["total_mismatches"]
    return len(data["probe_errors"]) if isinstance(data.get("probe_errors"), list) else 0


def _repo_state() -> dict:
    """Size and time of every file in the folders the generators write by default."""
    state = {}
    for relative in (DATA, NOTES, "rag/catalog", ".claude"):
        for path in (REPO / relative).rglob("*"):
            if path.is_file():
                info = path.stat()
                state[path.relative_to(REPO).as_posix()] = (info.st_size, info.st_mtime_ns)
    return state


# ---------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------

def plan(build: str, out: Path) -> list:
    """The generators in dependency order. ``report`` is the file whose build
    stamp and recorded probe errors decide whether the step is clean."""
    drop, work = out / "drop_in", out / "work"
    data, notes = drop / DATA, drop / NOTES
    catalog = drop / "rag" / "catalog" / f"h{build}"
    emitted = work / "emitted_node_types.json"
    connectivity = notes / f"verified_connectivity_{build}.json"
    lop = notes / f"verified_lop_solaris_knowledge_{build}.json"
    encodings = notes / f"verified_usdlux_encodings_{build}.json"
    author = ["scripts/author_lop_knowledge_22.py", "--build", build, "--catalog", catalog,
              "--connectivity", connectivity, "--out", lop]
    old_encodings = REPO / NOTES / f"verified_usdlux_encodings_{BASELINE_BUILD}.json"
    table = data / f"h{build}_symbol_table.json"
    H, P = "hython", "python"
    return [
        dict(name="symbol_table", by=H, minutes=15, args=["host/introspect_runtime.py", "--out", table],
             makes=[table], report=table),
        dict(name="node_catalog", by=H, minutes=90, args=["scripts/build_node_catalog.py", "--out", catalog],
             makes=[catalog], report=catalog / "_manifest.json"),
        dict(name="catalog_audit", by=H, minutes=30, args=["scripts/audit_node_catalog.py", "--dir", catalog],
             needs=[catalog / "_manifest.json"], makes=[catalog / "_audit.json"], report=catalog / "_audit.json"),
        dict(name="emitted_types", by=P, minutes=20,
             args=["scripts/extract_emitted_node_types.py", "--catalog", catalog, "--out", emitted],
             needs=[catalog / "_manifest.json"], makes=[emitted]),
        dict(name="connectivity", by=H, minutes=60,
             args=["host/introspect_connectivity.py", "--emitted", emitted, "--out", connectivity],
             needs=[emitted], makes=[connectivity], report=connectivity,
             copy=(connectivity, data / f"connectivity_{build}.json")),
        dict(name="lop_knowledge", by=P, minutes=10, args=author, needs=[connectivity, catalog / "Lop.json"],
             makes=[lop], report=lop, copy=(lop, data / f"lop_solaris_knowledge_{build}.json")),
        dict(name="lop_knowledge_check", by=P, minutes=10, args=author + ["--check"], needs=[lop], makes=[]),
        dict(name="node_types", by=H, minutes=30,
             args=["host/introspect_nodetypes.py", "--emitted", emitted, "--out",
                   notes / f"verified_nodetype_catalog_{build}.json"],
             needs=[emitted], makes=[notes / f"verified_nodetype_catalog_{build}.json"],
             report=notes / f"verified_nodetype_catalog_{build}.json"),
        dict(name="api_delta", by=H, minutes=45,
             args=["scripts/h22_api_delta.py", "--baseline-table", REPO / DATA / "h22_symbol_table.json",
                   "--baseline-encodings", old_encodings, "--emitted", emitted,
                   "--encodings-out", encodings, "--out", work / "probe_delta.json"],
             needs=[emitted], makes=[work / "probe_delta.json", work / "probe_delta.md", encodings]),
        dict(name="code_parms", by=H, minutes=30,
             args=["host/introspect_code_parms.py", "--out", work / "code_parms.json"],
             makes=[work / "code_parms.json"], report=work / "code_parms.json"),
        dict(name="compare", by=P, minutes=15,
             args=["scripts/capture_houdini_build.py", "--compare", build, "--out", out],
             needs=[catalog / "_manifest.json", emitted], makes=[out / "delta.json", out / "delta.md"]),
    ]


def capture(args, limits) -> int:
    hython, out = args.hython.expanduser().resolve(), args.out.expanduser().resolve()
    if not hython.is_file():
        return _refuse(f"hython not found: {hython}")
    if not re.fullmatch(r"\d+\.\d+\.\d+", args.expect):
        return _refuse("--expect must look like 22.0.508")
    if out == REPO or REPO in out.parents:
        return _refuse(f"--out must be outside this repository ({REPO})")
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        return _refuse(f"--out must be a new or empty folder: {out}")
    out.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="synapse_capture_")).resolve()
    receipt = {"schema": "houdini_build_capture/v1", "expected": args.expect, "hython": str(hython),
               "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "packages": [p.name for p in factory_packages(hython)],
               "baseline": BASELINE_BUILD, "status": "running", "steps": [],
               "means": "Names and signatures read from this build. Not a statement that the build is tested."}

    def save():
        temporary = out / "receipt.json.tmp"
        temporary.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(out / "receipt.json")

    def stop(reason):
        receipt.update(status="stopped", reason=reason)
        print("STOPPED: " + reason)
        return 2

    before = _repo_state()
    try:
        env = isolated_environment(hython, scratch)
        print("Checking the Houdini and Python versions...")
        (scratch / "identity.py").write_text(_IDENTITY, encoding="utf-8")
        first = run_step([hython, scratch / "identity.py"], out / "logs" / "00_identity.log", env, scratch, 600)
        receipt["steps"].append(dict(name="identity", **first))
        lines = (out / "logs" / "00_identity.log").read_text(encoding="utf-8", errors="replace").splitlines()
        found = next((json.loads(x[len(MARK):]) for x in lines if x.startswith(MARK)), None)
        if first["exit_code"] != 0 or not found:
            return stop("Houdini did not report its version; see logs/00_identity.log")
        receipt["houdini"], receipt["python"] = found["houdini"], found["python"]
        if found["houdini"] != args.expect:
            return stop(f"this is Houdini {found['houdini']}, not {args.expect}")
        if ".".join(found["python"].split(".")[:2]) != REQUIRED_PYTHON:
            return stop(f"its Python is {found['python']}; SYNAPSE's bundled libraries need {REQUIRED_PYTHON}")
        if found["preferences"] and scratch not in Path(found["preferences"]).resolve().parents:
            return stop("Houdini did not use the temporary preference folder")
        if not found.get("apex_sops"):
            return stop("this Houdini shows no apex:: SOP types, so its own packages did not load; "
                        "the capture would leave out APEX and KineFX")
        save()
        for number, step in enumerate(plan(args.expect, out), 1):
            minutes = limits.get(step["name"], step["minutes"])
            row = {"name": step["name"], "runs_in": step["by"]}
            receipt["steps"].append(row)
            missing = [p.name for p in step.get("needs", ()) if not p.exists()]
            if missing:
                row.update(ok=False, skipped="needs " + ", ".join(missing))
                print(f"[{number:2}] {step['name']}: skipped, needs {', '.join(missing)}")
                save()
                continue
            print(f"[{number:2}] {step['name']} (limit {minutes:g} min)...", flush=True)
            script, *rest = step["args"]
            program = [hython] if step["by"] == "hython" else [sys.executable, "-B"]
            row.update(run_step(program + [REPO / script] + rest, out / "logs" / f"{number:02}_{step['name']}.log",
                                env, scratch, 60 * minutes))
            problems = [] if row["exit_code"] == 0 else ["timed out" if row["timed_out"] else f"exit code {row['exit_code']}"]
            problems += [p.name + " was not written" for p in step["makes"] if not p.exists()]
            report = step.get("report")
            if report is not None and report.exists():
                data = _json(report) or {}
                stamp = data.get("houdini_version") or data.get("build")
                row["probe_errors"] = _errors_in(report)
                if stamp != args.expect:
                    problems.append(f"{report.name} is stamped {stamp}")
                if row["probe_errors"]:
                    problems.append(f"{row['probe_errors']} probe errors")
                if data.get("truncated"):
                    problems.append("the symbol table was truncated")
            if step.get("copy") and step["copy"][0].is_file():
                source, target = step["copy"]
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
            row.update(ok=not problems, problems=problems,
                       outputs=_hashes(out, list(step["makes"]) + [step["copy"][1]] if step.get("copy") else step["makes"]))
            if problems:
                print("     needs a look: " + "; ".join(problems))
            save()
        done = [s for s in receipt["steps"] if s["name"] != "identity"]
        receipt["total_probe_errors"] = sum(s.get("probe_errors") or 0 for s in done)
        clean = all(s["ok"] for s in done)
        receipt["status"] = "complete" if clean else "needs_review"
        print(("All steps clean. " if clean else "Finished; some steps need a look. ") + f"Read {out / 'delta.md'}")
        return 0 if clean else 1
    finally:
        after = _repo_state()
        receipt["repository_files_changed"] = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        if receipt["repository_files_changed"]:
            receipt["status"] = "needs_review" if receipt["status"] == "complete" else receipt["status"]
            print("WARNING: files in the repository changed during the capture; see receipt.json")
        if receipt["status"] == "running":
            receipt["status"] = "interrupted"
        receipt["finished"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        shutil.rmtree(scratch, ignore_errors=True)
        receipt["temporary_folder_removed"] = not scratch.exists()
        save()


def _refuse(reason: str) -> int:
    print("STOPPED: " + reason)
    return 2


# ---------------------------------------------------------------------------
# Compare: pure Python, no Houdini
# ---------------------------------------------------------------------------

def _categories(folder: Path) -> dict:
    result = {}
    for path in sorted(folder.glob("*.json")):
        if not path.name.startswith("_") and path.name != "apex_callbacks.json":
            data = _json(path) or {}
            if isinstance(data.get("types"), dict):
                result[path.stem] = data["types"]
    return result


def _core(name: str) -> str:
    parts = [p for p in name.split("::") if "/" not in p]
    if len(parts) > 1 and re.fullmatch(r"[\d.]+", parts[-1]):
        parts.pop()
    return parts[-1] if parts else name


def _homes(catalog: dict, emitted: str) -> dict:
    """{Category/full name: entry} for what createNode(emitted) could reach."""
    exact = "::" in emitted
    return {f"{category}/{name}": entry for category, types in catalog.items() for name, entry in types.items()
            if name == emitted or (re.sub(r"::[\d.]+$", "", name) == emitted if exact else _core(name) == emitted)}


def written_names() -> set:
    """Every string the product's code holds, whole or quoted inside a longer
    one: the parm names it could write, including those in generated code."""
    names = set()
    for path in (REPO / "python" / "synapse").rglob("*.py"):
        if "_vendor" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8", errors="replace"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                names.add(node.value)
                names.update(re.findall(r"""['"]([\w:#]+)['"]""", node.value))
    return names


def compare_types(old: dict, new: dict, names, used) -> list:
    """Node types SYNAPSE creates whose definition differs between the builds.
    Parms are compared where the product holds the name; the rest are counted."""
    rows = []
    for name in sorted(names):
        before, after = _homes(old, name), _homes(new, name)
        row = {"type": name}
        if before and not after:
            row["gone"] = sorted(before)
        elif sorted(before) != sorted(after):
            row["removed_versions"] = sorted(before.keys() - after.keys())
            row["added_versions"] = sorted(after.keys() - before.keys())
        changes = []
        for home in sorted(before.keys() & after.keys()):
            a, b = before[home], after[home]
            for field in ("min_inputs", "max_inputs", "max_outputs", "deprecated"):
                if a.get(field) != b.get(field):
                    changes.append({"where": home, "field": field, "old": a.get(field), "new": b.get(field)})
            pa = {p.get("name"): p for p in a.get("parms") or []}
            pb = {p.get("name"): p for p in b.get("parms") or []}
            lost, added = pa.keys() - pb.keys(), pb.keys() - pa.keys()
            if lost or added:
                changes.append({"where": home, "field": "parms", "removed": sorted(x for x in lost if x in used),
                                "removed_unused": len([x for x in lost if x not in used]), "added": len(added)})
            for parm in sorted(x for x in pa.keys() & pb.keys() if x in used):
                for field in ("data_type", "num_components", "default", "menu_tokens"):
                    if pa[parm].get(field) != pb[parm].get(field):
                        changes.append({"where": f"{home}.{parm}", "field": field,
                                        "old": pa[parm].get(field), "new": pb[parm].get(field)})
        if changes:
            row["changes"] = changes
        if len(row) > 1:
            rows.append(row)
    return rows


def compare_inputs(old: dict, new: dict) -> list:
    """Input and output names, in order, for types both builds measured."""
    rows = []
    a, b = (old or {}).get("entries") or {}, (new or {}).get("entries") or {}
    for key in sorted(a.keys() & b.keys()):
        for field in ("input_labels", "output_labels", "num_ordered_inputs"):
            if a[key].get(field) is not None and b[key].get(field) is not None and a[key][field] != b[key][field]:
                rows.append({"type": key, "field": field, "old": a[key][field], "new": b[key][field]})
    return rows


_CODE_WORDS = re.compile(r"python|\bscript\b|\bcallback\b", re.I)
_SHELL_WORDS = re.compile(r"\bcommand\b|\bshell\b|\bunix\b|\blua\b", re.I)
_PY_DEFAULT = re.compile(r"\bhou\.|\bimport\s+\w|\bpdg\.|\bdef\s+\w+\(")


def _code_like(category: str, name: str, entry: dict, tagged) -> list:
    """(parm or None, why) for everything on this type that looks like it runs code."""
    found = []
    core = _core(name).lower()
    if "python" in core or "script" in core:
        found.append((None, "type name"))
    if core == "unix" or "command" in core or "shell" in core:
        found.append((None, "type name"))
    parms = entry.get("parms") or []
    names = {p.get("name"): p for p in parms}
    for parm in parms:
        name_, label = parm.get("name") or "", parm.get("label") or ""
        if (category, name, name_) in tagged:
            found.append((name_, "Houdini marks it as Python"))
        elif "python" in ((names.get("l" + name_) or {}).get("menu_tokens") or []):
            found.append((name_, "has a Python/HScript language menu"))
        elif parm.get("data_type") == "String":
            default = parm.get("default")
            text = " ".join(str(x) for x in default) if isinstance(default, list) else str(default or "")
            if _CODE_WORDS.search(label) or _SHELL_WORDS.search(label):
                found.append((name_, f"label '{label}'"))
            elif _PY_DEFAULT.search(text):
                found.append((name_, "default value is Python"))
    return found


def compare_code(old: dict, new: dict, policy, tagged) -> dict:
    """Python- or shell-looking types and parms the panel would let through."""
    rows_types, rows_parms = [], {}
    for category, types in new.items():
        for name, entry in types.items():
            found = _code_like(category, name, entry, tagged)
            if not found:
                continue
            is_new = name not in old.get(category, {})
            old_parms = {p.get("name") for p in (old.get(category, {}).get(name) or {}).get("parms") or []}
            open_parms = []
            for parm, why in found:
                if parm is None:
                    continue
                if not (policy.is_code_parm_name(parm) or policy.is_shell_parm_name(parm)):
                    open_parms.append(parm)
                    row = rows_parms.setdefault(parm, {"parm": parm, "why": why, "on": [], "new_in_this_build": False})
                    row["on"].append(f"{category}/{name}")
                    row["new_in_this_build"] |= parm not in old_parms
            # A type whose code parms are all refused needs no entry of its own.
            by_name = any(parm is None for parm, _ in found)
            if (by_name or open_parms) and not (policy.is_python_node_type(name) or policy.is_shell_node_type(name)):
                rows_types.append({"type": f"{category}/{name}", "why": sorted({w for _, w in found}),
                                   "parms_not_blocked": sorted(set(open_parms)), "new_in_this_build": is_new})
    order = lambda row: (not row["new_in_this_build"], row.get("type") or row["parm"])  # noqa: E731
    return {"types_not_blocked": sorted(rows_types, key=order),
            "parms_not_blocked": sorted(rows_parms.values(), key=order)}


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_delta(build: str, out: Path) -> dict:
    drop, work = out / "drop_in", out / "work"
    new_dir = drop / "rag" / "catalog" / f"h{build}"
    if not (BASELINE / "_manifest.json").is_file():
        raise SystemExit(f"the comparison needs the {BASELINE_BUILD} catalogue at {BASELINE}")
    old, new = _categories(BASELINE), _categories(new_dir)
    emitted = {row["type_name"] for row in json.loads((work / "emitted_node_types.json").read_text(encoding="utf-8"))["entries"]}
    scanner = _load(REPO / "scripts" / "catalog_conformance.py")
    found = scanner.scan_product()
    allowed = set(json.loads((REPO / "tests/fixtures/catalog_conformance_baseline.json").read_text(encoding="utf-8"))["misses"])
    created = emitted | {literal for kind, _, literal in found if kind == "type"}
    new_misses = scanner.current_misses(new_dir, found)
    if str(REPO / "python") not in sys.path:
        sys.path.insert(0, str(REPO / "python"))
    from synapse.panel import worker_policy
    sweep = _json(work / "code_parms.json")
    tagged = {(r["category"], r["type"], r["parm"]) for r in (sweep or {}).get("parms", []) if "python" in r["language"]}
    code = compare_code(old, new, worker_policy, tagged)
    code["python_tag_sweep"] = "included" if sweep else "missing: parameters known only by tag are not listed"
    old_wires = _json(REPO / NOTES / f"verified_connectivity_{BASELINE_BUILD}.json")
    new_wires = _json(drop / NOTES / f"verified_connectivity_{build}.json")
    return {
        "schema": "houdini_build_delta/v1", "old": BASELINE_BUILD, "new": build,
        "scope": "Only names SYNAPSE uses. Names built at run time are not seen.",
        "names_lost": sorted(new_misses - allowed),
        "known_misses_that_now_exist": sorted(allowed - new_misses),
        "node_types": compare_types(old, new, created, written_names()),
        "inputs": compare_inputs(old_wires, new_wires) if new_wires else None,
        "code": code,
    }


def _short(value, limit=90) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit - 3] + "..."


def render_delta(delta: dict) -> str:
    lines = [f"# Houdini {delta['new']} against {delta['old']}", "", delta["scope"], ""]

    def section(title, rows, show, none, limit=25):
        lines.extend([f"## {title}: {len(rows)}", ""])
        lines.extend(["- " + show(r) for r in rows[:limit]] or [none])
        if len(rows) > limit:
            lines.append(f"- and {len(rows) - limit} more in delta.json")
        lines.append("")

    section("Names SYNAPSE writes that this build does not have", delta["names_lost"],
            lambda r: "`{}` {} in `{}`".format(*(r.split("|")[i] for i in (2, 0, 1))), "None.")
    gone = [r for r in delta["node_types"] if "gone" in r]
    section("Node types SYNAPSE creates that are gone", gone, lambda r: f"`{r['type']}` was {', '.join(r['gone'])}", "None.")
    versions = [r for r in delta["node_types"] if r.get("added_versions") or r.get("removed_versions")]
    section("Node types with other versions", versions, lambda r: "`{}` added {} removed {}".format(
        r["type"], r["added_versions"] or "none", r["removed_versions"] or "none"), "None.")
    changes = [c for r in delta["node_types"] for c in r.get("changes", ())]

    def change(c):
        if c["field"] == "parms":
            return f"`{c['where']}` parms removed: {_short(c['removed'])} and {c['removed_unused']} SYNAPSE does not name; {c['added']} added"
        return f"`{c['where']}` {c['field']} {_short(c['old'], 60)} -> {_short(c['new'], 60)}"

    section("Changes on node types SYNAPSE creates", changes, change, "None.")
    if delta["inputs"] is None:
        lines.extend(["## Inputs: not compared", "", "No connectivity was captured.", ""])
    else:
        section("Inputs or outputs renamed or moved", delta["inputs"],
                lambda r: f"`{r['type']}` {r['field']} {_short(r['old'])} -> {_short(r['new'])}", "None.")
    code = delta["code"]
    lines.extend(["Python and shell below: anything that looks like it runs code and that the panel would not refuse. "
                  "A person decides; some are not code. Tag sweep: " + code["python_tag_sweep"] + ".", ""])
    for kind, title in (("types_not_blocked", "node types"), ("parms_not_blocked", "parms")):
        fresh = [r for r in code[kind] if r["new_in_this_build"]]
        section(f"Code-looking {title} new in this build and not blocked", fresh,
                lambda r: f"`{r.get('type') or r['parm']}` ({_short(r['why'])})"
                + (f" on {_short(r['on'])}" if "on" in r else ""), "None.", limit=60)
        known = [r.get("type") or r["parm"] for r in code[kind] if not r["new_in_this_build"]]
        if known:
            lines.extend([f"Already in {delta['old']} and not blocked: {len(known)}. "
                          + ("See delta.json." if len(known) > 100 else ", ".join(f"`{n}`" for n in known)), ""])
    return "\n".join(lines)


def compare(build: str, out: Path) -> int:
    delta = build_delta(build, out)
    (out / "delta.json").write_text(json.dumps(delta, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "delta.md").write_text(render_delta(delta), encoding="utf-8")
    print(f"DELTA: lost {len(delta['names_lost'])} names, {len(delta['node_types'])} node types differ -> {out / 'delta.md'}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Capture one Houdini build for SYNAPSE (see the top of this file).")
    parser.add_argument("--hython", type=Path, help="that build's bin/hython.exe")
    parser.add_argument("--expect", default="22.0.508", help="the build it must be (default %(default)s)")
    parser.add_argument("--out", type=Path, required=True, help="a new or empty folder outside this repository")
    parser.add_argument("--limit", action="append", default=[], metavar="STEP=MINUTES",
                        help="change one step's time limit; can be repeated")
    parser.add_argument("--compare", metavar="BUILD", help=argparse.SUPPRESS)   # the last step runs itself
    args = parser.parse_args(argv)
    if args.compare:
        return compare(args.compare, args.out)
    if args.hython is None:
        parser.error("--hython is required")
    known, limits = {step["name"] for step in plan(args.expect, args.out)}, {}
    for text in args.limit:
        name, _, minutes = text.partition("=")
        try:
            limits[name] = float(minutes)
        except ValueError:
            limits[name] = 0
        if name not in known or not 0 < limits[name] < float("inf"):
            parser.error(f"--limit {text}: use STEP=MINUTES with a step from: {', '.join(sorted(known))}")
    return capture(args, limits)


if __name__ == "__main__":
    raise SystemExit(main())
