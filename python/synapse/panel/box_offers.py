"""What an empty prompt box offers: the scene in a few words, the first step, then up to two more.

The first step is the box's one coral control. It gives way to a coral Send as soon as something is typed.
What there is to offer comes from ``welcome_offer.choose``; this only draws it.
"""
from __future__ import annotations

from .designsystem import components as c, tokens as t
from .inset_footer import set_as_word, word_width

QtCore, QtGui, QtWidgets = c.QtCore, c.QtGui, c.QtWidgets


class BoxOffers(QtCore.QObject):
    """Labels and buttons that stand on the box itself, so a click beside them still lands in the text."""

    chosen = QtCore.Signal(str)

    def __init__(self, box, scale=t.FONT_SCALE_DEFAULT):
        super().__init__(box)
        self._box, self._scale = box, scale
        self._offers, self._scene = (), ""
        self.on, self.held = False, False       # the conversation is empty; another control is the next step
        self.buttons = []               # first offer first
        self._focus = None              # the line whose button had the focus before it was made again
        self.scene = c.label("", role="body", scale=scale, parent=box)
        self.scene.setObjectName("DsBoxScene")
        self.scene.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.scene.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.scene.hide()

    def set_offers(self, offers, scene=""):
        """``offers`` have a text, a line that a press sends and a tip. True when something changed."""
        offers = tuple(offers)
        if (offers, scene) == (self._offers, self._scene):
            return False
        held = next((b.property("line") for b in self.buttons if b.hasFocus()), None)
        for button in self.buttons:
            button.hide()
            button.deleteLater()
        self._offers, self._scene, self.buttons = offers, scene, []
        for offer in offers:
            button = QtWidgets.QPushButton(offer.text, self._box)
            set_as_word(button, self._scale)
            if not self.buttons:
                button.setObjectName("DsNextStep")
                font = button.font()
                font.setWeight(QtGui.QFont.Weight.Medium)
                button.setFont(font)
            button.setProperty("line", offer.line)
            button.setAccessibleName(offer.text)
            button.setAccessibleDescription(offer.tip)
            button.setToolTip(offer.tip)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.hide()
            button.clicked.connect(lambda _=False, line=offer.line: self.chosen.emit(line))
            self.buttons.append(button)
        self._focus = held
        return True

    def place(self, left, top, width, bottom):
        """Fill the space above ``bottom`` from below, and never above ``top``. The first step comes
        first, then the others, then the name of the scene. What has no room stays hidden."""
        row = t.scaled(t.FOOTER_LINE_HEIGHT, self._scale)
        gap, room = t.scaled(t.SPACE_SM, self._scale), bottom - top
        pad = t.scaled(t.SPACE_SM, self._scale)
        shown = []
        if self.on and not self.held and self.buttons and room >= row:
            wide = [min(width, word_width(b, self._scale)) for b in self.buttons]
            wide[0] = min(width, wide[0] + t.scaled(t.SPACE_SM, self._scale))      # filled, so a wider margin
            if sum(wide) + gap * len(wide) <= width:        # all on one line
                x = left
                for button, w in zip(self.buttons, wide):
                    shown.append((button, x, bottom - row, w))
                    x += w + gap
                y = bottom - row
            else:
                lines = 1
                while lines < len(wide) and row * (lines + 1) + pad <= room:
                    lines += 1
                y = bottom - row * lines - (pad // 2 if lines > 1 else 0)
                for i, (button, w) in enumerate(zip(self.buttons[:lines], wide)):
                    # The others are words, set so that the word starts on the first step's edge.
                    shown.append((button, left - (pad if i else 0), y + i * row + (pad // 2 if i else 0), w))
            name = self.scene.fontMetrics().height()
            if self._scene and y - gap - name >= top:
                self.scene.setText(self.scene.fontMetrics().elidedText(
                    self._scene, QtCore.Qt.TextElideMode.ElideMiddle, width))
                self.scene.setGeometry(left, y - gap - name, width, name)
                shown.append((self.scene, None, None, None))
        for widget, x, y, w in shown:
            if x is not None:
                widget.setGeometry(x, y, w, row)
                offer = self._offers[self.buttons.index(widget)]
                inner = w - 2 * pad if widget is not self.buttons[0] else w - 3 * pad
                widget.setText(widget.fontMetrics().elidedText(
                    offer.text, QtCore.Qt.TextElideMode.ElideRight, inner))
        visible = {id(item[0]) for item in shown}
        for widget in (self.scene, *self.buttons):
            widget.setVisible(id(widget) in visible)
            if self._focus is not None and widget.property("line") == self._focus and widget.isVisible():
                widget.setFocus()
                self._focus = None
