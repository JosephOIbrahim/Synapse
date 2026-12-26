"""An artist's words find a deep node whose name says it differently."""
import pytest

from synapse.server import deep_look, find_words, introspection


def score(text, name, kind="null", above=""):
    return find_words.Finder(text).score(name, kind, above)


def test_the_text_itself_wins():
    assert score("tint", "tint_2") == find_words.LITERAL


def test_words_and_plurals_count():
    assert score("grass points", "blade_point") > 0
    assert score("How many grass points?", "blade_points") > 0
    assert score("grass points", "trim_4") == 0


def test_the_network_above_ranks_but_never_matches_alone():
    assert score("plum albedo", "albedo", above="/plum/skin") > score("plum albedo", "albedo", above="/pear/skin")
    assert score("plum gloss", "albedo", above="/plum") == 0


def test_short_words_need_to_be_equal():
    assert score("the art of it", "article") == 0


@pytest.fixture
def deep(scene, monkeypatch):
    g = scene.geo()
    net = scene.node(scene.node(g, "subnet", "left"), "subnet", "wing")
    other = scene.node(scene.node(g, "subnet", "right"), "subnet", "wing")
    scene.node(net, "color", "blade_points")
    scene.node(other, "color", "blade_points")
    monkeypatch.setattr(introspection, "hou", scene.hou, raising=False)
    return scene, g


def look(scene, root, text):
    out = deep_look.Look(root, introspection._node_issues, lambda *_a: None, text, hou=scene.hou)
    out.read(root)
    for kid, _depth in out.children(root):
        out.later(kid, None)
    out.below(lambda: None, 1000)
    return out


def test_the_reply_says_that_only_words_matched(deep):
    scene, g = deep
    out = look(scene, g, "right wing points")
    assert out.found[0]["path"] == "/obj/geo1/right/wing/blade_points"
    assert "No name holds the text itself" in out.report(True)["found_note"]


def test_a_literal_match_hides_the_word_matches(deep):
    scene, g = deep
    out = look(scene, g, "blade_points")
    assert out.found_count == 2 and not out.by_words
