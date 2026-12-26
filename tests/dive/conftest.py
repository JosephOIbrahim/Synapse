"""Fixtures for tests/dive. ``hou`` is installed only for the test that asks for a scene.

    def test_x(scene):          # one scene, the default world
    def test_y(worlds):         # the same test once in every world that matters (~21 runs)
    def test_z(make_scene):     # make_scene(World(data_ids="stale"))
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from stand_in import WORLDS, Scene, World  # noqa: E402


@pytest.fixture
def make_scene(monkeypatch):
    def make(world=World()):
        return Scene(world).install(monkeypatch)
    return make


@pytest.fixture
def scene(make_scene):
    return make_scene()


@pytest.fixture(params=WORLDS, ids=lambda w: w.name)
def worlds(request, make_scene):
    return make_scene(request.param)
