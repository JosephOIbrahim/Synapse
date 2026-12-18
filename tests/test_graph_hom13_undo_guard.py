"""HOM-13. Render failures must not take back the artist's last action."""
from unittest.mock import MagicMock

import pytest

from synapse.server import handlers_render


@pytest.mark.parametrize("state", ["empty", "new label", "unreadable", "unchanged"])
def test_failed_render_configuration_only_cleans_the_new_lop(monkeypatch, state):
    host = MagicMock()
    history = ["artist: move node"]
    host.undos.undoLabels.side_effect = lambda: tuple(history)
    if state == "unreadable":
        host.undos.undoLabels.side_effect = RuntimeError("unreadable")
    monkeypatch.setattr(handlers_render, "HOU_AVAILABLE", True)
    monkeypatch.setattr(handlers_render, "hou", host, raising=False)
    handler = handlers_render.RenderHandlerMixin()
    artist = MagicMock()
    parent = artist.parent()
    fresh = parent.createNode.return_value
    fresh.parent.return_value = parent
    fresh.name.return_value = "render_passes"
    fresh.path.return_value = "/stage/render_passes"
    parent.node.return_value = None
    monkeypatch.setattr(handler, "_resolve_lop_node", lambda _: artist, raising=False)

    def cook(**kwargs):
        if state == "new label":
            history.append("SYNAPSE: group")
        raise RuntimeError("validation failed")
    fresh.cook.side_effect = cook
    if state == "empty":
        parent.createNode.side_effect = RuntimeError("validation failed")

    with pytest.raises(RuntimeError, match="validation failed"):
        handler._handle_configure_render_passes({"node": "/stage/input", "passes": ["beauty"]})
    host.undos.group.assert_called_once()
    host.undos.performUndo.assert_not_called()
    host.undos.performRedo.assert_not_called()
    parent.destroy.assert_not_called()
    artist.destroy.assert_not_called()
    assert fresh.destroy.call_count == int(state != "empty")
    assert history == ["artist: move node"] + (["SYNAPSE: group"] if state == "new label" else [])
