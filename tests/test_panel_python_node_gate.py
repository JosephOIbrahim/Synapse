"""The panel worker may not create Python nodes or write code into a parm.

The 2026-08-18 consent ruling: the interactive panel worker may NOT run code.
houdini_execute_python / houdini_execute_vex were refused, but a Python Script
LOP, a Python SOP or a Python TOP created with houdini_create_node (or inside
synapse_solaris_build_graph) and given code with houdini_set_parm ran the same
code on cook. worker_policy.python_node_decision closes that, in standard,
strict, demo and proposal modes; unrestricted keeps its documented behaviour.

The gate is tested twice: on the policy function, and through the worker's
real dispatch (ClaudeWorker._execute_tool_block), both directly and through
the tool gateway (synapse_call_tool), asserting the refused call never
reaches the MCP dispatch.
"""

import glob
import importlib
import json
import os
import re
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import pkgbootstrap

from synapse.panel import tool_gateway as gw
from synapse.panel import worker_policy as wp
from synapse.server.locked_hda import core_type_name

_REPO = Path(__file__).resolve().parents[1]
_CATALOGUE = _REPO / "rag" / "catalog" / "h22.0.400"
_GATED_MODES = ("standard", "strict", "demo", "proposal")
_ENV = ("SYNAPSE_WORKER_TOOL_MODE", "SYNAPSE_WORKER_TOOL_PROFILE",
        "SYNAPSE_WORKER_TOOL_ALLOWLIST", "SYNAPSE_WORKER_TOOL_GATEWAY")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)


def _mode(monkeypatch, mode):
    monkeypatch.setenv("SYNAPSE_WORKER_TOOL_MODE", mode)


def _allowed(name, args):
    return wp.is_tool_allowed_for_worker(name, tool_input=args)


# --------------------------------------------------------------------------
# The catalogue-derived lists
# --------------------------------------------------------------------------

def _catalogue():
    """{category: {full type name: type entry}} from the live catalogue."""
    out = {}
    for path in sorted(glob.glob(str(_CATALOGUE / "*.json"))):
        base = os.path.basename(path)
        if base.startswith("_") or base == "apex_callbacks.json":
            continue
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        out[data["category"]] = data.get("types", {})
    return out


@pytest.fixture(scope="module")
def catalogue():
    # Tracked in the repo: a missing catalogue is a failure, not a skip.
    assert _CATALOGUE.is_dir(), _CATALOGUE
    return _catalogue()


def test_list_is_pinned_and_holds_the_python_lop_and_sop():
    names = wp._PYTHON_TYPE_NAMES
    assert names, "the Python node type list is empty"
    assert "pythonscript" in wp.PYTHON_NODE_TYPES["Lop"]
    assert "python" in wp.PYTHON_NODE_TYPES["Sop"]
    assert "pythonscript" in wp.PYTHON_NODE_TYPES["Top"]
    for wrangle in ("attribwrangle", "volumewrangle", "pointwrangle",
                    "attribvop", "snippet"):
        assert wrangle not in names


def test_every_listed_type_is_in_its_catalogue(catalogue):
    for category, names in wp.PYTHON_NODE_TYPES.items():
        cores = {core_type_name(full).lower() for full in catalogue[category]}
        for name in names:
            assert name in cores, (category, name)


_CODE_LABELS = ("python code", "python snippet", "python expression")
_PY_DEFAULT = re.compile(r"\bhou\.|\bimport\s+\w|\bpdg\.|\bdef\s+\w+\(")


def _string_parms(entry):
    return [p for p in entry.get("parms", []) if p.get("data_type") == "String"]


def _derived_python_types(catalogue):
    """The catalogue half of the derivation in worker_policy, re-run."""
    found = set()
    for category, types_ in catalogue.items():
        for full, entry in types_.items():
            core = core_type_name(full).lower()
            for parm in _string_parms(entry):
                label = (parm.get("label") or "").lower()
                default = parm.get("default")
                text = " ".join(x for x in default if isinstance(x, str)) \
                    if isinstance(default, list) else ""
                if any(tag in label for tag in _CODE_LABELS) or (
                        label.endswith("callback") and _PY_DEFAULT.search(text)):
                    found.add((category, core))
            if core.startswith("python"):
                found.add((category, core))
    return found


def test_catalogue_derivation_is_covered(catalogue):
    """A catalogue regen that adds a Python node fails here until it is
    listed."""
    listed = {(c, n) for c, names in wp.PYTHON_NODE_TYPES.items() for n in names}
    missing = _derived_python_types(catalogue) - listed
    assert not missing, sorted(missing)


def test_no_listed_name_is_a_non_python_type_elsewhere(catalogue):
    """The match is category-blind (the policy does not know the parent's
    context), so a listed core name must not also name an ordinary type."""
    listed = {(c, n) for c, names in wp.PYTHON_NODE_TYPES.items() for n in names}
    clashes = []
    for category, types_ in catalogue.items():
        for full in types_:
            core = core_type_name(full).lower()
            if core in wp._PYTHON_TYPE_NAMES and (category, core) not in listed:
                clashes.append((category, full))
    assert not clashes, clashes


def test_code_parms_of_listed_types_are_listed(catalogue):
    for category, names in wp.PYTHON_NODE_TYPES.items():
        for full, entry in catalogue[category].items():
            if core_type_name(full).lower() not in names:
                continue
            for parm in _string_parms(entry):
                label = (parm.get("label") or "").lower()
                if any(tag in label for tag in _CODE_LABELS):
                    assert wp.is_code_parm_name(parm["name"]), (category, full, parm["name"])


def test_rop_script_parms_and_language_menus_are_listed(catalogue):
    seen = 0
    for types_ in catalogue.values():
        for entry in types_.values():
            by_name = {p["name"]: p for p in entry.get("parms", [])}
            for name, parm in by_name.items():
                menu = by_name.get("l" + name)
                if menu and "python" in (menu.get("menu_tokens") or []):
                    seen += 1
                    assert wp.is_code_parm_name(name), name
                    assert wp.is_code_parm_name("l" + name), "l" + name
    assert seen > 50


def test_snippet_parms_are_not_code_parms():
    for name in ("snippet", "vexsnippet", "vex_snippet", "snippet1"):
        assert not wp.is_code_parm_name(name), name


# --------------------------------------------------------------------------
# The policy function
# --------------------------------------------------------------------------

def _spellings(name):
    return [name, name.upper(), name.title(), "sidefx::%s" % name,
            "%s::2.0" % name, "studio::%s::1.0" % name, " %s " % name]


_ALL_LISTED = sorted({(c, n) for c, names in wp.PYTHON_NODE_TYPES.items() for n in names})


@pytest.mark.parametrize("mode", _GATED_MODES)
@pytest.mark.parametrize("category,name", _ALL_LISTED)
def test_create_of_each_listed_type_is_refused(monkeypatch, mode, category, name):
    _mode(monkeypatch, mode)
    for spelling in _spellings(name):
        allowed, reason = _allowed("houdini_create_node",
                                   {"parent": "/obj/x", "type": spelling})
        assert not allowed, (mode, spelling)
        if mode in ("standard", "strict"):
            # demo/proposal refuse mutations first, with their own reason, when
            # the gate is removed; here the gate must be what refuses.
            assert reason == wp.PYTHON_NODE_REFUSAL, (mode, spelling, reason)


@pytest.mark.parametrize("spelling", [
    "Python Script", "python_script", "python-script", "lop_pythonscript",
    "solaris_pythonscript", "sop_python", "Lop/pythonscript",
    "pythonscript::9.9", "kinefx::rigpython::1.0", "PYTHON", "top_pythonprocessor",
    "pythonfoo",  # any core name that starts with 'python'
])
def test_alias_spellings_are_refused(spelling):
    assert wp.is_python_node_type(spelling), spelling
    allowed, reason = _allowed("houdini_create_node",
                               {"parent": "/stage", "type": spelling})
    assert not allowed and reason == wp.PYTHON_NODE_REFUSAL


@pytest.mark.parametrize("key", ["type", "node_type", "nodeType"])
def test_type_aliases_of_the_type_key_are_read(key):
    allowed, reason = _allowed("houdini_create_node",
                               {"parent": "/stage", key: "pythonscript"})
    assert not allowed and reason == wp.PYTHON_NODE_REFUSAL


def test_cops_carriers_are_read():
    for name, args in (
            ("cops_create_node", {"parent": "/img/copnet1", "type": "pythonsnippet"}),
            ("cops_create_network", {"initial_nodes": ["blur", "pythonsnippet"]}),
            ("cops_create_copnet", {"starter": "pythonsnippet"})):
        allowed, reason = _allowed(name, args)
        assert not allowed and reason == wp.PYTHON_NODE_REFUSAL, name


def test_build_graph_with_a_pythonscript_node_is_refused():
    args = {"parent": "/stage", "nodes": [
        {"id": "a", "type": "sphere"},
        {"id": "b", "type": "pythonscript"}],
        "connections": [{"from": "a", "to": "b"}]}
    allowed, reason = _allowed("synapse_solaris_build_graph", args)
    assert not allowed and reason == wp.PYTHON_NODE_REFUSAL


def test_build_graph_writing_a_code_parm_is_refused():
    args = {"nodes": [{"id": "a", "type": "null", "parms": {"python": "x"}}]}
    allowed, reason = _allowed("synapse_solaris_build_graph", args)
    assert not allowed and reason == wp.PYTHON_NODE_REFUSAL


def test_build_graph_without_python_is_allowed():
    args = {"parent": "/stage", "nodes": [
        {"id": "a", "type": "sphere"}, {"id": "b", "type": "attribwrangle",
                                        "parms": {"snippet": "@P.y += 1;"}}],
        "connections": [{"from": "a", "to": "b"}]}
    allowed, reason = _allowed("synapse_solaris_build_graph", args)
    assert allowed, reason


def test_propose_graph_with_a_python_node_is_refused():
    """propose_graph is read-only by flag, but its payload is what
    instantiate_graph builds."""
    args = {"proposal": {"nodes": [{"node_id": "a", "node_category": "Sop",
                                    "node_type": "python"}]}}
    allowed, reason = _allowed("synapse_propose_graph", args)
    assert not allowed and reason == wp.PYTHON_NODE_REFUSAL
    args = {"proposal": {"nodes": [{"node_id": "a", "node_category": "Sop",
                                    "node_type": "null",
                                    "parameter_overrides": {"python": "x"}}]}}
    assert not _allowed("synapse_propose_graph", args)[0]


@pytest.mark.parametrize("parm", [
    "python", "Python", "pythoncode", "pythoncode1", "python2", "python_code",
    "script", "prescript", "cooktask", "generate",
    "prerender", "lprerender", "postframe", "callback_move",
    "replaceprefix3", "commandstring"])
def test_set_parm_on_a_code_parm_is_refused_on_any_node(parm):
    allowed, reason = _allowed("houdini_set_parm",
                               {"node": "/obj/geo1/null1", "parm": parm, "value": "x"})
    assert not allowed and reason == wp.PYTHON_NODE_REFUSAL, parm


def test_set_parm_batch_form_and_aliases_are_read():
    allowed, _ = _allowed("houdini_set_parm",
                          {"node": "/stage/p", "parms": {"tx": 1, "python": "x"}})
    assert not allowed
    for key in ("parameter", "param", "attr", "attribute"):
        assert not _allowed("houdini_set_parm",
                            {"node": "/stage/p", key: "python", "value": "x"})[0], key


def test_keyframe_and_render_settings_on_code_parms_are_refused():
    assert not _allowed("houdini_set_keyframe",
                        {"node": "/stage/p", "parm": "python", "value": 1})[0]
    assert not _allowed("houdini_render_settings",
                        {"node": "/out/karma1", "settings": {"lprerender": "python",
                                                             "prerender": "x"}})[0]


def test_nodes_the_tools_build_stay_safe_by_parm_name():
    """spatial_trail, add_explode_control and light_by_role build Python
    nodes with generated code and stay allowed; writing the code parm of
    the node they made is what the name gate refuses."""
    for name, args in (
            ("synapse_spatial_trail", {"node": "/stage/cam1", "camera": "/stage/cam1"}),
            ("synapse_add_explode_control", {"node": "/obj/rig/pack", "travel": 1.0}),
            ("synapse_light_by_role", {"node": "/stage/sub", "subject": "/World/x",
                                       "rule": "key"})):
        assert name in wp._TOOL_INDEX, name
        allowed, reason = _allowed(name, args)
        assert allowed, (name, reason)
    assert not _allowed("houdini_set_parm", {"node": "/stage/trail1",
                                             "parm": "python", "value": "x"})[0]


@pytest.mark.parametrize("value", [
    "`pythonexprs(\"__import__('os').getcwd()\")`",
    "$HIP/`pythonexprf('1')`.bgeo",
    "`run(\"echo hi\")`", "`system('dir')`", "`systemES('dir')`",
    "`execute('opcf /')`", "`evals('1')`", "` RUN ( 'x' ) `"])
def test_a_value_that_runs_code_is_refused(value):
    allowed, reason = _allowed("houdini_set_parm",
                               {"node": "/obj/geo1/file1", "parm": "file", "value": value})
    assert not allowed and reason == wp._CODE_EXPRESSION_REFUSAL, value
    assert not _allowed("houdini_set_parm",
                        {"node": "/obj/geo1/file1", "parms": {"file": value}})[0]
    assert not _allowed("synapse_solaris_build_graph", {"nodes": [
        {"id": "a", "type": "null", "parms": {"label": value}}]})[0]


@pytest.mark.parametrize("value", [
    "$HIP/geo/`chs('../file1/file')`.bgeo", "$HIP/run_01.bgeo",
    "system (not code, no backtick)", "`$F4`", 1.5, [1, 2, 3], "@P.y += 1;"])
def test_plain_and_hscript_values_are_allowed(value):
    allowed, reason = _allowed("houdini_set_parm",
                               {"node": "/obj/geo1/file1", "parm": "file", "value": value})
    assert allowed, (value, reason)


def test_wrangle_create_and_snippet_set_are_allowed():
    for kind in ("attribwrangle", "volumewrangle", "pointwrangle", "attribvop"):
        allowed, reason = _allowed("houdini_create_node",
                                   {"parent": "/obj/geo1", "type": kind})
        assert allowed, (kind, reason)
    allowed, reason = _allowed("houdini_set_parm", {
        "node": "/obj/geo1/attribwrangle1", "parm": "snippet", "value": "@P.y += 1;"})
    assert allowed, reason


def test_unrestricted_mode_is_unchanged(monkeypatch):
    _mode(monkeypatch, "unrestricted")
    for name, args in (
            ("houdini_create_node", {"parent": "/stage", "type": "pythonscript"}),
            ("houdini_set_parm", {"node": "/stage/p", "parm": "python", "value": "x"}),
            ("houdini_set_parm", {"node": "/stage/p", "parm": "f", "value": "`run('x')`"}),
            ("synapse_solaris_build_graph", {"nodes": [{"id": "a", "type": "pythonscript"}]})):
        allowed, reason = _allowed(name, args)
        assert allowed, (name, reason)


@pytest.mark.parametrize("mode", _GATED_MODES)
def test_synapse_batch_is_refused_in_every_gated_mode(monkeypatch, mode):
    _mode(monkeypatch, mode)
    batch = {"commands": [{"type": "create_node",
                           "payload": {"parent": "/stage", "type": "pythonscript"}}]}
    assert not _allowed("synapse_batch", batch)[0]
    assert not _allowed("synapse_instantiate_graph", {"proposal_id": "p1"})[0]


def test_roster_still_lists_create_and_set_parm():
    """The roster and the gateway listing ask without an input: the gate
    must not take create_node and set_parm off them."""
    assert wp.is_tool_advertised_for_worker("houdini_create_node")
    assert wp.is_tool_advertised_for_worker("houdini_set_parm")
    assert wp.is_tool_allowed_for_worker("houdini_create_node")[0]


def test_read_only_tools_are_not_read():
    """A lookup about a Python node is a read, not a create."""
    allowed, reason = _allowed("synapse_knowledge_lookup", {"type": "pythonscript"})
    assert allowed, reason


# --------------------------------------------------------------------------
# Through the worker's real dispatch, direct and via the gateway
# --------------------------------------------------------------------------

@pytest.fixture
def cw():
    touched = ["PySide6", "PySide6.QtCore", "PySide2", "PySide2.QtCore",
               "synapse.panel.claude_worker", "synapse.panel.tool_executor"]
    saved = pkgbootstrap.snapshot_modules(touched)

    def _genuine(modname):
        try:
            mod = importlib.import_module(modname)
        except Exception:
            return False
        return isinstance(getattr(mod, "QThread", None), type)

    if not (_genuine("PySide6.QtCore") or _genuine("PySide2.QtCore")):
        class _StubBase:
            def __init__(self, *a, **kw):
                pass

        class _QtCoreStub(types.ModuleType):
            QThread = _StubBase
            QObject = _StubBase

            @staticmethod
            def Signal(*a, **kw):
                return MagicMock()

            @staticmethod
            def Slot(*a, **kw):
                return lambda fn: fn

            def __getattr__(self, name):  # pragma: no cover - defensive
                return MagicMock()

        qtcore = _QtCoreStub("PySide6.QtCore")
        pyside = types.ModuleType("PySide6")
        pyside.QtCore = qtcore
        sys.modules["PySide6"] = pyside
        sys.modules["PySide6.QtCore"] = qtcore
        sys.modules.pop("synapse.panel.tool_executor", None)
    sys.modules.pop("synapse.panel.claude_worker", None)
    import synapse.panel.claude_worker as module
    try:
        yield module
    finally:
        pkgbootstrap.restore_modules(saved)


class _Harness:
    def __init__(self, cw, monkeypatch):
        self.cw = cw
        self.dispatched = []

        def fake_mcp(name, arguments):
            self.dispatched.append(name)
            return {"ok": True, "tool": name}

        monkeypatch.setattr(cw, "try_mcp_tool_call", fake_mcp)

    def worker(self):
        worker = self.cw.ClaudeWorker(messages=[], enforce_worker_policy=True)
        worker.tool_status = MagicMock()
        worker._request_scope = None
        return worker

    def direct(self, name, args):
        before = len(self.dispatched)
        result = self.worker()._execute_tool_block(
            {"id": "tu_1", "name": name, "input": args})
        return result, self.dispatched[before:]

    def via_gateway(self, name, args):
        before = len(self.dispatched)
        result = self.worker()._execute_tool_block(
            {"id": "tu_1", "name": gw.CALL_TOOL, "input": {"name": name, "args": args}})
        return result, self.dispatched[before:]


@pytest.fixture
def h(cw, monkeypatch):
    return _Harness(cw, monkeypatch)


_REFUSED_CALLS = [
    ("houdini_create_node", {"parent": "/stage", "type": "pythonscript"}),
    ("houdini_create_node", {"parent": "/obj/geo1", "type": "Python"}),
    ("synapse_solaris_build_graph", {"nodes": [{"id": "a", "type": "pythonscript"}]}),
    ("houdini_set_parm", {"node": "/stage/p", "parm": "python", "value": "import os"}),
    ("houdini_set_parm", {"node": "/stage/p", "parm": "file", "value": "`run('x')`"}),
]


@pytest.mark.parametrize("name,args", _REFUSED_CALLS)
def test_dispatch_refuses_direct_and_through_the_gateway(h, name, args):
    result, dispatched = h.direct(name, args)
    assert result["is_error"] is True and dispatched == []
    assert "that runs code" in result["content"] or "runs code" in result["content"]
    result, dispatched = h.via_gateway(name, args)
    assert result["is_error"] is True and dispatched == [], dispatched
    assert "runs code" in result["content"]
    # args sent as a JSON string, as a small model does
    result, dispatched = h.via_gateway(name, json.dumps(args))
    assert result["is_error"] is True and dispatched == [], dispatched


def test_dispatch_allows_a_wrangle_direct_and_through_the_gateway(h):
    for name, args in (
            ("houdini_create_node", {"parent": "/obj/geo1", "type": "attribwrangle"}),
            ("houdini_set_parm", {"node": "/obj/geo1/attribwrangle1",
                                  "parm": "snippet", "value": "@P.y += 1;"})):
        result, dispatched = h.direct(name, args)
        assert result.get("is_error") is not True and dispatched == [name], result
        result, dispatched = h.via_gateway(name, args)
        assert result.get("is_error") is not True and dispatched == [name], result


# --------------------------------------------------------------------------
# Shell commands: the same ruling by another language
# --------------------------------------------------------------------------

def test_every_shell_type_is_in_its_catalogue_and_clashes_with_nothing(catalogue):
    for category, names in wp.SHELL_NODE_TYPES.items():
        cores = {core_type_name(full).lower() for full in catalogue[category]}
        for name in names:
            assert name in cores, (category, name)
    listed = {(c, n) for c, names in wp.SHELL_NODE_TYPES.items() for n in names}
    clashes = [(c, full) for c, types_ in catalogue.items() for full in types_
               if core_type_name(full).lower() in wp._SHELL_TYPE_NAMES
               and (c, core_type_name(full).lower()) not in listed]
    assert not clashes, clashes


def test_every_shell_parm_is_a_catalogue_parm(catalogue):
    names = {p["name"] for types_ in catalogue.values()
             for entry in types_.values() for p in entry.get("parms", [])}
    for parm in wp.SHELL_COMMAND_PARMS:
        assert parm in names, parm


# String parms whose name or label sounds like code and that run nothing.
_NOT_CODE = {
    "custombutton",                       # which button a ROP Fetch presses
    "cvexscript", "vexscript",            # VEX, like 'snippet'
    "deadline_cmdenvname#", "deadline_cmdenvvalue#", "deadline_cmdenvunset",
    "executablecache",                    # a cache folder
    "node_to_render", "node_to_render_store",
    "rigscriptpath",                      # APEX Script, compiled to a graph
    "scriptlang#", "shop_materialpath_shell",
    "unitversionargs#",                   # version numbers for a shot's units
}
_SOUNDS_LIKE_CODE = re.compile(
    r"(?<!de)script(?!i)|command|cmd(?!epth)|shell|python|callback|execut|"
    r"arguments|args$|(?:pre|post)[-_ ]?(?:render|frame|write)", re.I)


def test_every_code_sounding_string_parm_is_refused_or_reviewed(catalogue):
    """A build that adds a script parm fails here until someone has looked at it."""
    open_parms = {}
    for category, types_ in catalogue.items():
        for full, entry in types_.items():
            for parm in entry.get("parms", []):
                name, label = parm["name"], parm.get("label") or ""
                if (parm.get("type") == "String" and name not in _NOT_CODE
                        and (_SOUNDS_LIKE_CODE.search(name) or _SOUNDS_LIKE_CODE.search(label))
                        and not wp.is_code_parm_name(name) and not wp.is_shell_parm_name(name)):
                    open_parms.setdefault(name, category + "/" + full)
    assert not open_parms, open_parms


@pytest.mark.parametrize("mode", _GATED_MODES)
def test_unix_sop_and_shell_rop_are_refused(monkeypatch, mode):
    _mode(monkeypatch, mode)
    for spelling in ("unix", "Unix", "sop_unix", "shell", "shell::1.0"):
        allowed, reason = _allowed("houdini_create_node",
                                   {"parent": "/obj/geo1", "type": spelling})
        assert not allowed, (mode, spelling)
        if mode in ("standard", "strict"):
            assert reason == wp.SHELL_NODE_REFUSAL, (mode, spelling, reason)


@pytest.mark.parametrize("parm", ["cmd", "rendercommand", "pdg_command",
                                  "soho_pipecmd", "execute", "lua"])
def test_shell_command_parms_are_refused(parm):
    allowed, reason = _allowed("houdini_set_parm",
                               {"node": "/stage/usdrender_rop1", "parm": parm, "value": "x"})
    assert not allowed and reason == wp.SHELL_NODE_REFUSAL, parm
    assert not _allowed("synapse_solaris_build_graph", {"nodes": [
        {"id": "a", "type": "usdrender_rop", "parms": {parm: "x"}}]})[0]


def test_shell_gate_holds_through_dispatch_and_gateway(h):
    args = {"parent": "/obj/geo1", "type": "unix"}
    for result, dispatched in (h.direct("houdini_create_node", args),
                               h.via_gateway("houdini_create_node", args)):
        assert result["is_error"] is True and dispatched == []
        assert "shell commands" in result["content"]


def test_unrestricted_allows_shell(monkeypatch):
    _mode(monkeypatch, "unrestricted")
    assert _allowed("houdini_create_node", {"parent": "/obj/geo1", "type": "unix"})[0]


# --------------------------------------------------------------------------
# Parm names given as paths, and code-running strings in any argument
# --------------------------------------------------------------------------

@pytest.mark.parametrize("parm", ["light_links/python", "./py1/python",
                                  "sub/net/py1/pythoncode2", "rop1/prerender"])
def test_a_parm_named_by_relative_path_is_refused(parm):
    """hou.Node.parm() resolves 'child/parm' (hython 22.0.400): a parm path
    from the parent must not slip past the name gate."""
    allowed, reason = _allowed("houdini_set_parm",
                               {"node": "/stage", "parm": parm, "value": "x"})
    assert not allowed and reason == wp.PYTHON_NODE_REFUSAL, parm
    assert not _allowed("houdini_set_parm", {"node": "/stage", "parms": {parm: "x"}})[0]


@pytest.mark.parametrize("name,args", [
    ("houdini_reference_usd", {"file": "$HIP/`system('calc')`.usd", "prim_path": "/World/a"}),
    ("houdini_create_textured_material", {"name": "m", "diffuse_map": "`run('x')`"}),
    ("houdini_assign_material", {"node": "/stage/a", "material_path": "/materials/m",
                                 "prim_pattern": "`pythonexprs('1')`"}),
])
def test_a_code_string_in_any_argument_is_refused(name, args):
    assert name in wp._TOOL_INDEX, name
    allowed, reason = _allowed(name, args)
    assert not allowed and reason == wp._CODE_EXPRESSION_REFUSAL, (name, reason)


def test_plain_strings_in_other_arguments_are_allowed():
    allowed, reason = _allowed("houdini_reference_usd",
                               {"file": "$HIP/usd/`$F4`_asset.usd", "prim_path": "/World/a"})
    assert allowed, reason


def test_memory_text_may_quote_an_expression():
    allowed, reason = _allowed("synapse_add_memory",
                               {"content": "never use `system('x')` in a parm"})
    assert allowed, reason


def test_code_string_in_another_argument_holds_through_the_gateway(h):
    args = {"file": "`system('calc')`", "prim_path": "/World/a"}
    for result, dispatched in (h.direct("houdini_reference_usd", args),
                               h.via_gateway("houdini_reference_usd", args)):
        assert result["is_error"] is True and dispatched == []
