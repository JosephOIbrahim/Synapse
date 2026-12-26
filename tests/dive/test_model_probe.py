"""The measuring script for model files: its control flow on the stand-in, and that its models are what it says."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

pytest.importorskip("onnx")
ort = pytest.importorskip("onnxruntime")
from model_help import Studio  # noqa: E402
from stand_in import SYMBOLS  # noqa: E402
from synapse.dive import model_file  # noqa: E402

PATH = Path(__file__).resolve().parents[2] / "scripts/dive_probe_model.py"
_spec = importlib.util.spec_from_file_location("dive_probe_model", PATH)
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


def test_every_line_has_a_check_and_the_run_ends_clean(scene, tmp_path, monkeypatch):
    Studio(scene, tmp_path, monkeypatch)
    before = scene.obj.children()
    assert probe.base.refusal(scene.hou) and probe.main(["--out", str(tmp_path / "no.json")]) == 2     # somebody's scene
    monkeypatch.setattr(probe.base, "refusal", lambda hou: "")      # the studio stands in for the nodes it makes
    out = tmp_path / "probe.json"
    assert probe.main(["--out", str(out)]) == 0
    items = json.loads(out.read_text())["items"]
    ids = {i for item in items for i in item["ids"]}
    assert ids == set(probe.base.assumption_lines()) and len(ids) == 18
    assert not any("no check for this line" in str(i["seen"]) for i in items)
    assert scene.obj.children() == before and not Path(probe.FOLDER[0]).exists()
    # Setting names are the catalogue's: a wrong one is a LookupError here, whatever else the stand-in lacks.
    assert not [i["seen"] for i in items if "has no parameter" in str(i["seen"])]


def test_it_only_names_real_houdini_calls():
    names = set(re.findall(r"\bhou\.([A-Za-z]+)", PATH.read_text(encoding="utf-8")))
    assert not {n for n in names if f"hou.{n}" not in SYMBOLS}


@pytest.mark.parametrize("name, shape", [("PLAIN", ("N", 3)), ("FOUR", (4, 3)), ("ROW", (1, 24)), ("ROWS", ("N", 24)), ("PICTURE", (1, 3, 16, 16)), ("TILE", (None, 1, 8, 8, 8)), ("TILE_OPEN", tuple("ABCDE")), ("TILE_ROW", ("N",)), ("TILE_ROWS", ("N", "M")), ("NEWEST", ("N", 3)), ("TOO_NEW", ("N", 3)), ("TWO", ("N", 3))])
def test_its_models_are_what_it_says(tmp_path, monkeypatch, name, shape):
    monkeypatch.setattr(probe, "FOLDER", [str(tmp_path)])
    path = probe.model(name)
    assert model_file.read(path).inputs[0].shape == shape
    assert model_file.read(path).opset == {"NEWEST": 21, "TOO_NEW": 22}.get(name, 17)
    ort.InferenceSession(path, providers=["CPUExecutionProvider"])
