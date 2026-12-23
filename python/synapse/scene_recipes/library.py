"""The recipes, by id. Everything that lists them reads this table."""
from __future__ import annotations

from .contract import Recipe
from .one_node import KARMA, MATERIAL, SOP_IMPORT
from .rigging import CAMERA, LIGHT_RIG

RECIPES: dict[str, Recipe] = {r.id: r for r in (LIGHT_RIG, CAMERA, KARMA, MATERIAL, SOP_IMPORT)}


def get(recipe_id: str) -> Recipe | None:
    return RECIPES.get(recipe_id) if isinstance(recipe_id, str) else None
