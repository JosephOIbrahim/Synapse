"""The HDA recipes run their real code here: what the artist typed is not saved in the asset."""
import re
import sys
from unittest.mock import MagicMock

import pytest

from synapse.routing.recipes import RecipeRegistry


@pytest.mark.parametrize("line", [
    "create an hda called scatter_tool for the acme_launch spot",
    "create a solaris hda called set_tool for the acme_launch spot",
    "generate an hda called my_tool that does something for acme_launch",
])
def test_the_typed_line_is_not_saved_in_the_asset(line, monkeypatch):
    recipe, params = RecipeRegistry().match(line)
    assert "acme_launch" in params["description"]
    hou = MagicMock()
    monkeypatch.setitem(sys.modules, "hou", hou)
    for command in recipe.instantiate(params):
        code = next(v for v in command.payload.values() if isinstance(v, str) and "import" in v)
        exec(compile(code, "recipe", "exec"), {"hou": hou})
    assert re.search("createDigitalAsset", str(hou.mock_calls))
    assert "acme_launch" not in str(hou.mock_calls)
