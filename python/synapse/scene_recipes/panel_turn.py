"""What the panel's worker does with recipes and receipts. No Qt.

Everything here does nothing while ``SYNAPSE_SCENE_RECIPES`` is off. ``TurnWatch``
reads the networks before and after a turn that can change them. ``offer`` and
the recipe ending serve a model that may start recipes itself, which also needs
``SYNAPSE_RECIPES_BY_MODEL``. The artist's list is panel/recipe_picker.py.

Text reaches the artist while the model writes it, so on a turn without a
recipe the receipt comes after the reply and says the reply was not checked.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from . import library, reader, receipt, surface
from .contract import Refusal

logger = logging.getLogger(__name__)

NOT_CHECKED = "Only this receipt was read from the scene. The reply above it is the model's own and was not checked."
UNREAD = ("### Not checked\nSYNAPSE could not read the scene after this turn, so the reply above is the "
          "model's own and was not checked. Look at the network before relying on it.")
OTHER_SCENE = ("### Not checked\nAnother scene was opened before this turn ended, so SYNAPSE did not check the "
               "reply above against the scene.")
NOT_RUN = "Not run: SYNAPSE ended the turn at the receipt of the call before this one."
EARLIER = "This receipt covers the build only. Earlier steps in this turn were not checked."


def offer(tools):
    """``tools`` with the recipes in the build tool when the model may start them,
    else ``tools`` itself."""
    if not surface.by_model() or not tools:
        return tools
    try:
        return surface.offer(tools)
    except Exception:  # noqa: BLE001 -- the panel still works without recipes
        logger.warning("scene recipes were not offered to the model", exc_info=True)
        return tools


def with_shot(text: str, shot: str | None) -> str:
    """The receipt with what the shot holds in it. The sentence that says what was not
    checked stays last: it is the one an artist must not miss."""
    if not shot:
        return text
    for last in (EARLIER, NOT_CHECKED):
        head, found, rest = text.rpartition("\n\n" + last)
        if found:
            return "%s\n\n%s%s%s" % (head, shot, found, rest)
    return "%s\n\n%s" % (text, shot)


class TurnWatch:
    """One turn of the panel: how a recipe closes it, and what else changed.
    ``read`` is swapped in tests."""

    def __init__(self, read=None):
        self._read = read or _read_scene
        self._before = None
        self._unread = False        # the receipt says that the scene was not checked
        self.changing = False       # something other than a recipe may have changed the scene
        self.changes = ()           # what the receipt found, for sight (synapse/sight/turn.py)
        self.scene = None           # the scene file read after the turn, None until then
        self.left = False           # another scene was open by the end
        self.whole = False          # both readings were complete, so no changes means none
        self.after = None           # the snapshot read after the turn, for sight/progress.py

    def before(self, name: str, tool_input: Any) -> None:
        """Call before each call that can change the scene. Reads once. A recipe
        is left out: it writes its own receipt, or it changed nothing."""
        if self.changing or not surface.enabled() or (
                surface.by_model() and surface.parse_call(name, tool_input) is not None):
            return
        self.changing = True
        self._before = self._try()

    def had(self):
        """The scene from before the turn changed anything, or None when it wasn't read."""
        return self._before

    def recipe_ending(self, block: Any, result: Any, not_run=()) -> dict | None:
        """``{"text", "outcome"}`` when this call was a recipe that ends the turn, else None.

        A lost reply ends it too: the build may be in the scene, and a second
        try could build it twice.
        """
        if not surface.by_model():
            return None
        from ..panel.progress_watch import effective_call, result_text
        name, tool_input = effective_call(block)
        call = surface.parse_call(name, tool_input)
        if call is None or isinstance(call, Refusal):
            return None
        try:
            answer = json.loads(result_text(result.get("content")))
        except ValueError:
            answer = None
        answer = answer if isinstance(answer, dict) else {}
        held = answer.get("receipt")
        if isinstance(held, dict) and held.get("ends_turn") is True and "ends_turn" not in answer:
            # The build ran, then the bridge failed the call (panel/bridge_adapter).
            answer = dict(answer, ends_turn=True, receipt_text="%s\n\nAfter the build, a safety check "
                          "failed: %s Check the network before relying on it." % (
                              held.get("receipt_text"), receipt._safe(answer.get("error"), quote=True)))
        if answer.get("ends_turn") is True and isinstance(answer.get("receipt_text"), str):
            text, outcome = answer["receipt_text"], (answer.get("receipt") or {}).get("outcome")
        elif answer.get("outcome") == "unknown_outcome":
            done = receipt.for_lost(library.RECIPES[call[0]].title, call[2])
            text, outcome = receipt.render_text(done), done.outcome
        else:
            if "receipt" not in answer:
                self.changing = True    # it never reached the recipe, or came back damaged
            return None
        if self.changing:
            text += "\n\n" + EARLIER
        if not_run:
            names = ", ".join(str(b.get("name")) for b in not_run)
            text += ("\n\nThe model also asked for %d more step%s that did not run: `%s`. "
                     "Send that part as its own request." % (len(not_run), "s"[:len(not_run) != 1], names))
        return {"text": text, "outcome": outcome, "made": list((held if isinstance(held, dict) else {}).get("made") or ())}

    def closing(self) -> str | None:
        """The turn's receipt and its label, or None when nothing could have changed."""
        if not self.changing or not surface.enabled():
            return None
        after = self._try() if self._before is not None else None
        self._unread = after is None
        if after is None:
            return UNREAD
        try:
            if reader.another_scene(self._before, after):
                self.left = True
                return OTHER_SCENE
            self.scene, self.whole = after.scene, self._before.complete and after.complete
            self.changes = reader.diff(self._before, after)
            self.after = after
            done = receipt.for_turn(self.changes, self.whole)
            return receipt.render_text(done) + "\n\n" + NOT_CHECKED
        except Exception:  # noqa: BLE001 -- say it was not checked rather than nothing
            logger.warning("the turn receipt could not be written", exc_info=True)
            self._unread = True
            return UNREAD

    def shot_scene(self) -> str | None:
        """The scene file whose shot may be shown as the state after this turn, or None:
        nothing changed, another scene was opened, or the scene could not be read. A turn
        that ended on a recipe or a held change has not been compared yet."""
        if self.scene is None and not self._unread and not self.left:
            self.closing()
        if self._unread or self.left:       # a second read could work, under a receipt that says it didn't
            return None
        return self.scene if self.changes or not self.whole else None

    def _try(self):
        try:
            return self._read()
        except Exception as exc:  # noqa: BLE001 -- Houdini busy or gone: reported as not checked
            logger.warning("the scene could not be read for the turn receipt: %s", exc)
            return None


def _read_scene():
    import hou

    from ..server.main_thread import run_on_main
    return run_on_main(lambda: reader.snapshot(hou), record_stall=False, label="scene_receipt_read")
