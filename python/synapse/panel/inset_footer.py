"""The scene verbs, set as words on the bottom edge of the prompt box."""

from .designsystem import components as c, tokens as t

QtCore, QtGui, QtWidgets = c.QtCore, c.QtGui, c.QtWidgets


def set_as_word(widget, scale):
    """A bar control is a word: no box, one type size, its first letter ``word_pad`` in from the
    cell's edge. The cell is what a click hits, so it is as high as the bar it stands in."""
    widget.setObjectName("DsFooterLink")
    c.apply_font_role(widget, "body", scale=scale)
    font = widget.font()
    font.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 0.0)
    widget.setFont(font)
    widget.setMinimumWidth(0)
    widget.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Ignored)
    if widget.focusPolicy() == QtCore.Qt.NoFocus:
        # A button takes its focus policy from the app's style when it is made, and Houdini's
        # gives none, so Tab passed the bar by. Tab only: after a click, Space must not press
        # the button again.
        widget.setFocusPolicy(QtCore.Qt.TabFocus)


def word_width(widget, scale):
    """What one word needs: its label with the same room on both sides.
    A control that draws its own label says so with ``label_width()``."""
    own = getattr(widget, "label_width", None)
    label = own() if callable(own) else widget.fontMetrics().horizontalAdvance(widget.text())
    return label + 2 * t.scaled(t.SPACE_SM, scale) + 2


class InsetFooter(QtWidgets.QWidget):
    """The verbs in the order of the work. On one line with the box's other controls while all of
    them fit, else in rows of their own: six to a row, three, two or one.

    Every word starts on a column. Sight's state hangs under its word, below the
    line that all the words share, so the line stays one line.
    """

    changed = QtCore.Signal()

    def __init__(self, verbs, parent=None, scale=t.FONT_SCALE_DEFAULT):
        super().__init__(parent)
        self.setObjectName("DsInsetFooter")
        self.controls = tuple(verbs)
        self.scale = scale
        self.inline = False
        self.row = t.scaled(t.FOOTER_LINE_HEIGHT, scale)
        for widget in self.controls:
            widget.setParent(self)
            set_as_word(widget, scale)
            widget.show()

    @property
    def hang(self):
        """How far Sight's state reaches below the last row."""
        return max([w.hang() for w in self.controls if hasattr(w, "hang")] or [0])

    def widths(self):
        return [word_width(widget, self.scale) for widget in self.controls]

    def least_width(self):
        return max(self.widths(), default=0)

    def _columns(self, width):
        """The widths of the columns: as many as fit, and no row with a word left alone."""
        widths = self.widths()
        for count in (len(widths), 3, 2, 1):
            columns = [max(widths[i::count], default=0) for i in range(count)]
            if sum(columns) <= width or count == 1:
                return columns

    def rows(self, width):
        """Every row from the top: (y, height, [(widget, x, width), ...])."""
        if self.inline:
            columns, height, free = self.widths(), self.height(), 0
        else:
            columns, height = self._columns(width), self.row
            free = max(0, width - sum(columns))
        gaps, found = max(1, len(columns) - 1), []
        for start in range(0, len(self.controls), len(columns)):
            x, places = 0, []
            for index, widget in enumerate(self.controls[start:start + len(columns)]):
                places.append((widget, x + free * index // gaps, columns[index]))
                x += columns[index]
            found.append((len(found) * height, height, places))
        if not self.inline and len(columns) == 1:       # nothing beside Sight, so its state needs a place
            shift = 0
            for i, (y, high, places) in enumerate(found):
                found[i] = (y + shift, high, places)
                shift += self.hang if hasattr(places[0][0], "hang") else 0
        return found

    def height_within(self, width, cap=None):
        """The height of the whole rows that fit in ``cap`` (None: all of them), at least one."""
        total = 0
        for y, height, _places in self.rows(width):
            if total and cap is not None and y + height + self.hang > cap:
                break
            total = y + height + self.hang
        return total

    def place(self):
        for y, height, places in self.rows(self.width()):
            for widget, x, wide in places:
                hang = self.hang if hasattr(widget, "hang") and not self.inline else 0
                widget.setGeometry(x, y, wide, height + hang)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place()

    def event(self, event):
        result = super().event(event)
        if event.type() == QtCore.QEvent.LayoutRequest and hasattr(self, "controls"):
            self.changed.emit()         # a label changed its length
        return result


class FooterViewport(QtWidgets.QScrollArea):
    """Only scroll the verbs when enlarged chrome exhausts a short dock."""

    def __init__(self, verbs, scale=t.FONT_SCALE_DEFAULT):
        super().__init__()
        self.setObjectName("DsInsetFooterScroll")
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        # Not a stop of its own: a button scrolls into view when it gets the focus.
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.setWidgetResizable(True)
        self.grid = InsetFooter(verbs, scale=scale)
        self.controls = self.grid.controls
        self._cap = None
        self.setWidget(self.grid)
        for control in self.controls:
            control.installEventFilter(self)

    def clipped(self):
        """Some buttons are out of sight: the dock is too low for every row."""
        return self.isHidden() or self.verticalScrollBar().maximum() > 0

    def least_width(self):
        """Every label whole, beside the scroll bar a short dock brings."""
        return self.grid.least_width() + self.verticalScrollBar().sizeHint().width()

    def cap_height(self, height):
        """The box that holds the verbs asks ``fitted_height`` again after this."""
        cap = None if height is None else max(self.grid.row + self.grid.hang, int(height))
        if cap != self._cap:
            self._cap = cap
            self.grid.changed.emit()

    def fitted_height(self, width):
        self.grid.inline = False
        return self.grid.height_within(width, self._cap)

    def arrange(self, x, y, width, height, inline):
        """Take this place in the box, on the shared line or in rows."""
        self.grid.inline = inline
        self.setGeometry(x, y, width, height)
        self.grid.setMinimumHeight(0 if inline else self.grid.height_within(self.viewport().width()))
        self.grid.place()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QtCore.QTimer.singleShot(0, self, self._keep_focus_visible)

    def _keep_focus_visible(self):
        focused = QtWidgets.QApplication.focusWidget()
        if focused in self.controls:
            self.ensureWidgetVisible(focused, 0, 0)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.FocusIn and watched in self.controls:
            QtCore.QTimer.singleShot(0, self, self._keep_focus_visible)
        return super().eventFilter(watched, event)


def next_stop(root, start, forward):
    """The widget inside ``root`` that Tab (or Shift+Tab) reaches from ``start``, by Qt's own order and rules.

    The order is one ring for the whole window, and in a docked panel most of that ring is
    Houdini's. Those widgets are passed over, so Tab goes round inside ``root``. None: no other stop.
    """
    step = QtWidgets.QWidget.nextInFocusChain if forward else QtWidgets.QWidget.previousInFocusChain
    tab = QtCore.Qt.TabFocus
    widget = step(start)
    while widget is not None and widget is not start:
        if (root.isAncestorOf(widget) and widget.focusPolicy() & tab == tab and widget.focusProxy() is None
                and widget.isEnabled() and widget.isVisibleTo(root)):
            return widget
        widget = step(widget)
    return None
