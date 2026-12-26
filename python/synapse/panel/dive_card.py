"""The dive card: where a value comes from, drawn as a line that goes down through the networks.

``DiveCard`` draws one ``dive_words.View``. Every step is a button that goes to its node, set in
from the left by how deep its network is, so an artist sees at a glance how far down the answer
was. One thing is orange: the step that answers the question.

``Shelf`` keeps cards in the chat. The chat is one text document, so a card holds its place there
with an invisible picture of the same size, and moves with it. No Houdini in here.
"""
from __future__ import annotations

import html
import re

try:
    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtCore import Qt, Signal
except ImportError:  # pragma: no cover - Houdini ships PySide6
    from PySide2 import QtCore, QtGui, QtWidgets
    from PySide2.QtCore import Qt, Signal

from synapse.panel import dive_words as W
from synapse.panel.designsystem import fontload
from synapse.panel.designsystem import tokens as t

ORANGE = t.CHAT_ASSISTANT
_STEP = 18                      # how far in one network level goes
_RAIL = 26                      # from the card's edge to the text of a step on the top level
_DOT_Y = 17                     # the middle of a step's first line
_ZERO = "\u200b"


def soft(text: str) -> str:
    """Lets a long path or name break where a reader would break it."""
    return re.sub(r"([/_:]|\.(?!\d))(?=\w)|(?<=[a-z0-9])(?=[A-Z])", lambda m: (m.group(1) or "") + _ZERO, text)


def _font(px, scale, weight=400):
    font = QtGui.QFont()
    fontload.apply_family(font)
    font.setPixelSize(max(t.scaled(px, scale), t.FONT_FLOOR_PX))
    if weight >= 600:
        font.setBold(True)
    elif weight == 500:
        font.setWeight(QtGui.QFont.Weight.Medium)
    return font


def _text(words, px, scale, color, weight=400, parent=None, rich=False):
    label = QtWidgets.QLabel(parent)
    label.setTextFormat(Qt.TextFormat.RichText if rich else Qt.TextFormat.PlainText)
    label.setText(words if rich else soft(words))
    label.setWordWrap(True)
    label.setFont(_font(px, scale, weight))
    # The panel's own rules set a size on every label. This one's size is its own.
    label.setStyleSheet("QLabel { background: transparent; border: 0; padding: 0; color: %s; font-size: %dpx; }"
                        % (color, label.font().pixelSize()))
    label.setMinimumWidth(1)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Minimum)
    policy.setHeightForWidth(True)
    label.setSizePolicy(policy)
    return label


def _shown(rgb):
    """A linear color, as the viewport shows it: brighter in the darks, and cut off at white."""
    out = []
    for c in rgb:
        c = min(max(float(c), 0.0), 1.0)
        out.append(int(round(255 * (12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055))))
    return QtGui.QColor(*out)


class Swatch(QtWidgets.QWidget):
    """A color, or the two ends of a range of colors."""

    def __init__(self, color, scale, parent=None):
        super().__init__(parent)
        self.color = color
        side = t.scaled(16, scale)
        self.setFixedSize(side * 2 if color.high else side, side)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        box = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        fill = QtGui.QBrush(_shown(self.color.low))
        if self.color.high:
            fade = QtGui.QLinearGradient(box.topLeft(), box.topRight())
            fade.setColorAt(0, _shown(self.color.low))
            fade.setColorAt(1, _shown(self.color.high))
            fill = QtGui.QBrush(fade)
        p.setBrush(fill)
        p.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 60), 1))
        p.drawRoundedRect(box, box.height() / 4, box.height() / 4)


class _Press(QtWidgets.QAbstractButton):
    """A button as tall as the words in it need."""

    def __init__(self, scale, parent=None):
        super().__init__(parent)
        self.scale = scale
        # Houdini's own style gives its buttons no focus, so it is set by hand.
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self.layout().totalHeightForWidth(width) if self.layout() else 0

    def sizeHint(self):
        return self.layout().totalSizeHint() if self.layout() else QtCore.QSize(1, 1)

    def minimumSizeHint(self):
        return QtCore.QSize(1, 1)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
        elif event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.focusNextPrevChild(event.key() == Qt.Key.Key_Down)
        else:
            super().keyPressEvent(event)

    def _ground(self, p, box, rest=None):
        """What is behind it: pressed, pointed at, or reached with the keyboard."""
        fill = t.BORDER if self.isDown() else t.RAISED if self.underMouse() and self.isEnabled() else rest
        r = t.scaled(t.RADIUS_MD, min(self.scale, 1.4))
        p.setPen(Qt.PenStyle.NoPen)
        if fill is not None:
            p.setBrush(fill if isinstance(fill, QtGui.QColor) else QtGui.QColor(fill))
            p.drawRoundedRect(box, r, r)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QtGui.QPen(QtGui.QColor(t.SIGNAL), 1.5))
            p.drawRoundedRect(box.adjusted(1, 1, -1, -1), r, r)


class StepRow(_Press):
    """One node on the line."""

    def __init__(self, row, scale, *, above=None, below=None, cut="", after_cut=False, parent=None):
        super().__init__(scale, parent)
        self.row, self.above, self.below, self.cut, self.after_cut = row, above, below, cut, after_cut
        self.step, self.tight = float(_STEP), False
        self.setAccessibleName(W.row_says(row, cut))
        self.setAccessibleDescription("Go to %s" % row.path)
        self.setToolTip("%s\nClick to go to this node" % row.path)
        self._lay = QtWidgets.QVBoxLayout(self)
        self._lay.setSpacing(t.scaled(3, scale))
        strong = row.origin and not row.hollow
        quiet = after_cut or row.hollow
        head = "<span style='color:%s;font-weight:600'>%s</span>" % (
            ORANGE if strong else t.TEXT_SECONDARY if quiet else t.TEXT_BRIGHT, html.escape(soft(row.name)))
        if row.kind:
            head += "&nbsp; <span style='color:%s'>%s</span>" % (t.TEXT_SECONDARY, html.escape(row.kind))
        if row.hop:
            self._lay.addWidget(_text(row.hop, 11, scale, t.TEXT_TERTIARY))
        self._head = _text(head, 14 if strong else 13, scale, t.TEXT_PRIMARY, rich=True)
        self._lay.addWidget(self._head)
        said = " · ".join(b for b in (row.did, "inside a locked asset" if row.locked else "") if b)
        if said:
            self._lay.addWidget(_text(said, 12, scale, t.TEXT_PRIMARY if strong else t.TEXT_SECONDARY))
        if row.value:
            self._lay.addWidget(self._value(scale))
        if row.proof:
            self._lay.addWidget(_text(row.proof, 11, scale, t.TEXT_SECONDARY if strong else t.TEXT_TERTIARY))
        if cut:
            self._lay.addSpacing(t.scaled(10, scale))
            self._lay.addWidget(_text(cut, 12, scale, ORANGE, 500))
        self._place()

    def _value(self, scale):
        box = QtWidgets.QWidget(self)
        box.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        flow = _Flow(box, t.scaled(6, scale))
        row = self.row
        change = row.before and row.before != row.value
        for color, words in (((row.colors[0], row.before),) if change else ()) + ((row.colors[1], row.value),):
            if words is row.value and change:
                flow.addWidget(_word("\u2192", scale, t.TEXT_TERTIARY, box))
            if color:
                flow.addWidget(Swatch(color, scale, box))
            last = words is row.value
            flow.addWidget(_word(words, scale, t.TEXT_BRIGHT if last else t.TEXT_SECONDARY, box))
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        box.setSizePolicy(policy)
        return box

    def _x(self, level):
        return t.scaled(12, self.scale) + level * self.step

    def _place(self):
        s, pad = self.scale, t.scaled(9, self.scale)
        top = pad + t.scaled(9, s) if self._rises() else pad
        self._lay.setContentsMargins(int(self._x(self.row.level)) + t.scaled(_RAIL - 8, s), top, t.scaled(2 if self.tight else 8, s), pad)

    def _rises(self):
        """The line comes back up from a deeper network, so it needs room above the words."""
        return self.above is not None and self.above > self.row.level

    def set_step(self, step, tight=False):
        if (step, tight) != (self.step, self.tight):
            self.step, self.tight = step, tight
            self._place()

    def _dot_y(self):
        # On the line of the name, under the words that say how the line gets here.
        return self._head.y() + QtGui.QFontMetricsF(self._head.font()).height() / 2

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        s, x, y = self.scale, self._x(self.row.level), self._dot_y()
        strong = self.row.origin and not self.row.hollow
        left = x - t.scaled(11, s)
        wash = QtGui.QColor(ORANGE)
        wash.setAlpha(20)
        self._ground(p, QtCore.QRectF(left, 1, self.width() - left, self.height() - 2), wash if strong else None)
        line = QtGui.QPen(QtGui.QColor(t.TEXT_TERTIARY), max(1.4, 1.4 * s))
        line.setCapStyle(Qt.PenCapStyle.FlatCap)
        faint = QtGui.QPen(line)
        faint.setStyle(Qt.PenStyle.DotLine)
        p.setBrush(Qt.BrushStyle.NoBrush)
        r = t.scaled(6 if strong else 4, s)
        if self.above is not None:
            p.setPen(faint if self.after_cut else line)
            start = self._x(self.above)
            path = QtGui.QPainterPath(QtCore.QPointF(start, 0))
            if start == x:
                path.lineTo(x, y - r)
            elif self._rises():
                turn = min(t.scaled(6, s), (start - x) / 2)
                path.quadTo(start, turn, start - turn, turn)
                path.lineTo(x + turn, turn)
                path.quadTo(x, turn, x, 2 * turn)
                path.lineTo(x, y - r)
            else:
                turn = min(y, t.scaled(12, s), x - start)
                path.lineTo(start, y - turn)
                path.quadTo(start, y, start + turn, y)
                path.lineTo(x - r, y)
            p.drawPath(path)
        if self.below:
            stop = self.height()
            if self.cut:                            # the line ends here, in plain sight
                stop = y + r + t.scaled(20, s)
                p.setPen(QtGui.QPen(QtGui.QColor(ORANGE), line.widthF()))
                bar = t.scaled(6, s)
                p.drawLine(QtCore.QPointF(x - bar, stop), QtCore.QPointF(x + bar, stop))
            p.setPen(line)
            p.drawLine(QtCore.QPointF(x, y + r), QtCore.QPointF(x, stop))
        ink = QtGui.QColor(ORANGE if strong else t.TEXT_SECONDARY)
        if strong:
            halo = QtGui.QColor(ORANGE)
            halo.setAlpha(60)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(QtCore.QPointF(x, y), r + t.scaled(4, s), r + t.scaled(4, s))
        p.setPen(QtGui.QPen(ink, line.widthF()))
        p.setBrush(QtGui.QColor(t.SURFACE) if self.row.hollow or self.after_cut else ink)
        p.drawEllipse(QtCore.QPointF(x, y), r, r)


def _word(words, scale, color, parent):
    """A value. It breaks into lines only when it is wider than the card."""
    label = _text(words, 13, scale, color, 500, parent)
    policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Preferred)
    policy.setHeightForWidth(True)
    label.setSizePolicy(policy)
    return label


class _Flow(QtWidgets.QLayout):
    """Left to right, and on to the next line when the card is narrow."""

    def __init__(self, parent, gap):
        super().__init__(parent)
        self._items, self._gap = [], gap
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._lay(QtCore.QRect(0, 0, width, 0), False)

    def sizeHint(self):
        return QtCore.QSize(1, self.heightForWidth(10000))

    def minimumSize(self):
        return QtCore.QSize(1, 1)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._lay(rect, True)

    @staticmethod
    def _natural(item):
        label = item.widget()
        if isinstance(label, QtWidgets.QLabel):
            size = label.fontMetrics().size(0, label.text())
            return QtCore.QSize(size.width() + 2, max(size.height(), label.fontMetrics().height()))
        return label.size() if label is not None else item.sizeHint()

    def _lay(self, rect, move):
        x, y, tall, line = rect.x(), rect.y(), 0, []

        def settle():
            for item, at, size in line:
                if move:
                    item.setGeometry(QtCore.QRect(QtCore.QPoint(at, y + (tall - size.height()) // 2), size))
        for item in self._items:
            size = self._natural(item)
            if line and x + size.width() > rect.right() + 1:
                settle()
                x, y, tall, line = rect.x(), y + tall + self._gap // 2, 0, []
            if size.width() > rect.width() and isinstance(item.widget(), QtWidgets.QLabel):
                size = QtCore.QSize(max(rect.width(), 1), item.widget().heightForWidth(max(rect.width(), 1)))
            line.append((item, x, size))
            x += size.width() + self._gap
            tall = max(tall, size.height())
        settle()
        return y + tall - rect.y()


class _Line(_Press):
    """One line of a list. It goes to its node when it names one."""

    def __init__(self, item, scale, parent=None):
        super().__init__(scale, parent)
        self.path = item.path
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(t.scaled(8, scale), t.scaled(4, scale), t.scaled(8, scale), t.scaled(4, scale))
        lay.addWidget(_text(item.text, 12, scale, t.TEXT_SECONDARY))
        self.setAccessibleName(item.text)
        if item.path:
            self.setAccessibleDescription("Go to %s" % item.path)
            self.setToolTip("%s\nClick to go to this node" % item.path)
        else:
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.setEnabled(False)

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        self._ground(p, QtCore.QRectF(self.rect()))


class _Move(_Line):
    """What the artist can do about it, with a bar beside it."""

    def __init__(self, item, scale, parent=None):
        super().__init__(item, scale, parent)
        lay = self.layout()
        lay.setContentsMargins(t.scaled(22, scale), t.scaled(12, scale), t.scaled(14, scale), t.scaled(12, scale))
        lay.setSpacing(t.scaled(3, scale))
        old = lay.takeAt(0).widget()
        old.setParent(None)
        old.deleteLater()
        lay.addWidget(_text("Your next move", 11, scale, ORANGE, 500))
        lay.addWidget(_text(item.text, 13, scale, t.TEXT_BRIGHT))
        self.setAccessibleName("Your next move: %s" % item.text)

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        self._ground(p, QtCore.QRectF(self.rect()), QtGui.QColor(t.RAISED))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(ORANGE))
        gap = t.scaled(10, self.scale)
        p.drawRoundedRect(QtCore.QRectF(t.scaled(6, self.scale), gap, t.scaled(3, self.scale), self.height() - 2 * gap), 1.5, 1.5)


class _Fold(_Press):
    """The title of a list that opens and closes."""

    def __init__(self, title, count, scale, parent=None):
        super().__init__(scale, parent)
        self.title, self.count_ = title, count
        self.setCheckable(True)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(t.scaled(24, scale), t.scaled(6, scale), t.scaled(8, scale), t.scaled(6, scale))
        lay.addWidget(_text("%s  %d" % (title, count), 12, scale, t.TEXT_SECONDARY, 500))
        self.toggled.connect(self._said)
        self._said(False)

    def _said(self, is_open):
        self.setAccessibleName("%s, %s. %s" % (self.title, W.count(self.count_, "line"), "Open" if is_open else "Closed"))
        self.setAccessibleDescription("Press to %s the list" % ("close" if is_open else "open"))
        self.update()

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        self._ground(p, QtCore.QRectF(self.rect()))
        s, x, y = self.scale, t.scaled(12, self.scale), self.height() / 2
        a = t.scaled(4, s)
        pen = QtGui.QPen(QtGui.QColor(t.TEXT_SECONDARY), max(1.5, 1.5 * s))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        points = ((x - a, y - a / 2), (x, y + a / 2), (x + a, y - a / 2)) if self.isChecked() else ((x - a / 2, y - a), (x + a / 2, y), (x - a / 2, y + a))
        p.drawPolyline(QtGui.QPolygonF([QtCore.QPointF(*xy) for xy in points]))


class DiveCard(QtWidgets.QWidget):
    """One answer. ``node_clicked`` carries the path of the node to go to."""
    node_clicked = Signal(str)
    copied = Signal()
    height_changed = Signal()

    def __init__(self, view, scale=1.0, parent=None):
        super().__init__(parent)
        self.view, self.scale, self.rows = view, scale, []
        self.setObjectName("DiveCard")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAccessibleName(view.headline)
        self.setAccessibleDescription(W.text(view))
        s = scale
        self._lay = lay = QtWidgets.QVBoxLayout(self)
        lay.setSpacing(0)
        title = _text(self._headline(), 17, s, t.TEXT_BRIGHT, 600, rich=True)
        title.setAccessibleName(view.headline)
        lay.addWidget(title)
        if view.more:
            lay.addSpacing(t.scaled(6, s))
            lay.addWidget(_text(view.more, 13, s, t.TEXT_SECONDARY))
        if view.kind == "model":
            from synapse.panel import dive_model_card
            dive_model_card.add(self, view)
        if view.move:
            lay.addSpacing(t.scaled(t.SPACE_MD, s))
            move = _Move(view.move, s)
            self._goes(move, view.move.path)
            lay.addWidget(move)
        if view.rows:
            lay.addSpacing(t.scaled(t.SPACE_MD, s))
            for i, row in enumerate(view.rows):
                line = StepRow(row, s, above=view.rows[i - 1].level if i else None, below=i + 1 < len(view.rows),
                               cut=view.stop_says if i == view.stop and i + 1 < len(view.rows) else "",
                               after_cut=view.stop is not None and i == view.stop + 1)
                self._goes(line, row.path)
                self.rows.append(line)
                lay.addWidget(line)
        for section in view.sections:
            self._section(section)
        self._end()

    def _headline(self):
        """The answer, with the name it turns on in the color of its step."""
        said = html.escape(soft(self.view.headline))
        star = next((r for r in self.view.rows if r.origin and not r.hollow), None)
        if star is None or self.view.kind == "reach":
            return said
        name = html.escape(soft(star.name))
        at = [m.start() for m in re.finditer(r"(?<![\w/\u200b])%s(?![\w])" % re.escape(name), said)]
        if not at:
            return said
        where = at[-1] if self.view.kind == "why" else at[0]
        after = said.find(" from ") if " from " in said else said.find(" by ")
        where = next((i for i in at if i > after), where) if self.view.kind == "trace" else where
        return "%s<span style='color:%s'>%s</span>%s" % (said[:where], ORANGE, name, said[where + len(name):])

    def _goes(self, button, path):
        if path:
            button.clicked.connect(lambda _=False, p=path: self.node_clicked.emit(p))

    def _section(self, section):
        s = self.scale
        self._lay.addSpacing(t.scaled(t.SPACE_MD if section.open else t.SPACE_SM, s))
        body = QtWidgets.QWidget(self)
        inner = QtWidgets.QVBoxLayout(body)
        inner.setContentsMargins(t.scaled(16 if not section.open else 0, s), 0, 0, 0)
        inner.setSpacing(0)
        for item in section.items:
            line = _Line(item, s)
            self._goes(line, item.path)
            inner.addWidget(line)
        if section.open:
            title = _text(section.title, 12, s, t.TEXT_PRIMARY, 500)
            title.setContentsMargins(t.scaled(8, s), 0, 0, t.scaled(2, s))
            self._lay.addWidget(title)
        else:
            fold = _Fold(section.title, len(section.items), s)
            body.setVisible(False)

            def turn(is_open, body=body):
                body.setVisible(is_open)
                self.height_changed.emit()
            fold.toggled.connect(turn)
            self._lay.addWidget(fold)
        self._lay.addWidget(body)

    def _end(self):
        s = self.scale
        self._lay.addSpacing(t.scaled(t.SPACE_MD, s))
        row = self._foot = QtWidgets.QHBoxLayout()
        row.setSpacing(t.scaled(8, s))
        row.addWidget(_text(self.view.foot, 11, s, t.TEXT_TERTIARY), 1)
        self.copy = QtWidgets.QPushButton("Copy")
        self.copy.setObjectName("DiveCopy")
        self.copy.setFont(_font(12, s, 500))
        self.copy.setStyleSheet(
            "QPushButton { background: transparent; color: %s; border: 1px solid %s; border-radius: %dpx; padding: %dpx %dpx; font-size: %dpx; }"
            "QPushButton:hover { background: %s; color: %s; } QPushButton:focus { border-color: %s; }" % (
                t.TEXT_PRIMARY, t.BORDER_STRONG, t.scaled(6, s), t.scaled(4, s), t.scaled(12, s), self.copy.font().pixelSize(),
                t.RAISED, t.TEXT_BRIGHT, t.SIGNAL))
        self.copy.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.copy.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy.setAccessibleName("Copy this answer as text")
        self.copy.clicked.connect(self._copy)
        row.addWidget(self.copy, 0, Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft)
        self._lay.addLayout(row)

    def _copy(self):
        QtWidgets.QApplication.clipboard().setText(W.text(self.view))
        self.copy.setText("Copied")
        QtCore.QTimer.singleShot(1600, self, lambda: self.copy.setText("Copy"))
        self.copied.emit()

    # -- size --------------------------------------------------------------------

    def _fit(self, width):
        """Less air and smaller steps when the panel is narrow for its text size."""
        s = self.scale
        side = t.scaled(20, s) if width > 420 * s else t.scaled(12, s)
        tight = width < 200 * s                 # large text in a narrow panel
        side = t.scaled(6, s) if tight else side
        self._lay.setContentsMargins(side, t.scaled(18, s), side, t.scaled(14, s))
        deepest = max((r.row.level for r in self.rows), default=0)
        room = max(width - 2 * side, 1) * (0.08 if tight else 0.24)
        step = min(float(t.scaled(_STEP, s)), room / deepest) if deepest else float(t.scaled(_STEP, s))
        for row in self.rows:
            row.set_step(step, tight)
        ways = QtWidgets.QBoxLayout.Direction
        self._foot.setDirection(ways.TopToBottom if tight else ways.LeftToRight)

    def height_at(self, width):
        self._fit(width)
        self._lay.invalidate()
        self._lay.activate()
        return max(self._lay.totalHeightForWidth(width), 1)

    def set_width(self, width):
        self.setFixedSize(width, self.height_at(width))
        self._lay.activate()

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        p.setBrush(QtGui.QColor(t.SURFACE))
        p.setPen(QtGui.QPen(QtGui.QColor(t.BORDER), 1))
        r = t.scaled(t.RADIUS_CARD, min(self.scale, 1.4))
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), r, r)


# -- in the chat ------------------------------------------------------------------------

_PLACE = "synapse:dive-%d"
#: Past this many the oldest card turns into its text. The answer stays, the drawing goes.
MOST_CARDS = 12


class Shelf(QtCore.QObject):
    """The cards in one chat. The chat owns it, so both go together."""

    def __init__(self, chat):
        super().__init__(chat)
        self.chat, self.cards, self._next, self._busy = chat, {}, 0, False
        self._soon = QtCore.QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(0)
        self._soon.timeout.connect(self.settle)
        chat.verticalScrollBar().valueChanged.connect(self.place)
        chat.horizontalScrollBar().valueChanged.connect(self.place)
        chat.document().documentLayout().documentSizeChanged.connect(lambda _size: self._soon.start())
        chat.viewport().installEventFilter(self)

    def eventFilter(self, thing, event):
        if event.type() == QtCore.QEvent.Type.Resize:
            self._soon.start()
        return False

    def add(self, view, signed):
        """Put a card at the end of the chat."""
        from synapse.panel.message_formatter import TrustedHtml
        chat, self._next = self.chat, self._next + 1
        name = _PLACE % self._next
        blank = QtGui.QImage(1, 1, QtGui.QImage.Format.Format_ARGB32)
        blank.fill(0)
        chat.document().addResource(QtGui.QTextDocument.ResourceType.ImageResource, QtCore.QUrl(name), blank)
        chat._flush_pending_formats()
        chat.append_synapse_message(TrustedHtml("<img src='%s' width='40' height='40'>" % name), signed=signed)
        chat._flush_pending_formats()
        card = DiveCard(view, getattr(chat, "font_scale", 1.0), chat.viewport())
        card.node_clicked.connect(chat.node_clicked.emit)
        card.height_changed.connect(self.settle)
        self.cards[name] = card
        self._thin()
        self.settle()
        if name not in self.cards:                  # the chat didn't take the place: the words still count
            chat.append_synapse_message(W.text(view), signed=signed)
            return None
        card.show()
        chat._scroll_to_bottom()
        return card

    def _places(self):
        """Where each card's place is in the text: ``{name: position}``."""
        found, block = {}, self.chat.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                piece = it.fragment()
                if piece.isValid() and piece.charFormat().isImageFormat():
                    name = piece.charFormat().toImageFormat().name()
                    if name in self.cards:
                        found[name] = piece.position()
                it += 1
            block = block.next()
        return found

    def _drop(self, name):
        card = self.cards.pop(name)
        card.hide()
        card.deleteLater()

    def _thin(self):
        while len(self.cards) > MOST_CARDS:
            name = next(iter(self.cards))
            at, view = self._places().get(name), self.cards[name].view
            if at is not None:
                cursor = QtGui.QTextCursor(self.chat.document())
                cursor.setPosition(at)
                cursor.setPosition(at + 1, QtGui.QTextCursor.MoveMode.KeepAnchor)
                cursor.insertText(W.text(view), QtGui.QTextCharFormat())
            self._drop(name)

    def _box(self, at):
        """The place as a rectangle of the document."""
        doc = self.chat.document()
        block = doc.findBlock(at)
        area = doc.documentLayout().blockBoundingRect(block)
        line = block.layout().lineForTextPosition(at - block.position())
        if not line.isValid():
            return None
        x = line.cursorToX(at - block.position())
        x = x[0] if isinstance(x, tuple) else x
        return QtCore.QPointF(area.x() + x, area.y() + line.y() + line.ascent())

    def settle(self):
        """Give every place the size of its card, then move the cards there."""
        if self._busy or not self.cards:
            return
        self._busy = True
        try:
            places, doc = self._places(), self.chat.document()
            for name in [n for n in self.cards if n not in places]:
                self._drop(name)                    # the chat was cleared or drawn again
            wide = min(self.chat.viewport().width(), doc.textWidth() if doc.textWidth() > 0 else 1e6)
            for name, at in places.items():
                card, box = self.cards[name], self._box(at)
                if box is None:
                    continue
                scale = getattr(self.chat, "font_scale", 1.0)
                if scale != card.scale:
                    card = self._again(name, scale)
                width = max(int(wide - box.x() - max(doc.documentMargin(), 4)), 120)
                if (width, card.scale) != getattr(card, "_was", None) or card.height() != card.height_at(width):
                    card._was = (width, card.scale)
                    card.set_width(width)
                cursor = QtGui.QTextCursor(doc)
                cursor.setPosition(at)
                cursor.setPosition(at + 1, QtGui.QTextCursor.MoveMode.KeepAnchor)
                shape = cursor.charFormat().toImageFormat()
                if (shape.width(), shape.height()) != (width, card.height()):
                    shape.setWidth(width)
                    shape.setHeight(card.height())
                    shape.setName(name)
                    cursor.setCharFormat(shape)
        finally:
            self._busy = False
        self.place()

    def _again(self, name, scale):
        """The same answer at another text size."""
        old = self.cards[name]
        card = DiveCard(old.view, scale, self.chat.viewport())
        card.node_clicked.connect(self.chat.node_clicked.emit)
        card.height_changed.connect(self.settle)
        self.cards[name] = card
        old.hide()
        old.deleteLater()
        card.show()
        return card

    def place(self, *_):
        if self._busy:
            return
        up, left = self.chat.verticalScrollBar().value(), self.chat.horizontalScrollBar().value()
        for name, at in self._places().items():
            box, card = self._box(at), self.cards[name]
            if box is not None:
                card.move(int(box.x() - left), int(box.y() - up - card.height()))


def shelf(chat):
    """The chat's own shelf, made on the first card."""
    got = getattr(chat, "_dive_shelf", None)
    if got is None:
        got = chat._dive_shelf = Shelf(chat)
    return got


__all__ = ["Shelf", "shelf", "DiveCard", "StepRow", "Swatch", "soft"]
