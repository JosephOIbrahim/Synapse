"""Opt-in layout rhythm; no Qt or QApplication needed at import time.

QSS handles the box/paint rules. This applier handles QLayout spacing and
QFont features QSS cannot express. Call after polish on the UI thread.
Unmarked widgets keep their current layout values, including on role removal.
"""

import logging

from . import tokens


logger = logging.getLogger(__name__)

# The existing grid is the vocabulary, not a second token system.
#
# Landing r3 (CTO rulings 2026-09-05, RULING-3 / RULING-4a):
#   shell - an edge container of the panel: the GUTTER inset left/right and
#           SPACE_SM air top/bottom (the comp's structural whitespace, one
#           consumer of tokens.GUTTER so the token is never a lie); gap 16.
#   stack - a flush utility stack (toolbars, input rows, card interiors):
#           gap 4, no margins, no QSS, no type. Not a parameter grid -
#           parm_row is reserved for real label/value grids.
#   band  - chrome bands that own their own hairlines (the panel root,
#           act + divider + input): gap 0, margins 0.
#   turn / turn_same - the TRANSCRIPT's own rhythm (PNL-L5, spec R3-E): air
#           above a new speaker's turn (SPACE_LG 24) and above a continuation
#           from the same speaker (SPACE_SM 8). The transcript used to read
#           `group` / `row`, which six other surfaces also read - so tuning the
#           transcript moved cards and parameter rows with it. These are the
#           values message_formatter already passes into _ruled_turn
#           (_GROUP_MARGIN_Y / _MSG_MARGIN_Y), now named once. group/row are
#           unchanged, and no other surface reads these two.
ROLE_GAPS = {
    "label": tokens.SPACE_GRID[2],
    # READABILITY (Joe, 2026-09-21): both doubled, and both stay ON the grid --
    # 24 -> 48 is SPACE_GRID[4] -> [6], 8 -> 16 is [1] -> [3]. These two keys are
    # the TRANSCRIPT's own (PNL-L5); the shared "group"/"row" keys are untouched, so
    # cards, parameter rows and the rail do not move with the chat.
    "turn": tokens.SPACE_GRID[6],
    "turn_same": tokens.SPACE_GRID[3],
    "row": tokens.SPACE_GRID[2],
    "tag": tokens.SPACE_GRID[3],
    "card": tokens.SPACE_GRID[3],
    "parm_row": tokens.SPACE_GRID[0],
    "group": tokens.SPACE_GRID[3],
    "shell": tokens.SPACE_GRID[3],
    "stack": tokens.SPACE_GRID[0],
    "band": 0,
    "receipt": tokens.SPACE_GRID[0],
}
_MARGINS = {
    "row": (tokens.SPACE_MD, tokens.SPACE_12,
            tokens.SPACE_MD, tokens.SPACE_12),
    "tag": (tokens.SPACE_SM + tokens.SPACE_XS // 2, tokens.SPACE_12 // 2,
            tokens.SPACE_SM + tokens.SPACE_XS // 2, tokens.SPACE_12 // 2),
    "shell": (tokens.GUTTER, tokens.SPACE_SM, tokens.GUTTER, tokens.SPACE_SM),
    # Left edge = the transcript's text column (2 rule + 14 gap).
    "receipt": (tokens.SPACE_MD, tokens.SPACE_SM, 0, 0),
}
# The top-edge inset also owns the matching air below the panel's footer.
# User spacing refinement (2026-09-24): 16 -> 32, density-scaled through
# the existing gap owner. Other shell margins and horizontal anchors stay put.
_EDGE_TOP = {"shell": tokens.SPACE_32}
_WARNED = set()


def _warn_once(kind, value):
    key = (kind, repr(value))
    if key not in _WARNED:
        _WARNED.add(key)
        logger.warning("rhythm: unknown %s %r; using standard group rhythm",
                       kind, value)


def _apply_type(widget, role):
    """Keep the existing family loader; no new families or tracking tokens."""
    if role not in ("label", "tag"):
        return
    # Lazy: importing rhythm/compositor remains safe without Qt installed.
    from . import fontload

    font = widget.font()
    fontload.apply_family(font, mono=True)
    font.setCapitalization(type(font).AllUppercase)
    # Battleplan section 4 values: label +0.08 em, tag +0.06 em. PNL-L1
    # (2026-09-21): these now have their own tracking names; they used to
    # borrow SEND and DATA * 2 by numeric coincidence. Zero pixel change.
    em = (tokens.TRACKING_EM["LABEL_RHYTHM"] if role == "label"
          else tokens.TRACKING_EM["TAG_RHYTHM"])
    font.setLetterSpacing(type(font).PercentageSpacing, 100.0 + em * 100.0)
    widget.setFont(font)


def apply_layout_margins(layout, role, density="standard", edge=None, inset=None):
    """Use the shared role margins for both widget-owned and nested layouts."""
    margins = _MARGINS.get(role, (0, 0, 0, 0))
    if inset and role == "shell":
        margins = (inset, margins[1], inset, margins[3])
    if edge == "top" and role in _EDGE_TOP:
        margins = (margins[0], tokens.gap(_EDGE_TOP[role], density),
                   margins[2], margins[3])
    elif edge == "bottom" and role in _EDGE_TOP:
        margins = (margins[0], margins[1], margins[2],
                   tokens.gap(_EDGE_TOP[role], density))
    layout.setContentsMargins(*margins)


def edge_inset(width, scale):
    """Space between the pane's edge and the panel's content, in px.

    SideFX's own Python panels (Houdini 22.0.508) write margins at the Normal UI
    size and multiply them by the UI size, and they use one inset per surface.
    GUTTER follows the same rule here. A pane too narrow for the full inset
    keeps the unscaled one, so large text does not lose its line to margins.
    """
    full = tokens.scaled(tokens.GUTTER, scale)
    return min(full, max(tokens.GUTTER, int(width) // 20))


def fit_edges(root, inset):
    """Give every shell under ``root`` the same left and right inset.

    The value stays on the root, so a later ``apply`` (a recompose) keeps it.
    """
    if root.property("rhythm_inset") == inset:
        return
    root.setProperty("rhythm_inset", inset)
    stack = [root]
    while stack:
        widget = stack.pop()
        stack.extend(widget.children())
        if widget.property("rhythm_role") != "shell" or widget.layout() is None:
            continue
        margins = widget.layout().contentsMargins()
        widget.layout().setContentsMargins(inset, margins.top(), inset, margins.bottom())


def model_picker_layout(outer, footer, scale, title, current):
    """One owner for the provider picker's shell, headings and actions."""
    inset = tokens.scaled(tokens.SPACE_MD, min(scale, 1.5))
    top = tokens.scaled(tokens.SPACE_LG, min(scale, 1.5))
    gap = tokens.scaled(tokens.SPACE_SM, scale)
    outer.setContentsMargins(inset, top, inset, inset)
    outer.setSpacing(gap)
    footer.setSpacing(gap)
    title.setContentsMargins(0, 0, 0, tokens.scaled(tokens.SPACE_SM, scale))
    current.setContentsMargins(0, 0, 0, tokens.scaled(tokens.SPACE_XS, scale))


def apply(root, density="standard"):
    """Apply fixed margins and density-scaled base gaps to marked widgets.

    Returns the number of layouts visited, not a success verdict for unmarked
    regions. An unknown role uses standard group spacing and logs once per
    distinct value. Unknown density falls back to standard (manifests reject
    it upstream). Qt objects are walked without importing Qt or touching hou.
    """
    if not isinstance(density, str) or density not in tokens.DENSITY_GAP_SCALE:
        _warn_once("density", density)
        density = "standard"
    applied = 0
    root_prop = getattr(root, "property", None)
    inset = root_prop("rhythm_inset") if callable(root_prop) else None
    stack = [root]
    while stack:
        widget = stack.pop()
        children = getattr(widget, "children", None)
        if callable(children):
            stack.extend(children())
        prop = getattr(widget, "property", None)
        layout_getter = getattr(widget, "layout", None)
        if not callable(prop) or not callable(layout_getter):
            continue  # QObject/layout/timer, not a QWidget owner
        role = prop("rhythm_role")
        if role is None or role == "":
            continue
        level = density
        if not isinstance(role, str) or role not in ROLE_GAPS:
            _warn_once("role", role)
            role, level = "group", "standard"
        layout = layout_getter()
        if layout is not None:
            layout.setSpacing(tokens.gap(ROLE_GAPS[role], level))
            # J5: the top-edge condition is the owner's, not the role's; the
            # value is the role table's, scaled like every other gap.
            apply_layout_margins(layout, role, level, prop("rhythm_edge"), inset)
            applied += 1
        else:
            # bc-wave BC-3: a marked item VIEW (a QListView - no layout of
            # its own, but a viewport and setSpacing) takes the role's gap as
            # its view spacing. Duck-typed, no Qt import. The view pays the
            # spacing on both sides of every item, so `stack` (4/6/3) puts
            # rows gap(SPACE_SM) = 8/12/6 apart - arithmetic on the grid,
            # not a new role.
            set_spacing = getattr(widget, "setSpacing", None)
            if callable(set_spacing) and callable(getattr(widget, "viewport", None)):
                set_spacing(tokens.gap(ROLE_GAPS[role], level))
                applied += 1
        _apply_type(widget, role)
    return applied
