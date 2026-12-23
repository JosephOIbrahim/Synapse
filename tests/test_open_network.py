"""The model is told the network the artist is looking at, not a hidden tab's."""
from __future__ import annotations

from types import SimpleNamespace

from synapse.panel.open_network import open_networks
from synapse.panel.system_prompt import _format_scene_context


def _hou(*editors):
    def tab(path, shown):
        return SimpleNamespace(type=lambda: "net", isCurrentTab=lambda: shown,
                               pwd=lambda: SimpleNamespace(path=lambda: path))
    return SimpleNamespace(paneTabType=SimpleNamespace(NetworkEditor="net"),
                           ui=SimpleNamespace(paneTabs=lambda: [tab(*e) for e in editors]))


def test_a_hidden_tab_is_not_the_open_network():
    assert open_networks(_hou(("/obj", False), ("/stage/lib/copper", True))) == (
        "/stage/lib/copper", [])


def test_the_editor_that_shows_the_selection_comes_first():
    both = _hou(("/stage", True), ("/stage/lib/copper", True))
    assert open_networks(both, ["/stage/lib/copper/std1"]) == ("/stage/lib/copper", ["/stage"])
    assert open_networks(both) == ("/stage", ["/stage/lib/copper"])


def test_one_hidden_editor_still_counts_and_no_editor_does_not_raise():
    assert open_networks(_hou(("/obj", False))) == ("/obj", [])
    assert open_networks(_hou()) == ("", [])
    assert open_networks(object()) == ("", [])


def test_the_prompt_names_the_second_editor_only_when_there_is_one():
    assert "- Also open: /stage" in _format_scene_context({"network": "/obj", "also_open": ["/stage"]})
    assert "Also open" not in _format_scene_context({"network": "/obj", "also_open": []})
