"""Sight: the word on the prompt box's bar that switches the viewport look on and off.

The word "on" or "off" under it carries the state. The button shows what ``sight.settings.status()``
says, never what was last clicked, so the typed switch and this one stay in
step. The switch itself, and the saved choice, are ``synapse.sight.settings``.
"""
from __future__ import annotations

import logging
import os

from synapse.panel.designsystem import components as c, tokens as t
from synapse.sight import settings

QtCore, QtGui, QtWidgets = c.QtCore, c.QtGui, c.QtWidgets
logger = logging.getLogger(__name__)

OFF, ON, SETUP, PAUSED, BUSY = "off", "on", "setup", "paused", "busy"
LABELS = {OFF: "Sight off", ON: "Sight on", SETUP: "Sight off", PAUSED: "Sight off", BUSY: "Sight…"}
ABOUT = ("Looks at the viewport before and after a model request that changes the scene, when the viewport can be captured, and says what changed in the picture. "
         "Viewport pictures are checked on the processor, which measures faster at that size; "
         "the graphics card is used for large finished renders.")
PAUSED_NOTE = "A click starts looking again."
SETUP_NOTE = "It has no Python with OpenCV yet. A click says how to name one."
NAME_IT = "Then type: turn on sight with C:\\path\\to\\python.exe, and answer yes."
FIREFLY_NOTE = "The firefly check on finished renders is separate and stays on."
# Focus from the keyboard. A mouse press gives focus before the press arrives, so
# refreshing on that would change the face the artist is pressing.
KEY_FOCUS = (QtCore.Qt.FocusReason.TabFocusReason, QtCore.Qt.FocusReason.BacktabFocusReason,
             QtCore.Qt.FocusReason.ShortcutFocusReason)


# The state line's size beside the word's, never under the panel's type floor. At
# the host's 12 px that floor holds it to 11 px.
STATE_RATIO = 0.8
STATE_WORDS = ("off", "on", "…")


def state_of(status) -> str:
    """Which of the four resting states (two faces) ``settings.status()`` describes."""
    if status["on"]:
        return PAUSED if status["paused"] else ON
    return OFF if status["python"] else SETUP


def forced_note(state: str) -> str:
    """What the environment variable means for a click in this state, or ""."""
    forced = os.environ.get(settings.ON_ENV, "").strip()
    if forced not in ("0", "1"):
        return ""
    if forced == "0":
        then = "a click cannot switch sight on"
    elif state == SETUP:
        then = "sight will be on once a Python is named"
    else:
        then = "a click cannot switch sight off"
    return "%s=%s is set in Houdini's environment, so %s." % (settings.ON_ENV, forced, then)


class SightButton(c.Button):
    """The word on the prompt box's bar. Two faces only, "Sight off" and "Sight on", so the bar
    never moves: not set up and paused both read off, and the tooltip says which.
    It draws "Sight" on the line its neighbors share and the state under it, smaller;
    ``text()`` keeps the one line."""

    entered = QtCore.Signal()

    def __init__(self, scale=t.FONT_SCALE_DEFAULT, parent=None):
        super().__init__(LABELS[OFF], variant="ghost", parent=parent)
        self.setCheckable(True)
        self._pad = t.scaled(t.SPACE_SM, scale)
        self._row = t.scaled(t.FOOTER_LINE_HEIGHT, scale)

    def set_state(self, state):
        self.setChecked(state == ON)
        self.setEnabled(state != BUSY)
        self.setText(LABELS[state])

    def _fonts(self):
        """The word's font (the neighbors') and the smaller one for the state."""
        word = self.font()
        state = QtGui.QFont(word)
        state.setPixelSize(max(t.FONT_FLOOR_PX,
                               round(QtGui.QFontInfo(word).pixelSize() * STATE_RATIO)))
        return word, state

    def _lines(self):
        """("Sight", "off" or "on"), or ("Sight", "…") while busy."""
        word, _, state = self.text().partition(" ")
        return (word, state) if state else (word.rstrip("…"), "…")

    def label_width(self):
        """Wide enough for every state, so nothing moves on a click."""
        word, state = (QtGui.QFontMetrics(font) for font in self._fonts())
        return max([word.horizontalAdvance(self._lines()[0])]
                   + [state.horizontalAdvance(text) for text in STATE_WORDS])

    def _below(self):
        """From the middle of the word to the end of the state under it."""
        word, state = (QtGui.QFontMetrics(font) for font in self._fonts())
        return word.height() - word.height() // 2 - state.descent() // 2 + state.height()

    def hang(self):
        """How far the state reaches below a row of the bar's words."""
        return max(0, self._below() - self._row // 2)

    def parts(self):
        """Where the word and the state are drawn. The word is where a neighbor's is: in the middle
        of the bar, or of a row when this button is taller than one."""
        word, state = (QtGui.QFontMetrics(font) for font in self._fonts())
        line = self._row if self.height() == self._row + self.hang() else self.height()
        top = (line - word.height()) // 2
        wide = self.label_width()
        return (QtCore.QRect(self._pad, top, wide, word.height()),
                QtCore.QRect(self._pad, top + word.height() - state.descent() // 2, wide, state.height()))

    def paintEvent(self, _event):
        """QPushButton cannot draw two sizes. The style still draws the cell, so the focus ring
        and the pressed plate are the neighbors'."""
        painter = QtWidgets.QStylePainter(self)
        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        option.text, option.icon = "", QtGui.QIcon()
        option.state &= ~QtWidgets.QStyle.StateFlag.State_On        # on is a word here, not a held button
        painter.drawControl(QtWidgets.QStyle.ControlElement.CE_PushButton, option)
        lit = self.hasFocus() or self.underMouse() or self.isDown()
        rest = t.TEXT_PRIMARY if self.isEnabled() else t.TEXT_DISABLED
        inks = (t.WHITE if lit and self.isEnabled() else rest,
                t.WHITE if self.isChecked() else t.TEXT_SECONDARY if self.isEnabled() else t.TEXT_DISABLED)
        word, state = self._fonts()
        word.setUnderline(self.underMouse() and self.isEnabled())
        for font, text, rect, ink in zip((word, state), self._lines(), self.parts(), inks):
            painter.setFont(font)
            painter.setPen(QtGui.QColor(ink))
            painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter, text)

    def event(self, event):
        result = super().event(event)
        if event.type() in (QtCore.QEvent.Type.Enter, QtCore.QEvent.Type.Leave,
                            QtCore.QEvent.Type.FocusIn, QtCore.QEvent.Type.FocusOut):
            if event.type() == QtCore.QEvent.Type.Enter or (
                    event.type() == QtCore.QEvent.Type.FocusIn and event.reason() in KEY_FOCUS):
                self.entered.emit()         # another panel or Houdini may have changed it
            self.update()
        return result


class SightController(QtCore.QObject):
    """Wires the button to the switch. ``say`` posts one line in the chat; ``launch``
    runs work off the Qt thread and ``on_main`` brings the answer back to it."""

    # The way back when ``on_main`` fails: Qt queues it to this object's thread.
    _undelivered = QtCore.Signal(object)

    def __init__(self, button, say, launch, on_main):
        super().__init__(button)
        self._button, self._say, self._launch, self._on_main = button, say, launch, on_main
        self._busy = False
        self._shown = None              # the state the button's face was last drawn from
        self._undelivered.connect(self._deliver)
        button.clicked.connect(self.click)
        button.entered.connect(self.refresh)
        self.refresh()

    def refresh(self):
        """Show the real state. Never raises: it is called from the panel's own events.
        A button being pressed keeps its face, so a click is judged by what was seen."""
        try:
            if self._button.isDown():
                return
            status = settings.status()
            state = BUSY if self._busy else state_of(status)
            resume = {PAUSED: PAUSED_NOTE, SETUP: SETUP_NOTE}.get(state, "")
            tip = "\n".join(line for line in (ABOUT, status["says"], resume, forced_note(state),
                                         FIREFLY_NOTE if status["python"] else "") if line)
            self._button.set_state(state)
            self._shown = state
            self._button.setToolTip(tip)
            self._button.setAccessibleName("Sight: %s" % {
                OFF: "off", ON: "on, looking at the viewport", SETUP: "needs setting up",
                PAUSED: "paused, not looking", BUSY: "turning on"}[state])
            self._button.setAccessibleDescription(tip)
        except Exception:  # noqa: BLE001 -- the panel goes on; the log says why
            logger.warning("the sight button could not be refreshed", exc_info=True)

    def click(self, _checked=False):
        if self._busy:
            return
        state = state_of(settings.status())
        if state != self._shown:            # the face was out of date: show the truth, change nothing
            self.refresh()
            return
        if state == SETUP:
            self._say("%s %s" % (settings.HOW, NAME_IT))
        elif state == ON:
            answer = settings.turn_off()
            if not answer["ok"]:
                self._say(answer["says"])
        else:
            self._turn_on()
        self.refresh()                      # also undoes Qt's own check toggle

    def _turn_on(self):
        self._busy = True

        def work():
            try:
                answer = settings.turn_on()
            except Exception as exc:  # noqa: BLE001 -- shown in the chat
                logger.exception("sight could not be turned on")
                answer = {"ok": False, "says": "Sight was not turned on. %s: %s" % (type(exc).__name__, exc)}
            self._hand_back(answer)
        try:
            self._launch(work)
        except Exception:
            self._busy = False
            raise

    def _hand_back(self, answer):
        """From the worker thread. The busy state ends also when ``on_main`` fails or
        times out, which may still run its job later: the answer is handled once."""
        handled = []

        def finish():
            if not handled:
                handled.append(True)
                self._turned_on(answer)
        try:
            self._on_main(finish)
        except Exception:  # noqa: BLE001 -- a busy Houdini; Qt delivers it when it is free
            logger.warning("the sight answer did not reach the panel in time", exc_info=True)
            try:
                self._undelivered.emit(finish)
            except RuntimeError:
                pass                        # the panel closed

    def _deliver(self, finish):
        finish()

    def _turned_on(self, answer):
        self._busy = False
        try:
            self.refresh()
            if not answer["ok"]:
                self._say(answer["says"])
        except RuntimeError:
            pass                            # the panel closed while the Python was starting
