"""The part of a dive card that is about a model: its tensors beside the node's, or the nodes that
use one. The rest of the card is ``dive_card``'s. Orange is only what doesn't fit."""
from __future__ import annotations

import html

from synapse.panel import dive_card as C
from synapse.panel import dive_model_words as MW
from synapse.panel.designsystem import tokens as t

Qt, QtCore, QtGui, QtWidgets = C.Qt, C.QtCore, C.QtGui, C.QtWidgets


def add(card, view) -> None:
    """Puts the tables, or the list of nodes, at the end of ``card`` as it is so far."""
    s = card.scale
    for i, table in enumerate(view.tables):
        card._lay.addSpacing(t.scaled(t.SPACE_MD if not i else t.SPACE_SM, s))
        card._lay.addWidget(TensorTable(table, s, card))
    if view.uses:
        card._lay.addSpacing(t.scaled(t.SPACE_MD, s))
        for use in view.uses:
            row = UseRow(use, s)
            card._goes(row, use.path)
            card._lay.addWidget(row)


def _cell(cell, scale):
    """"N × 3 float32", and under it what arrives."""
    paint = lambda part, plain: C.ORANGE if part in cell.wrong else plain
    words = []
    if cell.shape:
        words.append("<span style='color:%s;font-weight:600'>%s</span>" % (paint("shape", t.TEXT_BRIGHT), html.escape(C.soft(cell.shape))))
    if cell.type:
        words.append("<span style='color:%s'>%s</span>" % (paint("type", t.TEXT_SECONDARY), html.escape(cell.type)))
    out = [C._text(" ".join(words), 13, scale, t.TEXT_BRIGHT, rich=True)] if words else []
    if cell.arrives:
        out.append(C._text(cell.arrives, 11, scale, paint("arrives", t.TEXT_SECONDARY)))
    return out


class _Side(QtWidgets.QWidget):
    """One half of a line, as tall as its words need."""

    def __init__(self, labels, scale, parent=None):
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(t.scaled(2, scale))
        for label in labels:
            lay.addWidget(label)
        lay.addStretch(1)
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)


class TensorTable(QtWidgets.QWidget):
    """Model on the left, node on the right, one line for each tensor."""

    def __init__(self, table, scale, parent=None):
        super().__init__(parent)
        self.table, self.scale, self.lines = table, scale, []
        policy = QtWidgets.QSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.setAccessibleName(" ".join(MW.line_says(line, table.heads) for line in table.lines))
        right = any(line.node.shape or line.node.arrives for line in table.lines)
        grid = QtWidgets.QGridLayout(self)
        pad = t.scaled(12, scale)
        grid.setContentsMargins(pad, t.scaled(10, scale), pad, t.scaled(10, scale))
        grid.setHorizontalSpacing(t.scaled(16, scale))
        grid.setVerticalSpacing(0)
        grid.setColumnStretch(0, 1)
        if right:
            grid.setColumnStretch(1, 1)
        for column, head in enumerate(table.heads if right else table.heads[:1]):
            grid.addWidget(C._text(head, 11, scale, t.TEXT_TERTIARY, 500), 0, column)
        row = 1
        for line in table.lines:
            title = C._text(line.title, 11, scale, t.TEXT_SECONDARY)
            title.setContentsMargins(0, t.scaled(9 if row == 1 else 18, scale), 0, t.scaled(2, scale))
            grid.addWidget(title, row, 0, 1, 2 if right else 1)
            grid.addWidget(_Side(_cell(line.model, scale), scale), row + 1, 0)
            if right:
                grid.addWidget(_Side(_cell(line.node, scale), scale), row + 1, 1)
            self.lines.append(title)
            row += 2

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        r = t.scaled(t.RADIUS_MD, min(self.scale, 1.4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        thin = QtGui.QColor(t.TEXT_TERTIARY)
        thin.setAlpha(80)                       # the panel's own border color can't be seen on a card
        p.setPen(QtGui.QPen(thin, 1))
        p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), r, r)
        for title in self.lines[1:]:
            y = title.y() + t.scaled(9, self.scale) + 0.5
            p.drawLine(QtCore.QPointF(t.scaled(12, self.scale), y), QtCore.QPointF(self.width() - t.scaled(12, self.scale), y))


class UseRow(C._Press):
    """A node of the scene, the file it uses, and what is wrong with the two together."""

    def __init__(self, use, scale, parent=None):
        super().__init__(scale, parent)
        self.setAccessibleName(MW.use_says(use))
        self.setAccessibleDescription("Go to %s" % use.path)
        self.setToolTip("%s\nClick to go to this node" % use.path)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(t.scaled(12, scale), t.scaled(8, scale), t.scaled(8, scale), t.scaled(8, scale))
        lay.setSpacing(t.scaled(3, scale))
        if use.place:
            lay.addWidget(C._text("inside " + use.place, 11, scale, t.TEXT_TERTIARY))
        head = "<span style='color:%s;font-weight:600'>%s</span>&nbsp; <span style='color:%s'>%s</span>" % (
            t.TEXT_BRIGHT, html.escape(C.soft(use.name)), t.TEXT_SECONDARY, html.escape(use.kind))
        lay.addWidget(C._text(head, 13, scale, t.TEXT_PRIMARY, rich=True))
        if use.file:
            lay.addWidget(C._text(use.file, 12, scale, t.TEXT_SECONDARY))
        lay.addWidget(C._text(use.says, 12, scale, C.ORANGE if use.wrong else t.TEXT_SECONDARY))

    def paintEvent(self, _event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        self._ground(p, QtCore.QRectF(self.rect()))


__all__ = ["TensorTable", "UseRow", "add"]
