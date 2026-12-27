"""The recipes, by id. Everything that lists them reads this table."""
from __future__ import annotations

from .contract import Recipe
from .one_node import KARMA, MATERIAL, SOP_IMPORT
from .rigging import CAMERA, LIGHT_RIG, ONE_LIGHT
from .scattering import SCATTER

RECIPES: dict[str, Recipe] = {r.id: r for r in (LIGHT_RIG, CAMERA, KARMA, MATERIAL, SOP_IMPORT, SCATTER, ONE_LIGHT)}

#: What a model may be offered: the five the choosing test covers. The rest are for the artist's list.
FOR_MODEL: dict[str, Recipe] = {i: r for i, r in RECIPES.items() if r not in (SCATTER, ONE_LIGHT)}


def get(recipe_id: str) -> Recipe | None:
    return RECIPES.get(recipe_id) if isinstance(recipe_id, str) else None
