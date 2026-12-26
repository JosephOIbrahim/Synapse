"""The smart file cache: fingerprint, out-of-date reasons, records, measuring, forecasts.

No Houdini. A small stand-in graph with the HOM calls smart_cache uses. Not proven here:
that 22.0.508 answers these calls the same way, that a pre-cook's kept frames plus the
rest equal one full run, or anything about time (tests/assay_h22_smart_cache.py, later).
"""
import json
import os
from pathlib import Path

import pytest
from synapse.sims import cache_control as C
from synapse.sims import cache_job as J
from synapse.sims import smart_cache as S

# ------------------------------------------------------------------ stand-in


class Key:
    def __init__(self, frame, value, expr="", lang="exprLanguage.Hscript"):
        self.f, self.v, self.e, self.lang = frame, value, expr, lang

    def expressionLanguage(self):
        return self.lang

    def frame(self):
        return self.f

    def value(self):
        return self.v

    def expression(self):
        return self.e

    def isExpressionSet(self):
        return bool(self.e)


class Parm:
    def __init__(self, name, value, file=False, kind=None):
        self._name, self.value, self.keys, self.file = name, value, [], file
        self.kind = kind or ("file" if file else "plain")

    def name(self):
        return self._name

    def keyframes(self):
        return list(self.keys)

    def unexpandedString(self):
        if not isinstance(self.value, str):
            raise TypeError("not a string parm")
        return self.value

    def eval(self):
        if self.keys or "`" in str(self.value):
            raise AssertionError("an expression was evaluated")
        return self.value

    def evalAsStringAtFrame(self, frame):
        return str(self.value).replace("$F4", f"{int(frame):04d}")

    def parmTemplate(self):
        kind = self.kind
        return type("T", (), {"stringType": lambda s: kind})()


class Type:
    def __init__(self, name, category="Sop", definition=None):
        self._name, self.cat, self.defn = name, category, definition

    def name(self):
        return self._name

    def nameWithCategory(self):
        return f"{self.cat}/{self._name}"

    def definition(self):
        return self.defn


class Node:
    def __init__(self, g, path, type_name, parms=None, category="Sop", definition=None):
        self.g, self._path = g, path
        self.t = Type(type_name, category, definition)
        self.ps = {}
        for k, v in (parms or {}).items():
            self.ps[k] = v if isinstance(v, Parm) else Parm(k, v)
        self.wires, self.refs, self.kids, self.bypassed, self.data = [], [], [], False, {}
        self.locked, self.display = True, None
        g.nodes[path] = self

    def path(self):
        return self._path

    def name(self):
        return self._path.rsplit("/", 1)[-1]

    def type(self):
        return self.t

    def parms(self):
        return list(self.ps.values())

    def parm(self, name):
        return self.ps.get(name)

    def parmTuple(self, name):
        return None

    def inputs(self):
        return list(self.wires)

    def outputs(self):
        return [n for n in self.g.nodes.values() if self in n.wires]

    def isBypassed(self):
        return self.bypassed

    def references(self, include_children=False):
        # On 22.0.508 this also lists links made while cooking (PC run 3): never read it.
        raise AssertionError("references() depends on cook state")

    def children(self):
        # A delayed definition (a nested locked asset not loaded yet) lists nothing until
        # it is synced, whatever else is called on it (PC run 4, 22.0.508).
        return [] if getattr(self, "delayed", False) else list(self.kids)

    def isDelayedDefinition(self):
        return getattr(self, "delayed", False)

    def syncDelayedDefinition(self):
        self.delayed = False
        self.g.syncs = getattr(self.g, "syncs", 0) + 1

    def allSubChildren(self):
        # As on 22.0.508 right after a load (PC run 4): only part of a locked asset's
        # contents. Walking children() level by level lists them all.
        return [k for k in self.kids if not getattr(self, "delayed", False)]

    def parent(self):
        return self.g.nodes.get(self._path.rsplit("/", 1)[0])

    def node(self, rel):
        """hou.Node.node: an absolute path, or one relative to this node."""
        if rel.startswith("/"):
            return self.g.nodes.get(rel)
        parts = self._path.split("/")
        for bit in rel.split("/"):
            if bit == "..":
                parts.pop()
            elif bit not in ("", "."):
                parts.append(bit)
        return self.g.nodes.get("/".join(parts))

    def isEditableInsideLockedHDA(self):
        return getattr(self, "editable", False)

    def displayNode(self):
        return self.display

    def isLockedHDA(self):
        return self.locked

    def userData(self, key):
        return self.data.get(key)

    def setUserData(self, key, value):
        self.data[key] = value


def refer(node, target, parm="scale", name="ref"):
    """An expression on ``node`` that reads ``target``'s parm, as an artist writes it."""
    node.ps[name] = Parm(name, 0.0)
    node.ps[name].keys = [Key(1, 0.0, f'ch("{target.path()}/{parm}")')]


class Defn:
    def __init__(self, path, modified):
        self.p, self.m = path, modified

    def libraryFilePath(self):
        return self.p

    def modificationTime(self):
        return self.m


class G:
    """The scene: /obj/sand with source -> solver -> cache -> after, and a control null."""

    stringParmType = type("SPT", (), {"FileReference": "file", "NodeReference": "node",
                                      "NodeReferenceList": "nodelist"})

    def __init__(self, folder):
        self.nodes, self.env, self.build = {}, {"JOB": "/jobs/a"}, "22.0.508"
        self.folder = folder
        self.text = type("Tx", (), {"expandString": staticmethod(lambda s: s.replace("$HIP", folder))})
        rock = Path(folder, "rock.bgeo")
        rock.write_bytes(b"r" * 10)
        self.ctrl = Node(self, "/obj/ctrl/null1", "null", {"scale": 1.0})
        self.src = Node(self, "/obj/sand/source", "mpmsource",
                        {"separation": 0.05, "geo": Parm("geo", "$HIP/rock.bgeo", file=True),
                         "tag": "$JOB/sand"})
        self.solver = Node(self, "/obj/sand/solver", "mpmsolver", {"substeps": 2, "gravity": -9.8})
        self.solver.wires = [self.src]
        self.cache = Node(self, "/obj/sand/cache", "filecache::2.0", {"f": [1, 24, 1]})
        self.cache.wires = [self.solver]
        self.after = Node(self, "/obj/sand/after", "null", {"x": 0})
        self.after.wires = [self.cache]

    def getenv(self, name):
        return self.env.get(name)

    def applicationVersionString(self):
        return self.build


@pytest.fixture()
def g(tmp_path):
    return G(tmp_path.as_posix())


def fp(g):
    return S.fingerprint(g.cache, g, frames=list(range(1, 25)))


def changed(g, edit):
    before = fp(g)
    edit(g)
    return S.compare(before, fp(g))


# ------------------------------------------------------------------ 12 changes caught and named


def _key(g):
    g.solver.ps["gravity"].keys = [Key(1, -9.8), Key(40, -9.8)]


def _dop(g):
    inner = Node(g, "/obj/sand/dop/pop", "popforce", {"amp": 1.0}, category="Dop")
    net = Node(g, "/obj/sand/dop", "dopnet", {})
    net.kids, net.display = [inner], inner
    g.solver.wires = [g.src, net]
    return inner


CHANGES = {
    "parameter value": (lambda g: setattr(g.solver.ps["substeps"], "value", 4), "substeps"),
    "expression text": (lambda g: setattr(g.src.ps["tag"], "value", "$JOB/sand_`$F`"), "tag"),
    "keyframe": (lambda g: setattr(g.solver.ps["gravity"], "keys", [Key(1, -9.8)]), "gravity"),
    "rewire": (lambda g: setattr(g.solver, "wires", [g.ctrl]), "rewired"),
    "inserted node": (lambda g: (setattr(Node(g, "/obj/sand/mid", "xform", {"s": 1}), "wires",
                                         [g.src]), setattr(g.solver, "wires",
                                                           [g.nodes["/obj/sand/mid"]])), "added"),
    "bypass": (lambda g: setattr(g.src, "bypassed", True), "bypassed"),
    "referenced parameter in another network": (
        lambda g: setattr(g.ctrl.ps["scale"], "value", 2.0), "scale"),
    "a node inside a DOP network": (lambda g: setattr(g.nodes["/obj/sand/dop/pop"].ps["amp"],
                                                      "value", 3.0), "amp"),
    "input file changed": (lambda g: Path(g.folder, "rock.bgeo").write_bytes(b"r" * 99), "file"),
    "node type version": (lambda g: setattr(g.solver.t, "_name", "mpmsolver::2.0"), "now a"),
    "Houdini build": (lambda g: setattr(g, "build", "22.0.512"), "Houdini"),
    "frame range": (lambda g: setattr(g.cache.ps["f"], "value", [1, 48, 1]), "own f"),
}


@pytest.mark.parametrize("case", sorted(CHANGES))
def test_every_listed_change_is_caught_and_named(g, case):
    refer(g.src, g.ctrl)
    _dop(g)
    edit, word = CHANGES[case]
    out = changed(g, edit)
    assert out["changed"], case
    assert any(word in r for r in out["reasons"]), (case, out["reasons"])


# ------------------------------------------------------------------ 8 non-changes


def _rename(g):
    """A rename changes paths, not places in the graph."""
    n = g.nodes.pop("/obj/sand/solver")
    n._path = "/obj/sand/solver_main"
    g.nodes[n._path] = n


NOT_CHANGES = {
    "downstream edit": lambda g: setattr(g.after.ps["x"], "value", 5),
    "frame change": lambda g: None,             # nothing upstream depends on the current frame
    "display flag": lambda g: setattr(g.after, "display_flag", True),
    "move": lambda g: setattr(g.solver, "position", (3, 4)),
    "selection": lambda g: setattr(g.solver, "selected", True),
    "rename": _rename,
    "another cache's record": lambda g: g.after.setUserData(S.USER_DATA_KEY, "[]"),
}


@pytest.mark.parametrize("case", sorted(NOT_CHANGES))
def test_these_never_make_it_out_of_date(g, case):
    out = changed(g, NOT_CHANGES[case])
    assert not out["changed"], out["reasons"]


def test_saving_and_reopening_keeps_the_record_and_matches(g):
    rec = S.new_record("cache", g.cache.path(), 1, "/c/v1", list(range(1, 25)), fp(g))
    rec["ended"] = "complete"
    S.write_record(g.cache, rec)
    saved = json.loads(json.dumps(g.cache.data))            # what a .hip keeps
    g.cache.data = saved
    again = S.read_records(g.cache)[-1]
    assert not S.compare(again["fingerprint"], fp(g))["changed"]


def test_reading_cooks_nothing_and_evaluates_no_expression(g):
    g.solver.ps["gravity"].keys = [Key(1, -9.8, "ch('/obj/ctrl/null1/scale')")]
    out = fp(g)                         # Parm.eval raises if an expression is evaluated
    assert out["nodes"]["0"]["parms"]["gravity"]["keys"][0][1].startswith("ch(")


# ------------------------------------------------------------------ what it can't see


@pytest.mark.parametrize("code", [
    'v@P = point("op:/obj/other/geo", "P", @ptnum);',
    "geo = hou.node('/obj/x').geometry()",
    'string s = "$HIP/extra.bgeo"; f@a = 1;',
])
def test_code_that_reads_outside_its_inputs_is_cant_tell_and_named(g, code):
    w = Node(g, "/obj/sand/wrangle", "attribwrangle", {"snippet": code})
    w.wires = [g.src]
    g.solver.wires = [w]
    out = fp(g)
    assert [b["path"] for b in out["blind"]] == ["/obj/sand/wrangle"]


def test_plain_vex_is_not_blind(g):
    w = Node(g, "/obj/sand/wrangle", "attribwrangle", {"snippet": "v@v *= 0.5;"})
    w.wires = [g.src]
    g.solver.wires = [w]
    assert fp(g)["blind"] == []


def test_a_file_path_made_by_an_expression_is_cant_tell(g):
    g.src.ps["geo"].value = "`chs('../name')`.bgeo"
    assert fp(g)["blind"][0]["path"] == "/obj/sand/source"


def test_an_environment_variable_change_is_caught(g):
    out = changed(g, lambda g: g.env.update(JOB="/jobs/b"))
    assert out["changed"] and any("$JOB" in r for r in out["reasons"])


def test_a_locked_asset_is_covered_by_its_definition_and_an_unlocked_one_is_read_inside(g, tmp_path):
    lib = tmp_path / "tools.hda"
    lib.write_bytes(b"a")
    asset = Node(g, "/obj/sand/tool", "mytool", {"k": 1}, definition=Defn(str(lib), 100))
    inner = Node(g, "/obj/sand/tool/inside", "xform", {"s": 1})
    asset.kids, asset.display = [inner], inner
    asset.wires = [g.src]
    g.solver.wires = [asset]
    out = changed(g, lambda g: setattr(asset.t.defn, "m", 200))
    assert any("asset definition" in r for r in out["reasons"])
    asset.locked = False
    out = changed(g, lambda g: setattr(inner.ps["s"], "value", 2))
    assert out["changed"] and any("/obj/sand/tool/inside" in r for r in out["reasons"])


# ------------------------------------------------------------------ keyframes: what stays valid


def test_a_later_keyframe_edit_keeps_frames_before_the_stretch_it_changes(g):
    g.solver.ps["gravity"].keys = [Key(1, -9.8), Key(30, -9.8), Key(60, -9.8)]
    out = changed(g, lambda g: setattr(g.solver.ps["gravity"], "keys",
                                       [Key(1, -9.8), Key(30, -9.8), Key(60, -2.0)]))
    assert out["valid_before"] == 30


def test_an_edit_of_the_first_key_or_any_other_change_keeps_nothing(g):
    g.solver.ps["gravity"].keys = [Key(1, -9.8), Key(30, -9.8)]
    out = changed(g, lambda g: setattr(g.solver.ps["gravity"], "keys",
                                       [Key(1, -5.0), Key(30, -9.8)]))
    assert out["changed"] and out["valid_before"] is None
    g.solver.ps["gravity"].keys = [Key(1, -9.8), Key(30, -9.8)]

    def two(g):
        g.solver.ps["gravity"].keys = [Key(1, -9.8), Key(30, -1.0)]
        g.solver.ps["substeps"].value = 3
    out = changed(g, two)
    assert out["valid_before"] is None


# ------------------------------------------------------------------ state


def _files(folder, frames, size=100):
    os.makedirs(folder, exist_ok=True)
    for f in frames:
        Path(folder, f"c_v1.{f:04d}.bgeo.sc").write_bytes(b"x" * size)
    return C._frames_on_disk(folder)


def test_state_covers_every_case(g, tmp_path):
    folder = str(tmp_path / "v1")
    frames = list(range(1, 25))

    def state():
        return S.state(g.cache, g, folder_files=lambda v: C._frames_on_disk(folder),
                       current_version=1, frames=frames)["state"]
    assert state() == "not_cached"
    _files(folder, frames[:5])
    assert state() == "unknown"
    rec = S.new_record("cache", g.cache.path(), 1, folder, frames, fp(g))
    rec["ended"] = "complete"
    S.write_record(g.cache, rec)
    assert state() == "incomplete"
    _files(folder, frames)
    assert state() == "up_to_date"
    w = Node(g, "/obj/sand/wrangle", "attribwrangle", {"snippet": 'point("op:/x", "P", 0)'})
    w.wires, g.solver.wires = [g.src], [w]
    assert state() == "out_of_date"          # a definite change wins over can't tell
    rec = S.new_record("cache", g.cache.path(), 1, folder, frames, fp(g))
    rec["ended"] = "complete"
    S.write_record(g.cache, rec)
    out = S.state(g.cache, g, folder_files=lambda v: C._frames_on_disk(folder),
                  current_version=1, frames=frames)
    assert out["state"] == "cant_tell" and "/obj/sand/wrangle" in out["says"]


def test_records_keep_the_newest_and_the_log_has_no_fingerprint(g, tmp_path):
    log = str(tmp_path / "log" / "cache_records.jsonl")
    for i in range(S.KEEP_RECORDS + 3):
        S.write_record(g.cache, S.new_record("cache", "/c", i, "/c/v", [1, 2], fp(g)), log)
    assert len(S.read_records(g.cache)) == S.KEEP_RECORDS
    lines = [json.loads(x) for x in Path(log).read_text(encoding="utf-8").splitlines()]
    assert len(lines) == S.KEEP_RECORDS + 3 and all("fingerprint" not in x for x in lines)
    assert lines[0]["schema"] == S.RECORD_SCHEMA


# ------------------------------------------------------------------ measuring and forecasting


def _timed(tmp_path, seconds, sizes, start=1000.0):
    paths, t = {}, start
    for i, (s, b) in enumerate(zip(seconds, sizes)):
        t += s
        p = tmp_path / f"c.{i + 1:04d}.bgeo.sc"
        p.write_bytes(b"x" * b)
        os.utime(p, (t, t))
        paths[i + 1] = str(p)
    return paths


def test_measure_reads_time_and_size_from_the_files(tmp_path):
    m = S.measure(_timed(tmp_path, [5, 1, 2], [100, 110, 120]), 1000.0)
    assert [x["seconds"] for x in m] == [5, 1, 2] and m[0]["startup"] and not m[1]["startup"]
    assert [x["bytes"] for x in m] == [100, 110, 120]


def test_an_early_forecast_is_a_lower_bound_only_and_says_why(tmp_path):
    m = S.measure(_timed(tmp_path, [5, 1, 2], [100, 100, 100]), 1000.0)
    fc = S.forecast(m, list(range(1, 241)))
    assert fc["label"] == "forecast" and fc["time_high"] is None
    assert fc["time_low"] == pytest.approx(8 + 1 * 237)       # cheapest steady frame = 1
    assert fc["disk_high"] is None and "lower bound" in fc["why"]
    assert "at least" in S.describe(fc, J.human_bytes)


def test_a_later_forecast_carries_the_trend_and_the_upper_bound_covers_a_slowdown(tmp_path):
    secs = [3] + [1 + 0.1 * i for i in range(29)]              # slowing down
    m = S.measure(_timed(tmp_path, secs, [100 + i for i in range(30)]), 1000.0)
    frames = list(range(1, 101))
    fc = S.forecast(m, frames)
    actual_rest = sum(1 + 0.1 * i for i in range(29, 99))
    assert fc["time_low"] < sum(secs) + actual_rest <= fc["time_high"] + 1e-6
    assert fc["disk_low"] <= fc["disk_high"]


def test_nothing_measured_gives_no_number():
    fc = S.forecast([], [1, 2, 3])
    assert fc["time_low"] is None and "no forecast" in fc["why"]


def test_warnings_say_will_or_may():
    fc = {"time_low": 100, "time_high": None, "disk_low": 10, "disk_high": 50}
    assert S.warnings(fc, free_bytes=1000, time_limit=60) == ["will pass its time limit"]
    assert S.warnings(fc, free_bytes=48, time_limit=200) == ["may run out of disk space",
                                                            "may pass its time limit"]
    assert S.warnings(fc, free_bytes=5) == ["will run out of disk space"]


def test_frames_on_disk_reads_frame_numbers(tmp_path):
    for n in ("c_v2.0001.bgeo.sc", "c_v2.0002.bgeo.sc", "c_v2.0010.vdb", "notes.txt"):
        (tmp_path / n).write_text("x")
    assert sorted(C._frames_on_disk(str(tmp_path))) == [1, 2, 10]


def test_every_houdini_name_used_is_in_the_508_symbol_table():
    import re
    repo = Path(__file__).resolve().parents[1]
    table = json.loads((repo / "python/synapse/cognitive/tools/data/h22.0.508_symbol_table.json")
                       .read_text(encoding="utf-8"))["symbols"]
    known = {s.rsplit(".", 1)[-1] for s in table}
    src = (repo / "python/synapse/sims/smart_cache.py").read_text(encoding="utf-8")
    called = set(re.findall(r"\.([a-z]+[A-Z]\w*)\(", src))
    called |= set(re.findall(r'getattr\(\w+, "([a-z]+[A-Z]\w*)"', src))
    called |= {"displayNode", "renderNode"}
    assert called and called <= known, sorted(called - known)


def test_a_file_replaced_after_writing_makes_it_out_of_date(g, tmp_path):
    folder = str(tmp_path / "v1")
    frames = list(range(1, 4))
    on_disk = _files(folder, frames)
    rec = S.new_record("cache", g.cache.path(), 1, folder, frames, fp(g))
    rec["ended"] = "complete"
    rec["files"] = {str(f): S._file_stamp(p) for f, p in on_disk.items()}
    S.write_record(g.cache, rec)

    def state():
        return S.state(g.cache, g, folder_files=lambda v: C._frames_on_disk(folder),
                       current_version=1, frames=frames)
    assert state()["state"] == "up_to_date"
    Path(on_disk[2]).write_bytes(b"y" * 7)          # Save to Disk by hand, or a copied file
    out = state()
    assert out["state"] == "out_of_date" and "replaced" in out["says"] and "frame 2" in out["says"]


def test_the_previous_versions_curve_shapes_the_forecast(tmp_path):
    prev = [{"frame": f, "seconds": 1.0 + (2.0 if f > 50 else 0.0), "bytes": 100,
             "startup": f == 1} for f in range(1, 101)]
    now = S.measure(_timed(tmp_path, [4, 2, 2], [100, 100, 100]), 1000.0)   # twice as slow
    fc = S.forecast(now, list(range(1, 101)), prev)
    rest = sum(p["seconds"] for p in prev[3:])
    assert fc["time_likely"] == pytest.approx(8 + 2 * rest)
    assert fc["time_low"] <= fc["time_likely"] <= fc["time_high"]
    assert "previous version" in fc["why"]


def test_the_machine_facts_stay_in_the_local_log_and_out_of_the_scene(tmp_path):
    class Node:
        text = ""
        def userData(self, key): return self.text
        def setUserData(self, key, text): self.text = text
    node, log = Node(), tmp_path / "log.jsonl"
    facts = {"machine": {"threads": 48, "free_ram": 1, "model_server_up": True}, "schema": S.RECORD_SCHEMA}
    node.text = json.dumps([{"id": "old", "scene": "sh010", **facts}])      # as 5.110 wrote it
    new = {"id": "new", "scene": "sh010", "folder": "/c", "fingerprint": {"nodes": {}}, **facts}
    S.write_record(node, new, str(log))
    assert [r["id"] for r in S.read_records(node)] == ["old", "new"]
    assert "machine" not in node.text and "threads" not in node.text
    assert S.read_records(node)[1] == {k: v for k, v in new.items() if k != "machine"}
    assert json.loads(log.read_text())["machine"]["threads"] == 48
    assert new["machine"]["threads"] == 48                                  # the caller's own is untouched


def test_the_machine_facts_are_measured_or_none(g, monkeypatch):
    monkeypatch.setattr(S, "_port_open", lambda port: False)
    g.hipFile = type("H", (), {"path": staticmethod(lambda: "/shots/sh010_sand.hip")})
    m = S.machine(g)
    assert m["scene"] == "sh010_sand" and m["model_server_up"] is False
    assert m["threads"] and (m["free_ram"] is None or m["free_ram"] > 0)


def test_the_high_end_holds_a_noisy_growing_sim():
    import random
    rng = random.Random(3)
    rows = [{"frame": f, "bytes": 100, "startup": f == 1,
             "seconds": 5.0 if f == 1 else 0.4 + 0.02 * f + rng.random() * 0.05}
            for f in range(1, 97)]
    actual = sum(r["seconds"] for r in rows)
    for k in (24, 48, 72):
        fc = S.forecast(rows[:k], list(range(1, 97)))
        assert fc["time_low"] <= actual <= fc["time_high"], k


def test_a_cache_without_a_version_is_not_called_version_none(g, tmp_path):
    folder, frames = str(tmp_path / "plain"), list(range(1, 25))
    _files(folder, frames)
    rec = S.new_record("cache", g.cache.path(), None, folder, frames, fp(g))
    rec["ended"] = "complete"
    S.write_record(g.cache, rec)
    out = S.state(g.cache, g, folder_files=lambda v: C._frames_on_disk(folder), current_version=None, frames=frames)
    assert out["state"] == "up_to_date" and "None" not in out["says"] and "since it was written" in out["says"]
