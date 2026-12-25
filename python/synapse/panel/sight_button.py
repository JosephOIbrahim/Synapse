"""Sight: the footer button that switches the viewport look on and off.

The word, "on" or "off" under it, and a small glyph carry the state: a ring while
SYNAPSE is not looking, a filled disc while it is. The button shows what ``sight.settings.status()``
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


def glyph(filled: bool, px: int, color: str):
    """A ring, or a filled disc, drawn in ``color``: no font has to hold it."""
    image = QtGui.QPixmap(px * 2, px * 2)
    image.setDevicePixelRatio(2)
    image.fill(QtGui.QColor(0, 0, 0, 0))
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    stroke = max(1.0, px / 7.0)
    painter.setPen(QtGui.QPen(QtGui.QColor(color), stroke))
    painter.setBrush(QtGui.QColor(color) if filled else QtCore.Qt.BrushStyle.NoBrush)
    edge = stroke / 2.0 + 0.5
    painter.drawEllipse(QtCore.QRectF(edge, edge, px - 2 * edge, px - 2 * edge))
    painter.end()
    return image


class SightButton(c.Button):
    """The footer button. Two faces only, "Sight off" and "Sight on", so the footer's
    grid never moves: not set up and paused both read off, and the tooltip says which.
    It draws "Sight" with the state under it, smaller; ``text()`` keeps the one line.
    Its glyph follows the text color through hover, focus and disabled."""

    entered = QtCore.Signal()

    def __init__(self, scale=t.FONT_SCALE_DEFAULT, parent=None):
        super().__init__(LABELS[OFF], variant="ghost", parent=parent)
        self.setCheckable(True)
        self._looking = False
        self._px = t.scaled(t.SPACE_SM + 2, scale)
        self.setIconSize(QtCore.QSize(self._px, self._px))
        self._paint_glyph()

    def set_state(self, state):
        self._looking = state == ON
        self.setChecked(self._looking)
        self.setEnabled(state != BUSY)
        self.setText(LABELS[state])
        self._paint_glyph()

    def _paint_glyph(self):
        lit = self.hasFocus() or self.underMouse()
        icon = QtGui.QIcon(glyph(self._looking, self._px, t.TEXT_PRIMARY if lit else t.TEXT_SECONDARY))
        icon.addPixmap(glyph(self._looking, self._px, t.TEXT_DISABLED), QtGui.QIcon.Mode.Disabled)
        self.setIcon(icon)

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

    def _column_width(self):
        """The text column, wide enough for every state, so nothing moves on a click."""
        word, state = (QtGui.QFontMetrics(font) for font in self._fonts())
        return max([word.horizontalAdvance(self._lines()[0])]
                   + [state.horizontalAdvance(text) for text in STATE_WORDS])

    def label_width(self):
        """For the footer: glyph, gap and the wider of the two lines."""
        return self._px + t.SPACE_XS + self._column_width()

    def parts(self):
        """Where the glyph, the word and the state are drawn: the glyph at the left,
        centered on the two lines, the whole block centered in the cell. The state's
        line starts a little inside the word's descent, so the two read as one label."""
        word, state = (QtGui.QFontMetrics(font) for font in self._fonts())
        column = self._column_width()
        left = (self.width() - self.label_width()) // 2
        lead = state.descent() // 2
        top = (self.height() - word.height() - state.height() + lead) // 2
        x = left + self._px + t.SPACE_XS
        return (QtCore.QRect(left, (self.height() - self._px) // 2, self._px, self._px),
                QtCore.QRect(x, top, column, word.height()),
                QtCore.QRect(x, top + word.height() - lead, column, state.height()))

    def paintEvent(self, _event):
        """QPushButton cannot draw two sizes. The style still draws the cell and each
        line, so hover, focus ring, pressed and disabled are the neighbors'."""
        painter = QtWidgets.QStylePainter(self)
        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        option.text, option.icon = "", QtGui.QIcon()
        painter.drawControl(QtWidgets.QStyle.ControlElement.CE_PushButton, option)
        glyph_rect, *line_rects = self.parts()
        mode = QtGui.QIcon.Mode.Normal if self.isEnabled() else QtGui.QIcon.Mode.Disabled
        self.icon().paint(painter, glyph_rect, QtCore.Qt.AlignmentFlag.AlignCenter, mode)
        for font, text, rect in zip(self._fonts(), self._lines(), line_rects):
            painter.setFont(font)
            option.text, option.rect = text, rect
            painter.drawControl(QtWidgets.QStyle.ControlElement.CE_PushButtonLabel, option)

    def event(self, event):
        result = super().event(event)
        if event.type() in (QtCore.QEvent.Type.Enter, QtCore.QEvent.Type.Leave,
                            QtCore.QEvent.Type.FocusIn, QtCore.QEvent.Type.FocusOut):
            if event.type() == QtCore.QEvent.Type.Enter or (
                    event.type() == QtCore.QEvent.Type.FocusIn and event.reason() in KEY_FOCUS):
                self.entered.emit()         # another panel or Houdini may have changed it
            self._paint_glyph()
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
