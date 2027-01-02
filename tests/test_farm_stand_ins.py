"""Stand-ins in a final render: six planted ones are refused, ten clean scenes are not."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest

pytest.importorskip("pxr")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from pxr import Usd

from synapse.farm import stand_ins

sys.path.insert(0, str(Path(__file__).resolve().parent / "farm_fakes" / "cases"))
from stand_in_cases import CLEAN, PLANTED, tree, write

def check(tmp_path, body, mask=None, load=True):
    """The two reads preparation makes: the scene's own stage, then the exported file."""
    path = write(tmp_path, body)
    rule = Usd.Stage.LoadAll if load else Usd.Stage.LoadNone
    stage = (Usd.Stage.OpenMasked(str(path), Usd.StagePopulationMask(mask), rule) if mask
             else Usd.Stage.Open(str(path), rule))
    exported = tmp_path / "exported.usda"
    stage.Flatten().Export(str(exported))
    return stand_ins.left_out(stage, 1) + stand_ins.drawn(Usd.Stage.Open(str(exported)), 1)


@pytest.mark.parametrize("name", PLANTED)
def test_every_planted_stand_in_is_named(tmp_path, name):
    body, how = PLANTED[name]
    found = check(tmp_path, body, **how)
    assert found
    message = stand_ins.refusal(found, 7)
    assert found[0]["path"] in message and "frame 7" in message


@pytest.mark.parametrize("name", CLEAN)
def test_clean_scenes_pass(tmp_path, name):
    body, how = CLEAN[name]
    assert check(tmp_path, body, **how) == []


def test_the_exam_keeps_its_agreed_size():
    assert (len(PLANTED), len(CLEAN)) == (6, 10)


def test_a_variant_named_proxy_is_refused_and_one_named_render_is_not(tmp_path):
    body = ('def Xform "tree" (variants = {{ string model = "{}" }}; prepend variantSets = "model") {{\n'
            'variantSet "model" = {{ "proxy" {{ def Cube "c" {{}} }} "render" {{ def Sphere "s" {{}} }} }}\n}}\n')
    assert "proxy" in check(tmp_path, body.format("proxy"))[0]["why"]
    assert check(tmp_path, body.format("render")) == []


def test_a_box_modelled_as_geometry_passes_and_the_report_admits_it(tmp_path):
    assert check(tmp_path, tree('def Cube "stand_in_nobody_marked" {}\n')) == []
    assert "can't see one" in stand_ins.BLIND_SPOT


def test_a_layer_the_stage_mutes_is_named(tmp_path):
    path = write(tmp_path, tree())
    stage = Usd.Stage.CreateInMemory()
    stage.GetRootLayer().subLayerPaths.append(str(path))
    stage.MuteLayer(str(path))
    assert "mutes" in stand_ins.left_out(stage, 1)[0]["why"]


def test_an_instanced_box_is_seen(tmp_path):
    body = ('def Scope "lib" { ' + tree(api='uniform token model:drawMode = "bounds"') + '}\n'
            'def "copy" (instanceable = true; prepend references = </set/lib/tree>) {}\n')
    assert "/set/copy" in {f["path"] for f in check(tmp_path, body)}


def test_a_long_list_is_cut_short():
    found = [{"path": "/set/t{}".format(i), "why": "drawn as a box"} for i in range(9)]
    assert stand_ins.listed(found).endswith("and 4 more")
