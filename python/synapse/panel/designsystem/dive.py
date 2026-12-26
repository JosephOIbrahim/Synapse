"""Spacing and text styles of the dive card. One owner, so a change of the card's air is made here.

The card is drawn at any width and any text size, so each function takes the scale and sets its
values straight on the widget it is given. ``dive_card`` and ``dive_model_card`` hold no numbers of
their own for this. No Qt is imported here.
"""
from __future__ import annotations

from . import tokens as t

NARROW, TIGHT = 420, 200                # card widths at text size 1: less air, then as little as works


def _air(owner, scale, left=0, top=0, right=0, bottom=0) -> None:
    """Margins at the text size. ``scaled`` never goes under 8, so a side left at 0 stays 0 here."""
    owner.setContentsMargins(*(t.scaled(v, scale) if v else 0 for v in (left, top, right, bottom)))


# -- text ---------------------------------------------------------------------------------------


def words(label, color) -> None:
    """The panel's own rules set a size on every label. This one's size is that of its font."""
    label.setStyleSheet("QLabel { background: transparent; border: 0; padding: 0; color: %s; font-size: %dpx; }"
                        % (color, label.font().pixelSize()))


def copy_button(button, scale) -> None:
    button.setStyleSheet(
        "QPushButton { background: transparent; color: %s; border: 1px solid %s; border-radius: %dpx; padding: %dpx %dpx; font-size: %dpx; }"
        "QPushButton:hover { background: %s; color: %s; } QPushButton:focus { border-color: %s; }" % (
            t.TEXT_PRIMARY, t.BORDER_STRONG, t.scaled(6, scale), t.scaled(t.SPACE_XS, scale), t.scaled(t.SPACE_12, scale),
            button.font().pixelSize(), t.RAISED, t.TEXT_BRIGHT, t.SIGNAL))


# -- the card and its sections --------------------------------------------------------------------


def flush(layout) -> None:
    """Holds things together and adds no air of its own."""
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)


def card(layout, width, scale) -> tuple:
    """The card's edge. (the room left and right of the words, whether the card is tight)"""
    tight = width < TIGHT * scale       # large text in a narrow panel
    side = 6 if tight else 20 if width > NARROW * scale else t.SPACE_12
    _air(layout, scale, side, 18, side, 14)
    return t.scaled(side, scale), tight


def section(layout, scale, is_open) -> None:
    """The lines of one list. Those under a title that folds are set in below it."""
    layout.setContentsMargins(t.SPACE_SM if is_open else t.scaled(t.SPACE_MD, scale), 0, 0, 0)
    layout.setSpacing(0)


def section_title(label, scale) -> None:
    _air(label, scale, left=t.SPACE_SM, bottom=2)


def foot(layout, scale) -> None:
    layout.setSpacing(t.scaled(t.SPACE_SM, scale))


# -- the rows ---------------------------------------------------------------------------------------


def lines(layout, scale) -> None:
    """The words of one step, close together."""
    layout.setSpacing(t.scaled(3, scale))


def step(layout, x, top, bottom, scale, tight) -> None:
    """``x`` is where the words of the step start, ``top`` and ``bottom`` leave room for the line."""
    layout.setContentsMargins(x, top, t.scaled(2 if tight else t.SPACE_SM, scale), bottom)


def line(layout, scale) -> None:
    _air(layout, scale, t.SPACE_SM, t.SPACE_XS, t.SPACE_SM, t.SPACE_XS)


def move(layout, scale) -> None:
    _air(layout, scale, 22, t.SPACE_12, 14, t.SPACE_12)
    lines(layout, scale)


def fold(layout, scale) -> None:
    _air(layout, scale, t.SPACE_LG, 6, t.SPACE_SM, 6)


# -- models ------------------------------------------------------------------------------------------


def side(layout, scale) -> None:
    """One half of a tensor's line."""
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(t.scaled(2, scale))


def table(grid, scale) -> None:
    _air(grid, scale, t.SPACE_12, 10, t.SPACE_12, 10)
    grid.setHorizontalSpacing(t.scaled(t.SPACE_MD, scale))
    grid.setVerticalSpacing(0)


def table_title(label, scale, first) -> None:
    _air(label, scale, top=9 if first else 18, bottom=2)


def use(layout, scale) -> None:
    _air(layout, scale, t.SPACE_12, t.SPACE_SM, t.SPACE_SM, t.SPACE_SM)
    lines(layout, scale)
