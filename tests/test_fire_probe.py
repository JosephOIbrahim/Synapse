"""scripts/fire_probe.py against the smoke probe's stand-in, with a made-up flame. It finds typing mistakes and
shows that a planted fault is reported. It proves nothing about Houdini."""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from test_pyro_probe import houdini  # noqa: F401 -- fixture

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location("fire_probe", SCRIPTS / "fire_probe.py")
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


def run_probe(tmp_path, only):
    out = tmp_path / "fire.json"
    code = probe.main(["--out", str(out), "--only", only])
    return code, {s["step"]: s for s in json.loads(out.read_text())["steps"]}


def why(steps):
    return json.dumps({k: v.get("traceback") or v["seen"].get("problems") or v["seen"].get("differs") for k, v in steps.items()}, indent=1)


def test_a_sound_fire_passes_every_step(houdini, tmp_path):  # noqa: F811
    code, steps = run_probe(tmp_path, "a,b,c,d,e,i,f,g,h,j")
    assert {k: v["status"] for k, v in steps.items()} == dict.fromkeys("abcdefghij", "ok"), why(steps)
    assert code == 0 and not houdini.obj.children()[3:], "each fire is removed"


def test_the_quick_setups_values_are_kept_and_compared(houdini, tmp_path):  # noqa: F811
    code, steps = run_probe(tmp_path, "q")
    assert steps["q"]["status"] == "differ", why(steps)
    assert "tempcooling is 0.7 there and 0.5 here" in steps["q"]["seen"]["differs"]


@pytest.mark.parametrize("fault, letters, wrong", [
    (dict(climbs=0.0), "bdi", "climb|fuel|height"), (dict(tears=0.0), "g", "stands clear"), (dict(missing=("flame",)), "a", "flame does not come out")])
def test_a_fault_is_reported(houdini, tmp_path, fault, letters, wrong):  # noqa: F811
    vars(houdini).update(fault)
    code, steps = run_probe(tmp_path, ",".join(letters))
    assert code == 1 and {s["status"] for s in steps.values()} == {"failed"}, why(steps)
    assert any(w in json.dumps([s["seen"] for s in steps.values()]) for w in wrong.split("|"))


def test_the_previews_leave_one_film_a_clip(houdini, tmp_path, monkeypatch):  # noqa: F811
    from synapse.sims import fire, pyro
    monkeypatch.setattr(pyro, "FRAMES", 3)
    monkeypatch.setattr(fire, "FRAMES", 3)
    code, steps = run_probe(tmp_path, "s,t")
    assert code == 0, why(steps)
    films = sorted(p.stem for p in (tmp_path / "fire_pictures").glob("*.npz"))
    assert len(films) == 12 and "smoke_rise_0.2" in films and "fire_start" in films
    film = np.load(tmp_path / "fire_pictures" / "fire_start.npz")["film"]
    assert film.shape[:2] == (3, 4) and film[2, 3].max() > 0 and film[2, 1].max() <= 1.0


def test_the_hot_fires_rows_and_films(houdini, tmp_path, monkeypatch):  # noqa: F811
    from synapse.sims import fire
    monkeypatch.setattr(fire, "FRAMES", 25)
    code, steps = run_probe(tmp_path, "u,x")
    assert code == 0, why(steps)
    rows = steps["u"]["seen"]["steady"]
    assert len(rows) == 16 and all(r["flame height"] > 0 for r in rows.values())
    moves = steps["x"]["seen"]["moves along"]
    assert len(moves) == 9 == len(list((tmp_path / "fire_pictures").glob("hot_*.npz"))) and set(moves["hot_rise_0.4"]) == set("xyz")


class Grid(probe.Q.Grid):
    def __init__(self, a, at, step):
        self.a, self.at, self.step = np.asarray(a, dtype=np.float32), np.array(at), step


def test_a_drawing_puts_the_smoke_where_it_is_and_hides_the_flame_behind_it():
    smoke, flame = np.zeros((2, 2, 2)), np.zeros((2, 2, 2))
    smoke[0, 0, 1], flame[0, 0, 0], flame[1, 1, 0] = 5.0, 1.0, 1.0      # dense smoke in front of one of two flames
    at = (1.5, 2.5, 0.5)
    lit, hides, burns, _color = probe.drawing({"density": Grid(smoke, at, 1.0), "flame": Grid(flame, at, 1.0)}, ((0, 0, 0), (4, 5, 2)))
    assert hides.shape == (5, 4) and hides[2, 1] > 0.99 and hides.sum() == pytest.approx(hides[2, 1])
    assert burns[2, 1] < 0.01 and burns[3, 2] == 1.0
    assert 0 < lit[2, 1] < hides[2, 1]
