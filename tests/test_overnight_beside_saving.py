"""An order to render and an order to save stand beside each other, and a yes answers only the one on screen."""
import pytest

pytest.importorskip("PySide6")
from test_decisions_said import standing, studio                                            # noqa: E402,F401
from test_go_back_and_again import held                                                     # noqa: E402,F401
from test_prompt_panel import farm, panel, ran                                              # noqa: E402,F401
from test_save_beside_decisions import both, saved, waits                                   # noqa: E402,F401
from test_scene_save import shot                                                            # noqa: E402,F401


def test_a_render_order_sets_the_question_about_a_file_aside(both, farm):                   # noqa: F811
    both._send("save the scene as other")
    assert waits(both) == "scene_save"
    both._send("render frames 1-3")
    assert waits(both) == "render"
    both._send("no")
    both._send("yes")
    assert saved(both) == []


def test_saving_sets_the_render_aside_and_a_later_yes_starts_none(both, farm):              # noqa: F811
    both._send("render frames 1-3")
    assert waits(both) == "render"
    both._send("save the scene")
    assert waits(both) != "render"
    both._send("yes")
    assert ran(farm) == []


def test_a_limit_of_one_render_is_no_decision_beside_saved_ones(both, farm):                # noqa: F811
    both._send("the key stays at 5.5")
    both._send("final render of the fire overnight, at most 50 gb")
    assert waits(both) == "render" and len(standing(both)) == 1
