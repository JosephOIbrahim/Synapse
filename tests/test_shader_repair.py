"""A shader fault with one safe fix is fixed on request, and checked again.

Pure Python: no hou. The write goes through the real set_parm handler; the node
is a stand-in. harness/probes/deep_look_probe.py repeats this in Houdini.
"""
from __future__ import annotations

from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from synapse.server import handlers, handlers_node, shader_read, shader_repair
from tests.test_deep_look import Node, _Parm, read, scene, vop  # noqa: F401 -- read is a fixture

RAW_MENU = ("srgb_texture", "lin_rec709", "Raw")
ROUGH = "/stage/materiallibrary1/m/rough"


class MenuParm(_Parm):
    def __init__(self, name, value, menu):
        super().__init__(value, "")
        self._name, self._menu = name, menu

    def name(self): return self._name
    def path(self): return "/x/" + self._name
    def tuple(self): return (self,)
    def menuItems(self): return self._menu
    def set(self, value, **_kw): self.value = value
    def isLocked(self): return False
    def isDisabled(self): return False
    def isHidden(self): return False
    def isTimeDependent(self): return False
    def keyframes(self): return ()
    def getReferencedParm(self): return self
    def unexpandedString(self): return self.value
    def parmTemplate(self):
        return SimpleNamespace(type=lambda: "String", dataType=lambda: "String", menuItems=lambda: self._menu,
                               name=lambda: self._name)


def material(space="srgb_texture", kind="mtlximage", parm="filecolorspace", menu=RAW_MENU, into="specular_roughness",
             **flags):
    tex = vop("rough", kind, parms={"file": "/none/rough.exr"}, **flags)
    tex._parms[parm] = MenuParm(parm, space, menu)
    std = vop("std", "mtlxstandard_surface", material=True).wire(into, tex)
    tex.setGenericFlag = lambda _flag, on: setattr(tex, "_bypassed", on)
    tex.isGenericFlagSet = lambda _flag: tex._bypassed
    tex.isFlagWritable = lambda _flag: True
    tex.parmTuple = lambda _name: None
    return scene(vop("m", "subnet", children=[tex, std])), tex


@pytest.fixture
def repair(monkeypatch):
    def _repair(top, node=ROUGH, **extra):
        hou = SimpleNamespace(
            node=lambda path: top if path == "/" else top.node(path.strip("/")),
            frame=lambda: 1.0, OperationFailed=RuntimeError, PermissionError=PermissionError,
            nodeFlag=SimpleNamespace(Display="D", Render="R", Bypass="B", Template="T"),
            undos=SimpleNamespace(group=lambda _label: nullcontext(), areEnabled=lambda: True,
                                  undoLabels=lambda: ()))
        for module in (handlers, handlers_node):
            monkeypatch.setattr(module, "hou", hou, raising=False)
            monkeypatch.setattr(module, "HOU_AVAILABLE", True, raising=False)
        monkeypatch.setattr("synapse.server.main_thread.run_on_main", lambda fn, **_kw: fn())
        handler = handlers.SynapseHandler.__new__(handlers.SynapseHandler)
        return handler._handle_set_parm({"node": node, "repair": True, **extra})
    return _repair


@pytest.mark.parametrize("kind,parm,space,menu,token", [
    ("mtlximage", "filecolorspace", "srgb_texture", RAW_MENU, "Raw"),
    ("usduvtexture::2.0", "sourceColorSpace", "sRGB", ("raw", "sRGB", "auto"), "raw"),
])
def test_a_data_map_is_set_to_that_nodes_own_raw(repair, kind, parm, space, menu, token):
    top, tex = material(space, kind, parm, menu)
    out = repair(top)
    assert tex.parm(parm).value == token
    assert out["repaired"] is True and out["parms"] == {parm: token}
    assert "that fault is gone" in out["repair_note"] and "look was not checked" in out["repair_note"]


def test_a_bypassed_node_is_switched_on(repair):
    top, tex = material("Raw", bypassed=True)
    out = repair(top)
    assert tex._bypassed is False and out["repaired"] is True and out["flags"] == {"bypass": False}


def test_one_fault_is_fixed_and_the_other_is_named(repair):
    top, tex = material(bypassed=True)
    out = repair(top)
    assert tex.parm("filecolorspace").value == "Raw" and tex._bypassed is True
    assert "Still found on this node: bypassed" in out["repair_note"]


def test_a_change_that_did_not_take_is_not_called_repaired(repair):
    top, tex = material()
    tex.parm("filecolorspace").set = lambda _value, **_kw: None
    out = repair(top)
    assert out["repaired"] is False and "still there" in out["repair_note"]


def test_a_check_that_fails_after_the_change_does_not_hide_the_change(repair, monkeypatch):
    top, tex = material()
    monkeypatch.setattr(shader_repair, "outcome", lambda *_a: 1 / 0)
    out = repair(top)
    assert tex.parm("filecolorspace").value == "Raw" and "is not known" in out["repair_note"]


@pytest.mark.parametrize("make,words", [
    (lambda: material("Raw"), "nothing wrong"),
    (lambda: material(into="base_color"), "no single safe fix"),     # an .exr read as sRGB
    (lambda: material("Raw", into="base_color"), "nothing wrong"),
    (lambda: material("Raw", into="normal"), "no single safe fix"),
    (lambda: material("`chs('../cs')`"), "nothing wrong"),
    (lambda: material(menu=("srgb_texture",)), "no setting"),
])
def test_nothing_is_written_without_one_safe_fix(repair, make, words):
    top, tex = make()
    before = tex.parm("filecolorspace").value
    with pytest.raises(ValueError, match=words):
        repair(top)
    assert tex.parm("filecolorspace").value == before


def test_a_node_inside_a_locked_asset_is_refused(repair, monkeypatch):
    top, tex = material()
    monkeypatch.setattr(shader_repair.locked_hda, "locked_owner", lambda _node: tex.parent())
    with pytest.raises(ValueError, match="locked asset"):
        repair(top)


def test_repair_takes_a_node_and_nothing_else(repair):
    with pytest.raises(ValueError, match="nothing else"):
        repair(material()[0], parm="filecolorspace", value="Raw")


def test_the_read_offers_the_fix_and_says_to_wait_for_the_artist(read):
    note = read(material()[0])["repair_note"]
    assert ROUGH in note and "Only if the artist asks" in note
    assert "repair_note" not in read(material("Raw", into="normal")[0])


def test_only_faults_with_one_safe_fix_are_offered():
    assert shader_read.repairable(shader_read.BYPASSED)
    assert not shader_read.repairable("no file on disk at /x")
