"""A new render is compared with the last one like it, and only then."""
from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "python")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from retina.tests.fixtures import exr_synth  # noqa: E402
from synapse.host import retina_worker  # noqa: E402
from synapse.panel.render_check import RenderChecker, check_for  # noqa: E402
from synapse.sight import renders, settings  # noqa: E402
from synapse.sight.contract import CHANGED, UNCHANGED, Finding, Region  # noqa: E402

FOUND = {"scene": "/show/shot.hip", "camera": "/cameras/cam1", "view": "1 0 0 50", "settings": "abc"}


def body(tmp_path, name="beauty.0001.exr", frame=1, data=b"pixels", node="/stage/render"):
    product = tmp_path / name
    product.write_bytes(data)
    manifest = tmp_path / (name + ".json")
    manifest.write_text(json.dumps({"rop": node, "frame_range": [frame, frame]}), encoding="utf-8")
    return {"rop": node, "output_file": str(product),
            "retina": {"manifest_path": str(manifest), "render_nonce": "r1"}}


def known(tmp_path, found=FOUND, **how):
    return renders.facts(body(tmp_path, **how), lambda _node, _frame: found)


@pytest.fixture
def look():
    store, seen = renders.RenderStore(), []

    def compare(before, after, **how):
        seen.append((Path(before[0]).read_bytes(), Path(after[0]).read_bytes(), how))
        return Finding(UNCHANGED, ran_on="cpu")

    def look(facts, size=(64, 36), compare=compare):
        return store.look(facts, compare, lambda _path: size)

    look.store, look.seen = store, seen
    return look


def test_the_second_render_is_compared_with_the_first(tmp_path, look):
    assert look(known(tmp_path, data=b"one")) == ()
    lines = look(known(tmp_path, data=b"two"))        # same file name, written over
    before, after, how = look.seen[0]
    assert (before, after, how["mode"]) == (b"one", b"two", "render")
    assert lines[0].startswith("In the render, compared with beauty.0001.exr from ")
    look(known(tmp_path, data=b"three"))
    assert look.seen[1][:2] == (b"two", b"three")


@pytest.mark.parametrize("change", [
    {"scene": "/show/other.hip"}, {"camera": "/cameras/cam2"}, {"view": "2 0 0 50"}, {"settings": "other"},
    {"frame": 2}, {"node": "/stage/other"}, {"size": (32, 18)}])
def test_anything_different_is_not_compared(tmp_path, look, change):
    look(known(tmp_path))
    size = change.pop("size", (64, 36)) if "size" in change else (64, 36)
    how = {k: change[k] for k in ("frame", "node") if k in change}
    found = {**FOUND, **{k: v for k, v in change.items() if k in FOUND}}
    assert look(known(tmp_path, found, **how), size) == () and look.seen == []


@pytest.mark.parametrize("missing", ["scene", "camera", "view", "settings", "size"])
def test_a_missing_part_means_no_comparison(tmp_path, look, missing):
    for _ in range(2):
        found = {**FOUND, missing: ""} if missing in FOUND else FOUND
        assert look(known(tmp_path, found), () if missing == "size" else (64, 36)) == ()
    assert look.seen == [] and look.store._kept == [] and os.listdir(look.store._folder) == []


def test_no_facts_when_the_result_does_not_say_enough(tmp_path):
    def busy(_node, _frame):
        raise RuntimeError("Houdini is busy")

    whole = body(tmp_path)
    assert renders.facts(whole, busy) is None
    assert renders.facts({**whole, "rop": None}, lambda *_: FOUND) is None
    assert renders.facts({**whole, "rop": "/stage/x"}, lambda *_: FOUND) is None
    assert renders.facts({**whole, "retina": {}}, lambda *_: FOUND) is None


def test_a_render_replaced_before_the_copy_is_not_kept(tmp_path, look):
    first = known(tmp_path)
    Path(first["product"]).write_bytes(b"a newer render")
    assert look(first) == () and look.store._kept == []


def test_only_the_newest_are_kept(tmp_path, look):
    for frame in range(8):
        look(known(tmp_path, frame=frame))
    assert [k.key.frame for k in look.store._kept] == [2, 3, 4, 5, 6, 7]
    assert len(os.listdir(look.store._folder)) == 6
    look.store.max_bytes = 20
    look(known(tmp_path, frame=9, data=b"x" * 10))
    assert [k.key.frame for k in look.store._kept] == [7, 9]
    assert look(known(tmp_path, frame=9, data=b"x" * 21)) == ()    # too large on its own


def test_a_crash_in_the_comparison_is_said(tmp_path, look):
    def broken(*_a, **_k):
        raise OSError("gone")

    look(known(tmp_path))
    assert "Could not tell if the render changed" in look(known(tmp_path), compare=broken)[0]


def test_the_size_is_read_from_the_file(tmp_path):
    path = tmp_path / "a.exr"
    exr_synth.write_bytes(path, exr_synth.multipart_exr_bytes(width=64, height=36, fingerprint="f"))
    assert renders._exr_size(str(path)) == (64, 36)


# ------------------------------------------------------------- reading the scene


class Prim:
    def __init__(self, path, kind="", attrs=None, rels=None, children=()):
        self.path, self.kind, self.attrs, self.rels, self.children = path, kind, attrs or {}, rels or {}, children

    GetPath = lambda self: self.path  # noqa: E731
    GetTypeName = lambda self: self.kind  # noqa: E731
    GetChildren = lambda self: self.children  # noqa: E731
    GetAttributes = lambda self: [NS(GetName=lambda n=n: n, Get=lambda _t, v=v: v)  # noqa: E731
                                  for n, v in self.attrs.items()]
    GetRelationships = lambda self: [NS(GetName=lambda n=n: n, GetTargets=lambda t=t: t)  # noqa: E731
                                     for n, t in self.rels.items()]

    def GetAttribute(self, name):
        return NS(Get=lambda _t: self.attrs.get(name))

    def GetRelationship(self, name):
        return NS(GetTargets=lambda: self.rels.get(name, []))


def scene(samples=9, dirty=False, new=False, product="a.exr", settings_prims=1, lens=50, **parms):
    prims = [Prim("/Render/s%d" % i, "RenderSettings", {"samples": samples, "productName": product},
                  {"camera": ["/cameras/cam1"]}) for i in range(settings_prims)]
    tree = {"/Render": Prim("/Render", children=prims), **{p.path: p for p in prims},
            "/cameras/cam1": Prim("/cameras/cam1", "Camera", {"focalLength": lens, "xform": (1, 2, 3)})}
    stage = NS(GetPrimAtPath=tree.get, GetMetadata=lambda _name: "")
    source = NS(needsToCook=lambda: dirty, stage=lambda: stage)
    table = {n: NS(name=lambda n=n: n, rawValue=lambda v=v: v, evalAsString=lambda v=v: v)
             for n, v in {"loppath": "/stage/out", **parms}.items()}
    rop = NS(parm=table.get, parms=lambda: table.values(), node=lambda _p: None,
             type=lambda: NS(name=lambda: "usdrender", category=lambda: NS(name=lambda: "Driver")))
    return NS(node={"/out/render": rop, "/stage/out": source}.get,
              hipFile=NS(isNewFile=lambda: new, path=lambda: "/show/shot.hip"))


@pytest.fixture(autouse=True)
def world(monkeypatch):
    """USD's own transform code is not here; the PC check reads a real camera."""
    monkeypatch.setattr(renders, "_world", lambda prim, _frame: str(prim.attrs["xform"]))


def read(**how):
    return renders.read_scene(scene(**how), "/out/render", 1)


def test_the_scene_read():
    base = read()
    assert (base["scene"], base["camera"]) == ("/show/shot.hip", "/cameras/cam1") and base["settings"]
    assert read(product="b.exr", outputimage="b.exr", f1="7") == base     # where, not how
    assert read(samples=64)["settings"] != base["settings"]
    assert read(res_scale="50")["settings"] != base["settings"]
    away = read(override_camera="/cameras/cam2")
    assert (away["camera"], away["view"]) == ("/cameras/cam2", "")       # not on the stage
    assert base["view"] and read(lens=35)["view"] != base["view"]


def test_the_scene_read_leaves_out_what_it_cannot_know():
    assert read(new=True)["scene"] == ""
    assert read(dirty=True)["settings"] == ""         # reading would cook
    assert read(settings_prims=2)["camera"] == ""     # which one was used is not known
    with pytest.raises(ValueError):
        read(loppath="")


# ------------------------------------------------------------- with the firefly check


@pytest.fixture
def saved(tmp_path, monkeypatch):
    monkeypatch.delenv(retina_worker.ENV_VAR, raising=False)
    monkeypatch.setenv(settings.PATH_ENV, str(tmp_path / "sight.json"))
    monkeypatch.setenv(settings.ON_ENV, "0")
    (tmp_path / "sight.json").write_text(json.dumps({"on": True, "python": "C:/tools/python.exe"}))


def test_a_saved_python_is_enough_for_the_firefly_check(saved, tmp_path, monkeypatch):
    result = body(tmp_path)
    due = {"product": result["output_file"], "render": "r1"}
    assert check_for(result, {}) == due
    monkeypatch.setenv(settings.ON_ENV, "1")
    monkeypatch.setattr(renders, "_read_scene", lambda *_: FOUND)
    assert check_for(result, {})["facts"]["scene"] == "/show/shot.hip"
    monkeypatch.setattr(renders, "facts", lambda _body: 1 / 0)
    assert check_for(result, {}) == due
    (tmp_path / "sight.json").unlink()
    assert check_for(result, {}) is None


def _run(scan, look, check):
    box, done = {}, threading.Event()
    RenderChecker(lambda r: (box.update(r), done.set()), scan, look).submit(check)
    assert done.wait(10)
    return box


def test_one_background_run_does_both_and_neither_hides_the_other():
    def ok(_product):
        return {"check": {"pass": True, "count": 0}}

    def broken(_arg):
        raise OSError("gone")

    check = {"product": "a.exr", "render": "r1", "facts": {"scene": "s"}}
    both = _run(ok, lambda _known: ("Brighter.",), check)
    assert both == {"product": "a.exr", "render": "r1", "passed": True, "text": "Fireflies: none found",
                    "sight": ("Brighter.",)}
    assert _run(broken, lambda _known: ("Brighter.",), check)["sight"] == ("Brighter.",)
    failed = _run(ok, broken, check)
    assert failed["text"] == "Fireflies: none found" and "Could not compare" in failed["sight"][0]
    assert "sight" not in _run(ok, broken, {"product": "a.exr"})


def test_stops_reach_the_line(tmp_path, look):
    area = Region((0, 0, .2, .2), .1, "darker", -.5)
    look(known(tmp_path))
    lines = look(known(tmp_path), compare=lambda *_a, **_k: Finding(CHANGED, share=.1, regions=(area,)))
    assert "darker by about 0.5 stops, top left of the picture" in lines[0]
