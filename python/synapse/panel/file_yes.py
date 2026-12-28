"""When a yes may write over a file: only while nothing has happened in the panel since its question was put on screen.

Anything ends such a question by default: a line, a press, a key outside the prompt box, another view, a result, another
model, another scene. What happened isn't looked at, so a new button or a new kind of result needs no line here.

The exceptions, all of them:

- typing in the prompt box, and Send. They make the answer.
- a plain yes that had to wait because a task was running (:func:`yes_had_to_wait`).
"""
from __future__ import annotations

import functools
import logging

logger = logging.getLogger(__name__)

#: Their yes can write over a file. A saved network keeps its earlier versions, and a render refuses a file that is there.
FILES = frozenset(("scene_save", "cache_start", "shot_replace"))


#: Its yes ends an older decision for good, so it is held to the same rule. Its answer can be a number in a list.
DECISIONS = frozenset(("decision_replaces",))


def guards(question) -> bool:
    return question is not None and (question.asks is None and question.action in FILES or question.action in DECISIONS)


def shown(panel, question) -> None:
    """``question`` was just put on screen. Counting starts here."""
    _stop_watching(panel)
    panel._file_yes = None
    if not guards(question):
        return
    try:
        _to_the_chat(panel)
        panel._file_yes = {"id": question.id, "state": _state(panel), "watch": _watch(panel)}
    except Exception:  # noqa: BLE001 -- not watched, so its yes doesn't count (still_on_screen)
        logger.warning("a question about a file can't be watched, so it is asked again", exc_info=True)


def still_on_screen(panel, question) -> bool:
    """Nothing has happened since ``question`` was shown. False when that can't be told."""
    kept = getattr(panel, "_file_yes", None)
    if not kept or kept["id"] != question.id or (kept["watch"] is not None and kept["watch"].happened):
        return False
    try:
        return kept["state"] == _state(panel)
    except Exception:  # noqa: BLE001
        logger.warning("the panel's state can't be read, so the yes isn't used", exc_info=True)
        return False


def yes_had_to_wait(panel, question) -> None:
    """The busy message came under the question, and that is all that happened."""
    kept = getattr(panel, "_file_yes", None)
    if kept and kept["id"] == question.id:
        kept["state"] = _state(panel)


def _to_the_chat(panel) -> None:
    """The question stands in the chat, so the chat has to be the view in front."""
    if _views(panel) != _CHAT and callable(getattr(panel, "_set_direct_view", None)):
        panel._set_direct_view("chat")


_CHAT = (0, "direct")


def _views(panel) -> tuple:
    stack = getattr(panel, "_converse_stack", None)
    return (stack.currentIndex() if stack is not None else 0, getattr(panel, "_current_face", "direct"))


def _state(panel) -> tuple:
    """What the panel shows and has going, so that a result counts too, whatever brought it."""
    from synapse.panel import prompt_drive
    chat, words = getattr(panel, "_chat", None), ""
    if hasattr(chat, "document"):
        chat._flush_pending_formats()       # the question itself may still be on its way in
        words = chat.document().toPlainText()
    models = getattr(panel, "_model_by_provider", None) or {}
    provider = getattr(panel, "_provider_id", None)
    return (words, _views(panel), provider, models.get(provider), len(getattr(panel, "_messages", None) or ()),
            tuple(map(str, getattr(panel, "_pending_context", None) or ())), str(getattr(panel, "_conversation_path", None)),
            prompt_drive._hip(), id(getattr(panel, "_worker", None)), id(getattr(panel, "_dive_job", None)),
            *(bool(getattr(panel, name, False)) for name in ("_spatial_running", "_recipe_running", "_report_running", "_dive_running")))


def _stop_watching(panel) -> None:
    watch = (getattr(panel, "_file_yes", None) or {}).get("watch")
    if watch is not None:
        watch.stop()


def over(panel) -> None:
    """No such question waits any more."""
    _stop_watching(panel)
    panel._file_yes = None


def _watch(panel):
    try:
        from PySide6 import QtWidgets
    except ImportError:
        try:
            from PySide2 import QtWidgets
        except ImportError:
            return None                     # no window at all
    if not isinstance(QtWidgets.QWidget, type) or not isinstance(panel, QtWidgets.QWidget):
        return None                         # a stand-in for the panel or for Qt: the state alone tells
    return _watch_class()(panel)


@functools.lru_cache(maxsize=1)
def _watch_class():
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        from PySide2 import QtCore, QtGui, QtWidgets
    kinds = QtCore.QEvent.Type
    presses = {kinds.MouseButtonPress, kinds.MouseButtonDblClick, kinds.TouchBegin, kinds.ContextMenu, kinds.Drop}
    keys = {kinds.KeyPress, kinds.ShortcutOverride, kinds.Shortcut}
    held = QtCore.Qt.KeyboardModifier
    editing = [getattr(QtGui.QKeySequence.StandardKey, name) for name in
               ("Copy", "Cut", "Paste", "Undo", "Redo", "SelectAll", "DeleteStartOfWord", "DeleteEndOfWord", "MoveToNextWord",
                "MoveToPreviousWord", "SelectNextWord", "SelectPreviousWord", "MoveToStartOfDocument", "MoveToEndOfDocument")]
    alone = {getattr(QtCore.Qt.Key, "Key_" + name) for name in ("Control", "Shift", "Alt", "AltGr", "Meta", "CapsLock", "NumLock")}
    enter = {QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter}

    def types(event) -> bool:
        """A key that writes or moves in the prompt box, and no shortcut."""
        if event.type() == kinds.Shortcut:
            return False
        if event.key() in alone | enter or any(event.matches(each) for each in editing):
            return True
        if not event.modifiers() & (held.ControlModifier | held.AltModifier | held.MetaModifier):
            return True
        return bool(event.text()) and event.text().isprintable()        # AltGr comes as Ctrl and Alt on Windows

    class Watch(QtCore.QObject):
        """Marks a press or a key anywhere in SYNAPSE's windows, and any button or view that changes without one."""

        def __init__(self, panel):
            super().__init__(panel)
            self.happened, self.watched = False, []
            self.answer = [w for w in (getattr(panel, "_input", None), getattr(panel, "_send_btn", None)) if w is not None]
            if hasattr(panel, "_input"):
                self.answer.append(panel._input.viewport())
            others = [w for w in QtWidgets.QApplication.topLevelWidgets() if w is not panel and type(w).__module__.startswith("synapse")]
            for root in (panel, *others):
                for widget in (root, *root.findChildren(QtWidgets.QWidget)):
                    widget.installEventFilter(self)
                    self.watched.append(widget)
                    if isinstance(widget, QtWidgets.QAbstractButton) and widget not in self.answer:
                        widget.pressed.connect(self.mark)       # before what the press does
                    elif isinstance(widget, QtWidgets.QStackedWidget):
                        widget.currentChanged.connect(self.mark)

        def mark(self, *_args):
            self.happened = True

        def stop(self):
            for widget in self.watched:
                try:
                    widget.removeEventFilter(self)
                except RuntimeError:            # deleted meanwhile
                    pass
            self.watched = []
            self.deleteLater()                  # its connections go with it

        def eventFilter(self, watched, event):
            kind = event.type()
            if self.happened:
                return False
            if kind in presses:
                self.happened = watched not in self.answer
            elif kind in keys and not (kind != kinds.Shortcut and event.key() in alone):
                # a key the box has no use for goes on to the widgets around it, so where the cursor is decides
                self.happened = not (types(event) and (watched in self.answer or QtWidgets.QApplication.focusWidget() in self.answer))
            return False
    return Watch
