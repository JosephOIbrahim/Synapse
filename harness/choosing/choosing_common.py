"""Shared by run.py, score.py and freeze.py: files, hashes and the recipe adapter."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FROZEN = HERE / "FROZEN.json"
#: What the scored set depends on. A change to any of these needs a new freeze.
FROZEN_FILES = ("cases_scored.jsonl", "cases_dev.jsonl", "scenes.json", "LIMITS.json", "score.py", "choosing_common.py",
                "choosing_wire.py", "run.py")
ARMS = ("baseline", "shape_a", "shape_b")
STYLES = ("plain", "terse", "indirect")
RECIPE_IDS = ("light_rig", "camera", "karma_settings", "material", "sop_import")
RECIPE_TOOL = "synapse_build_recipe"      # shape_b's own tool

#: The one place that knows how the recipes' values behave.
#: Values any call may set, because the artist's words never settle them.
ALWAYS_FREE = {"light_rig": ("output",)}
#: What a recipe does when a value is left out and its slot has no default.
#: Leaving the value out and sending this are the same answer.
WHEN_LEFT_OUT = {"camera": {"focal_length": 50.0},
                 "karma_settings": {"engine": "cpu", "resolution": (1920, 1080)}}


def use_repo() -> None:
    """Import synapse from this tree. Never Houdini: nothing here imports hou."""
    path = str(REPO / "python")
    if path not in sys.path:
        sys.path.insert(0, path)


def sha(data) -> str:
    """Line endings are normalized, so a Windows checkout has the same hash."""
    if isinstance(data, Path):
        data = data.read_bytes()
    elif isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def read_jsonl(path) -> list:
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def load_cases(split: str) -> list:
    return read_jsonl(HERE / ("cases_%s.jsonl" % split))


def load_scenes() -> dict:
    return json.loads((HERE / "scenes.json").read_text(encoding="utf-8"))["scenes"]


def limits() -> dict:
    return json.loads((HERE / "LIMITS.json").read_text(encoding="utf-8"))


def file_hashes() -> dict:
    return {name: sha(HERE / name) for name in FROZEN_FILES}


def frozen_problems() -> list:
    """Why the files here are not the frozen ones; empty when they are."""
    if not FROZEN.exists():
        return ["FROZEN.json is missing"]
    want = json.loads(FROZEN.read_text(encoding="utf-8"))["files"]
    have = file_hashes()
    return ["%s does not match FROZEN.json" % n for n in FROZEN_FILES if want.get(n) != have[n]]


def recipe_code_hash() -> str:
    """The text and rules that turn a call into checked values. A run is scored
    with the same ones it was made with. How a recipe builds is not part of it."""
    use_repo()
    from synapse.scene_recipes.library import RECIPES
    base = REPO / "python/synapse/scene_recipes"
    slots = repr([(r.id, r.summary, r.slots) for r in RECIPES.values()])
    return sha(sha(base / "surface.py") + sha(base / "values.py") + slots)


def parse_recipe(name, tool_input):
    """None when this is not a recipe call, else a dict: ``recipe``, and either
    ``values`` (checked, by name) with ``raw`` and ``parent``, or ``invalid``."""
    use_repo()
    from synapse.scene_recipes import surface, values
    from synapse.scene_recipes.contract import Refusal
    from synapse.scene_recipes.library import RECIPES
    got = surface.parse_call(name, tool_input)
    if got is None:
        return None
    named = tool_input.get("recipe") if isinstance(tool_input, dict) else None
    if isinstance(got, Refusal):
        return {"recipe": named, "invalid": "%s: %s" % (got.code, got.why)}
    recipe, raw, parent = got
    checked = values.validate(RECIPES[recipe], raw)
    if isinstance(checked, Refusal):
        return {"recipe": recipe, "invalid": "%s: %s" % (checked.code, checked.why), "raw": raw}
    defaults = {s.name: s.default for s in RECIPES[recipe].slots}
    return {"recipe": recipe, "values": checked, "raw": raw, "parent": parent, "defaults": defaults}
