"""The picture check by prompt, and the look around changes that no model made."""
from types import SimpleNamespace

import pytest

from synapse.panel import look
from synapse.prompts import reader, seen
from synapse.prompts.world import World
from synapse.sight.contract import SightNote
from test_prompt_panel import panel  # noqa: F401 -- fixture

EXE = r"C:\Tools\cv env\python.exe"


@pytest.mark.parametrize("line,action,values", [
    ("turn on sight", seen.ON, {}),
    ("please switch the picture check on", seen.ON, {}),
    ("Turn on the picture check with " + EXE, seen.ON, {"python": EXE}),
    ('enable sight using "%s".' % EXE, seen.ON, {"python": EXE}),
    ("turn off sight", seen.OFF, {}),
    ("is sight on?", seen.STATUS, {}),
    ("what changed in the picture?", seen.LAST, {}),
    ("what did that change in the viewport", seen.LAST, {}),
    ("show me the before and after", seen.LAST, {}),
])
def test_a_line_that_means_it(line, action, values):
    got = reader.read(line, World())
    assert (got.action, dict(got.values)) == (action, values) and reader.might(line)
    assert (got.route == reader.ASK) is bool(values)      # it starts a program, so it asks


@pytest.mark.parametrize("line", [
    "turn on the light in the picture", "what changed in the picture since the lens moved?",
    "make the picture brighter", "turn off the viewport light", "sight", "keep the chair in sight",
    "why does the image look different?", "turn on sight and render", "what would change in the view if I add a rim?",
])
def test_a_line_that_does_not(line):
    assert reader.read(line, World()).action not in (seen.ON, seen.OFF, seen.STATUS, seen.LAST)


@pytest.fixture
def sight(monkeypatch):
    from synapse.sight import settings, turn
    seen_calls = []

    class Fake:
        def __init__(self):
            self.open = False

        def before(self):
            self.open = True
            seen_calls.append("before")

        def closing(self, cancelled=False, **where):
            if not self.open:
                return None
            self.open = False
            seen_calls.append("cancelled" if cancelled else {k: v for k, v in where.items() if v})
            return None if cancelled else SightNote("changed", ("brighter on /World/chair",))
    monkeypatch.setattr(turn, "TurnSight", Fake)
    monkeypatch.setattr(settings, "turn_on", lambda python="": seen_calls.append(("on", python)) or {"says": "Sight is on."})
    return seen_calls


def inline(p):
    p._spatial_launch = p._recipe_launch = lambda work: work()
    p._spatial_run_on_main = p._recipe_run_on_main = lambda fn: fn()


def test_a_named_python_is_started_only_after_a_yes(panel, sight):  # noqa: F811
    inline(panel)
    panel._send("turn on sight with " + EXE)
    assert sight == [] and EXE in panel.said[-1]
    panel._send("yes")
    assert sight == [("on", EXE)] and panel.said[-1] == "Sight is on."


def test_a_repair_says_what_it_did_to_the_picture(panel, sight, monkeypatch):  # noqa: F811
    from synapse.panel import prompt_drive
    inline(panel)
    kept = []
    monkeypatch.setattr(panel, "_show_turn_receipt", lambda *a: None)
    monkeypatch.setattr(panel, "_spatial_remember", lambda text, ask=None, line="": kept.append((text, line)))
    panel._repair_call = lambda node: ({"fault": "read as sRGB", "repair_note": "Set to Raw."}, None)
    prompt_drive.repair(panel, "/stage/mat/tex", "fix it")
    assert sight == ["before", {"changed": ["/stage/mat/tex"]}]
    assert "### In the picture\n- brighter on" in panel.said[-1]
    text, line = kept[0]
    assert "In the picture" not in text and "### In the picture" in line    # stored, not given to a model


def test_a_failed_or_raised_change_is_not_looked_at(sight):
    assert look.around(lambda: (None, "locked"), lambda r: {"changed": ["/a"]}) == (None, "locked", "")
    with pytest.raises(RuntimeError):
        look.around(lambda: (_ for _ in ()).throw(RuntimeError("x")), lambda r: {})
    assert sight == ["before", "cancelled"] * 2


def test_a_build_names_what_it_made(sight):
    made = {"receipt": {"outcome": "built", "made": ("/stage/cam",),
                        "changes": ({"kind": "added", "path": "/stage/cam"}, {"kind": "parm", "path": "/stage/out"})}}
    assert look.built(made) == {"added": ["/stage/cam"], "removed": [], "changed": ["/stage/out"]}
    assert look.built({"receipt": {"outcome": "refused"}}) is None and look.built(None) is None
    assert look.paths([SimpleNamespace(kind="removed", path="/x")])["removed"] == ["/x"]
