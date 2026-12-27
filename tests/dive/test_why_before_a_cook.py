"""A "why" answer on a scene that has not cooked: the likely reason first, and the cook that settles it named."""
import pytest

pytest.importorskip("pxr")

from synapse.dive import facts
from synapse.dive.facts import Budget
from synapse.dive.why import MAY_BE, why
from synapse.panel import dive_words
from tests.dive.why_help import ask_why
from tests.panel import dive_scenes as S

COLOR = "xn__inputscolor_vya"
EXPOSURE_ON = "xn__inputsexposure_control_wcb"


def lead(answer):
    return next((n[len(MAY_BE):] for n in answer.notes if n.startswith(MAY_BE)), "")


def after_a_yes(s, source, output=None):
    return why(source, output=output, hou=s.hou, budget=Budget(cook=True, seconds=60))


def lights(monkeypatch, *later):
    """A key light with exposure 9, and ``later`` nodes: (type, name, settings)."""
    s = S.scene(monkeypatch)
    last = S.light(s, "key", **{S.EXPOSURE: 9.0})
    for kind, name, values in later:
        last = s.node("/stage", kind, name, last, **values)
    s.display(s.node("/stage", "null", "OUT", last))
    s.reset_counts()
    return s


def test_a_later_light_edit_is_the_likely_reason_and_the_cook_proves_it(monkeypatch):
    s = lights(monkeypatch, ("light", "fix", {"primpath": "/lights/key", S.EXPOSURE: 5.5}))
    answer = ask_why(s, "/stage/key/" + S.EXPOSURE)
    assert answer.state == facts.NEEDS_COOK and not answer.found and not s.cooks
    assert "/stage/fix comes later and sets Exposure on /lights/key to 5.5" in lead(answer) and answer.would_cook[0] == "/stage/OUT"
    view = dive_words.why(answer)
    assert view.headline.startswith("fix comes later") and "isn't confirmed" in view.more and "both nodes" in view.more and "fix" in view.move.text
    sure = after_a_yes(s, "/stage/key/" + S.EXPOSURE)
    assert sure.state == facts.PROVEN and "/stage/fix" in sure.found[0].says and not sure.would_cook and s.cooks


@pytest.mark.parametrize("later", [
    ("light", "fix", {"primpath": "/lights/key", S.EXPOSURE: 5.5, EXPOSURE_ON: "none"}),        # leaves it alone
    ("light", "other", {"primpath": "/lights/fill", S.EXPOSURE: 5.5}),
    ("light", "same", {"primpath": "/lights/key", S.EXPOSURE: 9.0}),
    ("configureprimitive", "conf", {"primpattern": "/lights/fill", "setvisibility": 1, "visibility": "invisible"}),
    ("configureprimitive", "conf", {"primpattern": "/lights/key", "setvisibility": 0, "visibility": "invisible"}),
    ("prune", "cut", {"primpattern1": "/lights/key", "enable1": 0}),
])
def test_a_later_node_that_leaves_it_alone_is_not_named(monkeypatch, later):
    s = lights(monkeypatch, later)
    answer = ask_why(s, "/stage/key/" + S.EXPOSURE)
    assert answer.state == facts.NEEDS_COOK and lead(answer) == "" and answer.would_cook
    assert dive_words.why(answer).headline == "This can't be told before Houdini cooks."


@pytest.mark.parametrize("later, says", [
    (("prune", "cut", {"primpattern1": "/lights/key"}), "/stage/cut comes later and hides /lights/key"),
    (("prune", "cut", {"primpattern1": "/lights", "method": "deactivate"}), "/stage/cut comes later and switches /lights/key off"),
    (("configureprimitive", "conf", {"primpattern": "/lights/*", "setvisibility": 1, "visibility": "invisible"}), "/stage/conf comes later and hides"),
    (("configureprimitive", "conf", {"primpattern": "/lights/key", "setactivation": 1, "activation": 0}), "/stage/conf comes later and switches"),
])
def test_a_later_node_that_takes_the_light_away_is_likely(monkeypatch, later, says):
    answer = ask_why(lights(monkeypatch, later), "/stage/key/" + S.EXPOSURE)
    assert lead(answer).startswith(says) and answer.state == facts.NEEDS_COOK


def test_a_bypassed_later_edit_is_not_named(monkeypatch):
    s = lights(monkeypatch, ("light", "fix", {"primpath": "/lights/key", S.EXPOSURE: 5.5}))
    with s.building():
        s.hou.node("/stage/fix").bypass(True)
    assert lead(ask_why(s, "/stage/key")) == ""


def test_the_whole_light_asked_about_names_the_setting(monkeypatch):
    s = lights(monkeypatch, ("light", "fix", {"primpath": "/lights/key", S.EXPOSURE: 5.5}))
    assert "Exposure" in lead(ask_why(s, "/stage/key"))


def colors(monkeypatch, *between, second="color", **values):
    s = S.scene(monkeypatch)
    g = s.geo("m")
    last = s.node(g, "color", "tint", s.node(g, "box", "body"), color=(1.0, 0.0, 0.0))
    for kind, name, more in between:
        last = s.node(g, kind, name, last, **more)
    if second == "color":
        last = s.node(g, "color", "base", last, **values)
    else:
        last = s.wrangle(g, "base", last, snippet=second, run=lambda geo, _c: geo.set("point", "Cd", geo.get("point", "Cd") * 0))
    s.display(last)
    s.reset_counts()
    return s


def test_a_later_color_is_likely_and_then_proven(monkeypatch):
    s = colors(monkeypatch)
    answer = ask_why(s, "/obj/m/tint")
    assert lead(answer).startswith("/obj/m/base comes later and sets every value of Cd") and not s.cooks
    sure = after_a_yes(s, "/obj/m/tint")
    assert sure.state == facts.PROVEN and "/obj/m/base" in sure.found[0].says


def test_a_later_wrangle_that_sets_the_color_is_likely(monkeypatch):
    assert "/obj/m/base" in lead(ask_why(colors(monkeypatch, second="@Cd = {0, 0, 0};"), "/obj/m/tint"))


@pytest.mark.parametrize("between, second, values", [
    ((), "color", {"group": "top"}), ((), "@Cd *= 0.5;", {}), ((), "color", {"class": "primitive"}),
    ((("attribpromote", "keep", {"inname": "Cd", "outname": "old", "deletein": 0}),), "color", {}),
])
def test_where_some_of_it_may_live_on_nothing_is_named(monkeypatch, between, second, values):
    assert lead(ask_why(colors(monkeypatch, *between, second=second, **values), "/obj/m/tint")) == ""


def test_a_cook_that_fails_is_the_reason_given(monkeypatch):
    s = colors(monkeypatch)
    s.set_error(s.hou.node("/obj/m/base"), "bad things")
    answer = after_a_yes(s, "/obj/m/tint")
    assert answer.state != facts.NEEDS_COOK and "could not be cooked" in lead(answer) + dive_words.why(answer).headline


INTENSITY = "xn__inputsintensity_i0a"


def edit(name, only, **values):
    """A light node that edits what comes in, and writes nothing but ``only``."""
    return ("light", name, {"createprims": "off", **values, **{c: "none" for c in (
        "xn__inputsintensity_control_jeb", EXPOSURE_ON, "xn__inputscolor_control_06a") if c != only}})


@pytest.mark.parametrize("pattern, path, named", [("/lights/*", "/lights/other", True), ("/lights/fill", "/lights/key", False)])
def test_a_light_that_edits_goes_by_its_pattern_and_not_its_path(monkeypatch, pattern, path, named):
    s = lights(monkeypatch, edit("fix", EXPOSURE_ON, primpath=path, primpattern=pattern, **{S.EXPOSURE: 2.0}))
    assert lead(ask_why(s, "/stage/key/" + S.EXPOSURE)).startswith("/stage/fix comes later and sets Exposure") is named and not s.cooks
    sure = after_a_yes(s, "/stage/key/" + S.EXPOSURE)
    assert ("/stage/fix" in " ".join(f.says for f in sure.found)) is named


def test_a_light_without_intensity_is_its_own_reason(monkeypatch):
    s = lights(monkeypatch)
    s.set(s.hou.node("/stage/key"), **{INTENSITY: 0})
    assert "intensity on /stage/key is 0" in lead(ask_why(s, "/stage/key/" + S.EXPOSURE)) and not s.cooks
    assert after_a_yes(s, "/stage/key/" + S.EXPOSURE).state == facts.PROVEN
    assert lead(ask_why(lights(monkeypatch), "/stage/key/" + S.EXPOSURE)) == ""


@pytest.mark.parametrize("code, says", [
    ("@P.y = 0;", "sets P.y anew"), ("float a = 1;\nv@P = set(@ptnum, 0, 0);", "sets P anew"),
    ("@P.y *= 2;", ""), ("if (@ptnum > 3) @P.y = 0;", "sets P.y anew"), ("if (@ptnum > 3) { @P.y = 0; }", ""), ("@P.y = @P.y * 2;", ""), ("// @P.y = 0;", ""), ("removepoint(0, @ptnum);", ""), ("@Cd = 0;", "")])
def test_later_code_that_sets_what_the_node_moves(monkeypatch, code, says):
    s = S.scene(monkeypatch)
    g = s.geo("m")
    s.display(s.wrangle(g, "flat", s.node(g, "xform", "lift", s.node(g, "box", "body"), ty=2.0), snippet=code))
    s.reset_counts()
    said = lead(ask_why(s, "/obj/m/lift"))
    if "if (" in code and says:
        assert said == ""                           # it runs for some of the points only
    else:
        assert says in said and bool(said) is bool(says)
    assert not s.cooks


def test_later_code_that_removes_what_a_scatter_makes(monkeypatch):
    s = S.scene(monkeypatch)
    g = s.geo("m")
    s.display(s.wrangle(g, "thin", s.node(g, "scatter", "dots", s.node(g, "box", "body"), npts=20), snippet="if (@ptnum > 9) removepoint(0, @ptnum);"))
    said = lead(ask_why(s, "/obj/m/dots"))
    assert "/obj/m/thin comes later and removes points" in said and "can undo" in said
