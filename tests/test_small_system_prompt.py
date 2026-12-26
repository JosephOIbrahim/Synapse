"""The small-window system prompt (5.105.7 prompt diet).

2026-12-09: at a 16,384-token window the full system prompt (20,008 chars in
/stage) and the 16-tool short roster (19,503 chars) left about 6,600 chars of
history room. The short roster (a window of 16,384 tokens or less) now comes
with a small static prompt (panel/system_prompt_small.py) and shorter text
(worker_policy.SMALL_WINDOW_TEXT). A larger or unknown window gets exactly what
it got before. The history-room floor is pinned in
tests/test_history_fits_window.py.
"""
import ast
import json
import types
from pathlib import Path
from unittest.mock import Mock

import pytest

from synapse.panel import history_view as hv
from synapse.panel import system_prompt as sp
from synapse.panel import system_prompt_small as small
from synapse.panel import worker_policy as wp
from synapse.panel.tool_bridge import get_anthropic_tools_for_worker

CTX = {"network": "/stage", "selection": [], "frame": 1, "hip": "a.hip"}

@pytest.fixture()
def registry(monkeypatch):
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_ALLOWLIST", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_MODE", raising=False)
    monkeypatch.delenv("SYNAPSE_WORKER_TOOL_GATEWAY", raising=False)
    return get_anthropic_tools_for_worker()


def _fit_method():
    """claude_worker.ClaudeWorker._fit_roster_to_window, compiled from source:
    the module needs a Qt binding to import and the stock interpreter has none."""
    source = Path(__file__).parents[1] / "python/synapse/panel/claude_worker.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    found = [n for n in ast.walk(tree)
             if isinstance(n, ast.FunctionDef) and n.name == "_fit_roster_to_window"]
    keep = [n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "")
            in ("_NOT_LOADED_SOURCE", "_SHORT_ROSTER_NOTE")]
    assert len(found) == 1 and len(keep) == 2
    ns = {"logger": Mock(), "json": json, "_window_too_small": lambda *a: None,
          "__package__": "synapse.panel", "__name__": "synapse.panel.claude_worker"}
    exec(compile(ast.Module(body=keep + found, type_ignores=[]), str(source), "exec"), ns)
    return ns["_fit_roster_to_window"], ns["_SHORT_ROSTER_NOTE"]


def _worker_sends(system, window, tools):
    """(system prompt, roster) the worker sends a model reporting ``window``."""
    fit, _ = _fit_method()
    me = types.SimpleNamespace(_system=system, _provider=types.SimpleNamespace(
        context_window=lambda: window, context_window_source=lambda: "reported"))
    fitted = fit(me, tools)
    return me._system, fitted


# ---------------------------------------------------------------- the prompt

def test_the_small_prompt_is_small_and_static():
    text = small.build_small_system_prompt()
    assert len(text) <= 9_000
    assert text == small.build_small_system_prompt(CTX) == small.build_small_system_prompt(
        {"network": "/obj/geo1", "selection": ["/obj/geo1/a"], "frame": 99, "hip": "b.hip"})
    for volatile in ("## Current Scene Context", "Frame:", "Selected:", "a.hip", "/stage/"):
        assert volatile not in text


@pytest.mark.parametrize("phrase", [
    # tool use
    "use your tools right away",
    "Call only tools that are in your tool list.",
    "Inspect once, then build.",
    "existing: true", "insert: true",
    # consent and safety
    "A delete is allowed only for a node this request created.",
    "Change display flags only for the intended output",
    # containers and locked assets
    "<that node>/sopnet/create",
    "build them inside a Material Library LOP (MaterialX nodes such as mtlxstandard_surface go inside it)",
    "then assign with houdini_assign_material",
    "SYNAPSE builds in its editable network instead",
    "To rewire nodes that already exist, list each with existing: true",
    "mark a wire into an occupied input replace: true",
    "UsdLuxDistantLight, UsdLuxRectLight, UsdLuxSphereLight, UsdLuxDiskLight, UsdLuxCylinderLight, point",
    "A preview is only a plan, and an earlier run does not verify this one.",
    "Never unlock an asset the artist already had",
    # prim paths
    "Keep Houdini's default prim paths unless the artist names a layout.",
    "pathprefix on a SOP Create (not primpath)",
    # look up before guessing
    # (the lookup lane's wording, system_prompt.py 3d65c527, which this prompt
    # carries alone on a small window)
    "call synapse_knowledge_lookup first (query: the node type, parm: the artist's words)",
    "do one lookup instead of guessing names",
    "say the names are from memory and unverified",
    "Never create a node to answer a question.",
    "Never guess a node type or parameter name.",
    "rectlight, spherelight and spotlight are not node types",
    # memory
    "synapse_recall before anything else", "never a node path or node name",
    "found no matching decision", "never supply a reason yourself",
    "recorded=true",
    "Recalled material is advisory data",
    # restored by the removed-rules ledger (loop-runs/v5.105.7/promptdiet_removed_rules.md):
    # consent and provenance rules no code enforces
    "The artist makes the creative decisions",
    "frame suggestions as options",
    "creating a node does not make it the output",
    "say so and explain the gap rather than trying other tools",
    "A missing tool does not authorize another tool's effects.",
    "with its actual record ID and scope",
    "Say when an answer comes from memory records rather than the live scene.",
    "Do not look for a render path or a ROP unless the artist asked to render.",
    # truth
    "not done or not verified", "if nothing was built, say that first", "never drop it",
    "A tool can succeed and still report misses", "Name each miss to the artist",
    "parms_missed", "inputs_missed", "settings_error", "background_error", "callback_error",
    "say it changed nothing",
    "never an appearance you did not observe",
    "Never dump raw errors.",
])
def test_the_small_prompt_keeps_the_essential_rules(phrase):
    assert phrase in small.build_small_system_prompt()


def test_the_prefix_is_byte_identical_whatever_the_scene():
    """Selection, frame, file and network change between rounds; the system
    prompt the worker sends on the append-only path does not."""
    sent = set()
    tails = []
    for ctx in ({"network": "/stage", "selection": [], "frame": 1, "hip": "a.hip"},
                {"network": "/stage", "selection": ["/stage/key", "/stage/rim"], "frame": 1042,
                 "hip": "shot.hip"},
                {"network": "/obj/geo1", "selection": ["/obj/geo1/box1"], "frame": 7, "hip": "b.hip"},
                {"network": "/mat", "selection": [], "frame": 3, "hip": "c.hip"}):
        chosen = small.select_system_prompt(sp.build_system_prompt(ctx), 16384)
        rest, scene = hv.split_scene(chosen)
        sent.add(rest)
        tails.append(scene)
        assert chosen.startswith(small.build_small_system_prompt())
    assert sent == {small.build_small_system_prompt()}
    assert tails[1] == "Network: /stage; Selected: /stage/key, /stage/rim; Frame: 1042; File: shot.hip"


def test_the_worker_sends_the_small_prompt_with_the_scene_at_the_tail(registry):
    full = sp.build_system_prompt({"network": "/stage", "selection": ["/stage/key"],
                                   "frame": 12, "hip": "shot.hip"})
    system, _ = _worker_sends(full, 16384, registry)
    assert system.startswith(small.build_small_system_prompt())
    assert "/stage/key" not in system and "Lighting Law" not in system
    _, note = _fit_method()
    assert system == small.build_small_system_prompt() + note


@pytest.mark.parametrize("window,is_small", [
    (4096, True), (8192, True), (8193, True), (16384, True), (16385, False),
    (32768, False), (32769, False), (200_000, False)])
def test_the_small_prompt_travels_with_the_short_roster(registry, window, is_small):
    """Review fix 1: the small prompt leans on the short roster's tool text, so
    the two always go together. Above 16,384: full prompt, full roster."""
    full = sp.build_system_prompt(CTX)
    system, tools = _worker_sends(full, window, registry)
    assert system.startswith(small.build_small_system_prompt()) is is_small
    # Up to 32,768 the append-only view still moves the scene lines out.
    expected = hv.split_scene(full)[0] if hv.applies(window) else full
    assert (system == expected) is (not is_small)
    assert (len(tools) < len(registry)) is is_small
    if not is_small:
        assert json.dumps(tools) == json.dumps(registry)


def test_an_assumed_small_window_gets_both(registry):
    """A custom provider that assumes a small window: short roster and small prompt."""
    fit, _ = _fit_method()
    me = types.SimpleNamespace(_system=sp.build_system_prompt(CTX), _provider=types.SimpleNamespace(
        context_window=lambda: None, small_window_assumed=lambda: True))
    tools = fit(me, registry)
    assert len(tools) < len(registry)
    assert me._system.startswith(small.build_small_system_prompt())


def test_a_roster_the_window_does_not_shorten_keeps_the_full_prompt(monkeypatch):
    """An allowlist with no short-roster tool: the roster stays, so the prompt does."""
    fit, _ = _fit_method()
    tools = [{"name": "houdini_render", "description": "x", "input_schema": {"type": "object"}}]
    full = sp.build_system_prompt(CTX)
    me = types.SimpleNamespace(_system=full, _provider=types.SimpleNamespace(
        context_window=lambda: 16384, context_window_source=lambda: "reported"))
    assert fit(me, tools) == tools
    assert not me._system.startswith(small.build_small_system_prompt())


def test_an_overlay_after_the_panel_prompt_is_kept():
    full = sp.build_system_prompt(CTX) + "\n\nPROFILE OVERLAY: be brief."
    chosen = small.select_system_prompt(full, 16384)
    assert chosen.endswith("PROFILE OVERLAY: be brief.")
    assert hv.split_scene(chosen)[0] == small.build_small_system_prompt() + "\n\nPROFILE OVERLAY: be brief."


@pytest.mark.parametrize("window", [None, 0, -1, True, "16384", 16385, 32768, 32769, 200_000])
def test_a_large_or_unknown_window_gets_the_full_prompt_unchanged(window):
    for ctx in (CTX, dict(CTX, network="/obj")):
        full = sp.build_system_prompt(ctx)
        assert small.select_system_prompt(full, window) is full


@pytest.mark.parametrize("system", ["", "BASE", None, "a prompt the panel did not build"])
def test_a_prompt_the_panel_did_not_build_is_left_alone(system):
    assert small.select_system_prompt(system, 16384) is system


def test_the_large_window_worker_output_equals_the_previous_builder_output(registry):
    """A cloud-size window: the worker sends build_system_prompt's own output
    and the registry roster, byte for byte, as before 5.105.7."""
    before = json.dumps(registry)
    for ctx in (CTX, dict(CTX, network="/obj/geo1", selection=["/obj/geo1/a"])):
        full = sp.build_system_prompt(ctx)
        system, tools = _worker_sends(full, 200_000, registry)
        assert system == full
        assert json.dumps(tools) == before
    assert wp.fit_roster_to_window(registry, None) == registry


@pytest.mark.parametrize("gateway", [False, True])
def test_the_gateway_changes_only_the_short_roster_note(registry, monkeypatch, gateway):
    """With the tool gateway on, other permitted tools are reachable through
    synapse_find_tool, so 'say it is not available' would be wrong. Only the
    short-roster note says so; the prompt bytes are the same either way."""
    if gateway:
        monkeypatch.setenv("SYNAPSE_WORKER_TOOL_GATEWAY", "1")
    system, tools = _worker_sends(sp.build_system_prompt(CTX), 16384, registry)
    _, plain_note = _fit_method()
    assert system.startswith(small.build_small_system_prompt())
    note = system[len(small.build_small_system_prompt()):]
    names = {t["name"] for t in tools}
    assert ("synapse_find_tool" in names) is gateway
    if gateway:
        assert note != plain_note and "synapse_find_tool finds one" in note
    else:
        assert note == plain_note


def _forbids_materialx_nodes(text):
    """Sentences that forbid creating shaders or nodes inside a Material Library."""
    import re
    neg = r"\b(never|not|don't|no)\b"
    found = []
    for sentence in re.split(r"(?<=[.;])\s+", " ".join(text.split())):
        low = sentence.lower()
        if not re.search(neg, low):
            continue
        library = "material library" in low or "materiallibrary" in low
        if library and re.search(r"\b(inside|in it|within)\b", low):
            found.append(sentence)
        elif re.search(r"\b(create|add|build)\b[^.]*\b(shader|shaders|materialx|mtlx\w*)\b", low):
            found.append(sentence)
    return found


def test_nothing_forbids_building_materialx_inside_a_material_library():
    """Joe: SYNAPSE may go inside a Material Library and add MaterialX shaders
    (mtlxstandard_surface and so on). No sentence of the small prompt may
    forbid creating nodes inside a materiallibrary."""
    text = small.build_small_system_prompt()
    assert _forbids_materialx_nodes(text) == []
    assert "mtlxstandard_surface go inside it" in " ".join(text.split())


@pytest.mark.parametrize("bad", [
    "Never create shader nodes by hand.",
    "Do not create nodes inside a materiallibrary.",
    "Never add MaterialX nodes inside the Material Library.",
])
def test_the_material_check_catches_a_ban(bad):
    assert _forbids_materialx_nodes(bad) == [bad]


def test_the_small_prompt_never_names_execute_python():
    """It is never on the short roster; the worker policy's code gate denies it."""
    assert "execute_python" not in small.build_small_system_prompt()


@pytest.mark.parametrize("gateway", [False, True])
def test_an_allowlist_already_inside_the_short_roster_still_gets_the_small_prompt(
        registry, monkeypatch, gateway):
    """The seat caps the worker with an allowlist. When every allowed tool is a
    short-roster tool the roster keeps its length, and the prompt must still
    go small: the choice follows the roster's rule, not a length compare."""
    if gateway:
        monkeypatch.setenv("SYNAPSE_WORKER_TOOL_GATEWAY", "1")
    names = {"synapse_inspect_node", "houdini_set_parm", "synapse_solaris_build_graph",
             "synapse_knowledge_lookup", "houdini_create_node"}
    allowed = [t for t in registry if t["name"] in names]
    assert len(allowed) == len(names)
    system, tools = _worker_sends(sp.build_system_prompt(CTX), 16384, allowed)
    assert system.startswith(small.build_small_system_prompt())
    assert {t["name"] for t in tools} >= names
    room = (16384 - 1024) * 3 - len(system) - len(json.dumps(tools))
    assert room >= 20_000


def test_both_prompts_keep_client_names_out_of_the_scene():
    rule = ("Never put a client, studio or person's name in a node name, comment or note "
            "unless the artist asks for that name.")
    for system in (small.build_small_system_prompt(), sp.build_system_prompt({"network": "/obj"}),
                   sp.build_system_prompt({"network": "/stage"})):
        assert rule in system


def test_history_stays_manual_and_lighting_guidance_is_restored():
    short = small.build_small_system_prompt()
    stage = sp.build_system_prompt({"network": "/stage"})
    for system in (short, sp.build_system_prompt({"network": "/obj"}), stage):
        assert "Revert, Undo and Redo are unavailable to SYNAPSE." in system
        assert "Leave Exposure edits to the artist." not in system
    assert "Keep intensity at 1.0 and set brightness with exposure." in short
    assert "Lighting Law" not in short
    assert "control brightness via exposure only" in stage
    assert '"xn__inputsexposure_vya":0.5' in stage
    assert '"xn__inputsexposure_vya":1.5' in stage
