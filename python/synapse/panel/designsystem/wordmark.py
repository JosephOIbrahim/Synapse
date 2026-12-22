"""The SYNAPSE welcome logo: filled sans-serif letters drawn from local outlines."""

import re

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # pragma: no cover - Qt5 host fallback
    from PySide2 import QtCore, QtGui, QtWidgets

from . import tokens as t


# S Y N A P S E, the same outlines as assets/synapse-wordmark.svg, so the panel
# and the README share their letters and no font has to be present to draw it.
_OUTLINES = (
    ("M52.83 27.19Q52.35 22.73 48.82 20.24Q45.3 17.75 39.67 17.75"
     "Q35.72 17.75 32.89 18.94Q30.06 20.14 28.56 22.18Q27.06 24.23 27.02 26.85"
     "Q27.02 29.03 28.03 30.64Q29.03 32.24 30.77 33.35Q32.51 34.45 34.62 35.2"
     "Q36.74 35.95 38.89 36.47L45.43 38.1Q49.39 39.02 53.05 40.59"
     "Q56.72 42.16 59.63 44.55Q62.55 46.93 64.25 50.31Q65.95 53.68 65.95 58.22"
     "Q65.95 64.35 62.82 69.01Q59.68 73.66 53.77 76.27Q47.85 78.88 39.47 78.88"
     "Q31.32 78.88 25.34 76.35Q19.35 73.83 15.99 68.99Q12.64 64.15 12.36 57.19H24.81"
     "Q25.08 60.84 27.06 63.26Q29.03 65.68 32.22 66.88Q35.41 68.07 39.36 68.07"
     "Q43.49 68.07 46.61 66.82Q49.73 65.58 51.5 63.35Q53.27 61.11 53.31 58.11"
     "Q53.27 55.39 51.7 53.6Q50.14 51.81 47.32 50.6Q44.51 49.39 40.76 48.43"
     "L32.82 46.39Q24.19 44.17 19.2 39.65Q14.2 35.14 14.2 27.64Q14.2 21.47 17.56 16.83"
     "Q20.92 12.19 26.72 9.62Q32.51 7.05 39.84 7.05Q47.27 7.05 52.88 9.62"
     "Q58.49 12.19 61.69 16.74Q64.9 21.3 65 27.19Z"),
    ("M85.87 8H100.16L117.24 38.89H117.92L135 8H149.28L123.88 51.77V77.82H111.27V51.77"
     "Z"),
    ("M229.1 8V77.82H217.85L184.95 30.26H184.37V77.82H171.72V8H183.04L215.9 55.59"
     "H216.52V8Z"),
    ("M265.24 77.82H251.74L276.32 8H291.93L316.55 77.82H303.05L284.4 22.32H283.85Z"
     "M265.68 50.44H302.5V60.6H265.68Z"),
    ("M339.19 77.82V8H365.37Q373.42 8 378.89 11Q384.36 14 387.17 19.23"
     "Q389.99 24.47 389.99 31.11Q389.99 37.83 387.16 43.05Q384.33 48.26 378.81 51.24"
     "Q373.28 54.23 365.2 54.23H347.85V43.83H363.5Q368.2 43.83 371.2 42.19"
     "Q374.2 40.56 375.65 37.69Q377.1 34.83 377.1 31.11Q377.1 27.4 375.65 24.57"
     "Q374.2 21.74 371.19 20.15Q368.17 18.57 363.43 18.57H351.84V77.82Z"),
    ("M452.35 27.19Q451.87 22.73 448.34 20.24Q444.81 17.75 439.19 17.75"
     "Q435.23 17.75 432.4 18.94Q429.57 20.14 428.07 22.18Q426.57 24.23 426.54 26.85"
     "Q426.54 29.03 427.55 30.64Q428.55 32.24 430.29 33.35Q432.03 34.45 434.14 35.2"
     "Q436.26 35.95 438.4 36.47L444.95 38.1Q448.9 39.02 452.57 40.59"
     "Q456.23 42.16 459.15 44.55Q462.06 46.93 463.77 50.31Q465.47 53.68 465.47 58.22"
     "Q465.47 64.35 462.34 69.01Q459.2 73.66 453.29 76.27Q447.37 78.88 438.98 78.88"
     "Q430.84 78.88 424.85 76.35Q418.87 73.83 415.51 68.99Q412.15 64.15 411.88 57.19"
     "H424.32Q424.6 60.84 426.57 63.26Q428.55 65.68 431.74 66.88"
     "Q434.93 68.07 438.88 68.07Q443.01 68.07 446.13 66.82Q449.25 65.58 451.02 63.35"
     "Q452.79 61.11 452.82 58.11Q452.79 55.39 451.22 53.6Q449.65 51.81 446.84 50.6"
     "Q444.03 49.39 440.28 48.43L432.34 46.39Q423.71 44.17 418.72 39.65"
     "Q413.72 35.14 413.72 27.64Q413.72 21.47 417.08 16.83Q420.44 12.19 426.23 9.62"
     "Q432.03 7.05 439.36 7.05Q446.79 7.05 452.4 9.62Q458.01 12.19 461.21 16.74"
     "Q464.42 21.3 464.52 27.19Z"),
    ("M490.16 77.82V8H535.57V18.6H502.81V37.56H533.22V48.16H502.81V67.22H535.84V77.82Z"),
)
_BASELINE = 77.82

# The full stop is the panel's own loading ring (components.MarkDot, working),
# caught mid-turn: hollow, one weight, a faint circle under a bright open arc
# that sits off-axis, so no two sides of it match. Qt angles, in degrees.
_RING = 24.0
_RING_X = 557.0
_RING_STROKE = _RING * 3.0 / 14.0
_RING_FAINT = 0.4
_RING_HEAD = 60.0
_RING_SWEEP = -200.0
_COMMAND = re.compile(r"([MLHVQZ])([^MLHVQZ]*)")
_NUMBER = re.compile(r"-?\d*\.?\d+")

# Fractions of the entrance. The word rises once the greeting above it has begun
# to settle; the ring keeps turning a moment longer, then stops for good.
_RISE_FROM = 0.15
_RISE_TO = 0.73
_TURN = 540.0


def _path(data):
    """Build a filled path from absolute M, L, H, V, Q and Z commands."""
    path = QtGui.QPainterPath()
    path.setFillRule(QtCore.Qt.FillRule.WindingFill)
    x = y = 0.0
    for command, rest in _COMMAND.findall(data):
        values = [float(value) for value in _NUMBER.findall(rest)]
        if command == "Z":
            path.closeSubpath()
        elif command == "H":
            x = values[-1]
            path.lineTo(x, y)
        elif command == "V":
            y = values[-1]
            path.lineTo(x, y)
        elif command == "Q":
            for i in range(0, len(values), 4):
                x, y = values[i + 2], values[i + 3]
                path.quadTo(values[i], values[i + 1], x, y)
        else:
            for i in range(0, len(values), 2):
                x, y = values[i], values[i + 1]
                if command == "M" and i == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
    return path


def _unit(value):
    return max(0.0, min(1.0, value))


class Wordmark(QtWidgets.QWidget):
    """SYNAPSE in solid capitals, closed by the panel's loading ring.

    ``set_progress`` places the entrance: 0 is before it, 1 is the finished
    logo. Letters and ring rise together, as one word, from behind the
    baseline, and the ring turns to rest. It never spins at rest: a moving
    ring means work in flight, and that belongs to the header's mark. The widget owns no timer; the welcome's one clock drives it.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DsWordmark")
        self.setAccessibleName("SYNAPSE")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._letters = [_path(data) for data in _OUTLINES]
        bounds = QtCore.QRectF(_RING_X, _BASELINE - _RING, _RING, _RING)
        inset = _RING_STROKE / 2.0
        self._ring = bounds.adjusted(inset, inset, -inset, -inset)
        for letter in self._letters:
            bounds = bounds.united(letter.boundingRect())
        self._bounds = bounds
        self._progress = 1.0

    @property
    def progress(self):
        return self._progress

    def set_progress(self, value):
        value = _unit(float(value))
        if value != self._progress:
            self._progress = value
            self.update()

    def heightForWidth(self, width):
        return max(1, round(width * self._bounds.height() / self._bounds.width()))

    def drop(self):
        """How far the whole word still sits below its resting place, in logo units."""
        left = 1.0 - _unit((self._progress - _RISE_FROM) / (_RISE_TO - _RISE_FROM))
        return self._bounds.height() * left ** 3

    def turn(self):
        """Degrees the ring still has to turn, clockwise, before it rests."""
        left = 1.0 - _unit((self._progress - _RISE_FROM) / (1.0 - _RISE_FROM))
        return _TURN * left ** 2

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        factor = min(self.width() / self._bounds.width(), self.height() / self._bounds.height())
        painter.translate((self.width() - self._bounds.width() * factor) / 2,
                          (self.height() - self._bounds.height() * factor) / 2)
        painter.scale(factor, factor)
        painter.translate(-self._bounds.topLeft())
        # One edge under the word hides whatever has not risen past it yet.
        painter.setClipRect(self._bounds)
        painter.translate(0, self.drop())
        for letter in self._letters:
            painter.fillPath(letter, QtGui.QColor(t.TEXT_PRIMARY))
        pen = QtGui.QPen(QtGui.QColor(t.CHAT_ASSISTANT))
        pen.setWidthF(_RING_STROKE)
        pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.setOpacity(_RING_FAINT)
        painter.drawEllipse(self._ring)
        painter.setOpacity(1.0)
        painter.drawArc(self._ring, round((_RING_HEAD + self.turn()) * 16), round(_RING_SWEEP * 16))
        painter.end()
