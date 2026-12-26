"""Made-up scenes the dive tests and the pictures share, on the stand-in Houdini of tests/dive."""
import sys
from pathlib import Path

DIVE = Path(__file__).resolve().parents[1] / "dive"
if str(DIVE) not in sys.path:
    sys.path.insert(0, str(DIVE))

EXPOSURE, INTENSITY_ON = "xn__inputsexposure_vya", "xn__inputsintensity_control_jeb"


def scene(monkeypatch, **world):
    from stand_in import Scene, World
    return Scene(World(**world)).install(monkeypatch)


def look_asset(s):
    """A color set three assets down, dimmed by a wrangle on the way out."""
    g = s.geo()
    body = s.node(g, "box", "body", size=(2, 2, 2))

    def paint(node):
        s.display(s.node(node, "color", "tint", node.indirectInputs()[0], color=(1.0, 0.42, 0.12)))

    def shade(node):
        s.display(s.asset(node, "paint", "show::paint", paint, node.indirectInputs()[0], delayed=True))

    def look(node):
        s.display(s.asset(node, "shade", "show::shade", shade, node.indirectInputs()[0], delayed=True))
    hero = s.asset(g, "hero_look", "show::hero_look", look, body, delayed=True)
    dim = s.wrangle(g, "dim", hero, snippet="@Cd *= 0.5;",
                    run=lambda geo, c: geo.set("point", "Cd", geo.get("point", "Cd") * 0.5))
    out = s.display(s.node(g, "null", "OUT", s.node(g, "xform", "place", dim)))
    s.cook_all()
    return out


def light(s, name, *inputs, path="/lights/key", parent="/stage", **values):
    return s.node(parent, "light", name, *inputs, primpath=path, **values)


def lighting(s):
    """A key light three nodes set: the light, a rig asset, and a shot fix at the end."""
    key = light(s, "key", **{EXPOSURE: 3.0})

    def rig(node):
        s.display(light(s, "key_grade", node.indirectInputs()[0], parent=node, **{EXPOSURE: 7.0, INTENSITY_ON: "none"}))
    asset = s.asset("/stage", "seq_rig", "show::seq_rig", rig, key, delayed=True)
    fill = light(s, "fill", asset, path="/lights/fill", **{EXPOSURE: 1.0})
    fix = light(s, "shot_fix", fill, **{EXPOSURE: 5.5, INTENSITY_ON: "none"})
    s.display(s.node("/stage", "null", "OUT", fix))
    s.cook_all()
    return key


def stopped(s):
    """An edit that can't be seen: it is bypassed, and the view shows another branch."""
    g = s.geo()
    body = s.node(g, "box", "body")
    ripple = s.node(g, "color", "ripple", body, color=(0.1, 0.5, 0.9))
    soften = s.node(g, "xform", "soften", ripple)
    other = s.node(g, "xform", "old_version", body)
    pick = s.node(g, "switch", "pick_version", other, soften, input=0)
    s.display(s.node(g, "null", "OUT", pick))
    s.cook_all()
    return ripple
