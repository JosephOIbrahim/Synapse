"""scripts/break_probe.py: its arithmetic, and that every name it sets is in the 22.0.508 list."""
import importlib.util
import sys
from pathlib import Path

import pytest

from synapse.sims import h22_recipes as R
from test_pyro_smoke_build import hou  # noqa: F401 -- fixture

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location("break_probe", SCRIPTS / "break_probe.py")
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


def test_a_piece_is_loose_when_it_left_its_neighbour():
    before = {"a": (0, 0, 0), "b": (1, 0, 0), "c": (2.1, 0, 0)}
    moved = {n: (x, y - 5, z) for n, (x, y, z) in before.items()}
    assert probe.apart(before, moved, 1.0) == 0, "falling as one is not breaking"
    assert probe.apart(before, {**moved, "c": (4, -5, 0)}, 1.0) == 1


@pytest.mark.parametrize("ball", [False, True])
def test_the_chain_is_wired_straight_across(hou, ball):  # noqa: F811
    run = type("Run", (), {"hou": hou})()
    home, broken, bullet = probe.chain(run, "crate", ball=ball, fracture={"materialtype": "concrete", "concrete_primarystrength": 2.0,
                                                                          "concrete_scatterpts1": 9})
    assert broken.type().name().startswith("rbdmaterialfracture") and bullet.type().name().startswith("rbdbulletsolver")
    assert [n.path() for n in bullet.inputs()[:3]] == [broken.path()] * 3 and (len(bullet.inputs()) > 3) == ball
    assert R.resolve_type("Sop", "rbdmaterialfracture", hou)
