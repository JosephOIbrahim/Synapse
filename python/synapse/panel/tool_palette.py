"""Unified command palette — the 1:1 + discovery surface.

Ctrl+K fuzzy-searches across EVERYTHING the artist can ask for:
  * all registry tools (canonical _tool_registry.TOOL_DEFS), destructive ones
    flagged off the registry's own annotation;
  * the legacy knowledge base — slash-commands, network recipes, APEX rigs, VEX
    functions (via command_palette.build_palette_entries);
  * per-domain "galleries" — material presets and render-quality tiers.
Picks retain their command or prompt identity. Local view commands reach the
panel directly; other choices use its existing model and permission path.
"""

import logging

try:
    from PySide6 import QtWidgets, QtCore
    from PySide6.QtCore import Qt, Signal
    from PySide6.QtGui import QColor
except ImportError:  # pragma: no cover - Houdini ships PySide6
    from PySide2 import QtWidgets, QtCore
    from PySide2.QtCore import Qt, Signal
    from PySide2.QtGui import QColor

from synapse.panel.designsystem import tokens as t
from synapse.panel.designsystem import components as c
from synapse.panel.designsystem import qss
from synapse.panel.designsystem import fontload

logger = logging.getLogger(__name__)

try:
    from synapse.panel.tool_filter import (
        classify_tool, PALETTE_VERBS, PALETTE_CONTEXTS,
    )
except Exception:  # pragma: no cover
    classify_tool = None
    PALETTE_VERBS = ("build", "fix", "explain", "optimize", "render")
    PALETTE_CONTEXTS = ("SOP", "LOP", "COP", "Karma", "USD")


# The item role that carries a row's "not available here" reason.
_REASON_ROLE = int(Qt.ItemDataRole.UserRole) + 1


def _blocks(reason):
    from synapse.panel import capability_view
    return capability_view.blocks(reason)


def _ctx_rank(ctx):
    return list(PALETTE_CONTEXTS).index(ctx) if ctx in PALETTE_CONTEXTS else len(PALETTE_CONTEXTS)


def _ctx_label(ctx):
    return ctx if ctx else "Other"


def _classify(name, title, desc):
    if classify_tool is None:
        return "build", None
    try:
        return classify_tool(name, title, desc)
    except Exception:
        return "build", None

def group_head_item(text, scale=t.FONT_SCALE_DEFAULT):
    """A palette group head (bc-wave BC-3): one SPACE_48 cell wearing the
    rhythm-label eyebrow - sans, uppercase, LABEL_RHYTHM (+0.08em),
    TEXT_TERTIARY - with the text sitting at the
    bottom of the cell (the label doctrine's 24 above / 12 below inside one
    48 rung). Not selectable, not a row. Shared by both palettes."""
    head = QtWidgets.QListWidgetItem(str(text).upper())
    head.setFlags(Qt.ItemFlag.NoItemFlags)
    head.setSizeHint(QtCore.QSize(0, t.SPACE_48))
    head.setTextAlignment(Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft)
    font = fontload.tracked_font("LABEL_RHYTHM", t.SIZE_SMALL, scale=scale)
    font.setCapitalization(type(font).AllUppercase)
    head.setFont(font)
    try:
        head.setForeground(QColor(t.TEXT_TERTIARY))
    except Exception:
        pass
    return head


class _FitRowsDelegate(QtWidgets.QStyledItemDelegate):
    """Rows never widen the view (bc-wave repair, CRUX 2026-09-05: 'palette
    rows cut mid-word'). A QListView in list mode lays every row out as wide
    as its widest hint, so one long recipe title put a horizontal scrollbar
    under the whole list and cut every row mid-word. The hint is height only
    (the group head already is - QSize(0, SPACE_48)): the view then makes each
    row as wide as its viewport and the style elides the title right (the
    view's default mode), with the whole title on the tooltip. The row height
    stays the sheet's (::item min-height + padding = SPACE_XL)."""

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setWidth(0)
        return size


def fit_rows(view):
    """Give a palette list the fit-rows rule. Shared by both palettes."""
    view.setTextElideMode(Qt.TextElideMode.ElideRight)
    view.setItemDelegate(_FitRowsDelegate(view))
    return view


_MATERIAL_PRESETS = [
    "glass", "mirror", "rough_metal", "polished_metal", "skin",
    "cloth", "plastic", "ceramic", "wax", "rubber",
]
_RENDER_TIERS = ["draft", "preview", "production"]
_CATEGORY_DOMAIN = {
    "command": "Commands", "recipe": "Recipes", "apex": "APEX Rigging", "vex": "VEX",
}
_CATEGORY_PREFIX = {
    "recipe": "Build this network recipe — ",
    "apex": "Build this APEX rig — ",
    "vex": "Explain this VEX — ",
}


def _domain(name):
    """Friendly domain for a registry tool name (drives grouping)."""
    if name.startswith("cops_"):
        return "COPs / Generative"
    if name.startswith("tops_"):
        return "TOPS / PDG"
    if name.startswith("synapse_"):
        if any(k in name for k in ("memory", "recall", "context", "decide", "evolve")):
            return "Memory & Recall"
        if any(k in name for k in ("render", "frame", "farm", "autonomous")):
            return "Render"
        return "Orchestration & Knowledge"
    if name.startswith("houdini_"):
        # "instancer" matches the point_instancer tool family (USD
        # PointInstancer prim — live H22 vocabulary, NOT the removed
        # Lop/instancer); H22 canonical LOP renames listed explicitly (W.3).
        if any(k in name for k in ("usd", "prim", "stage", "solaris", "reference",
                                   "payload", "variant", "collection", "instancer",
                                   "copytopoints", "paintinstances", "light")):
            return "USD / Solaris"
        if any(k in name for k in ("material", "mtlx")):
            return "Materials"
        if any(k in name for k in ("render", "karma", "viewport")):
            return "Render"
        if "hda" in name:
            return "HDA Authoring"
        return "Scene & Nodes"
    return "Other"


def _load_entries():
    """All palette entries as dicts {domain, title, desc, send, destructive}.

    PNL-L3B (1) -- THE ORDER. The list opens on what the panel can answer
    itself and descends toward what needs a model and a scene:

        PANEL     the five rows the panel answers locally, in the order the
                  spec names them (render workspace, updates, saved networks,
                  saved lookdev, restore) -- a first click cannot dead-end
        ASK       Explain / Fix / Optimize, each safe with nothing selected
        RECIPES   network + APEX + VEX knowledge, pinned prefix intact
        TOOLS     the registry and the prompt rows, by context
                  SOP / LOP / COP / Karma / USD (destructive keep the warn
                  prefix in _populate)
        PRESETS   ten materials, three render tiers

    Every name this function needs beyond the module's own constants is
    resolved LOCALLY on purpose: tests/test_panel_finesse.py extracts this
    function by AST and execs it in a hand-built namespace, so a new
    module-level helper called on the command path would break a pin that has
    nothing to do with this leg.
    """
    entries = []
    # Group order, and the within-group order for the two hand-ordered groups.
    group_rank = {"PANEL": 0, "ASK": 1, "RECIPES": 2, "TOOLS": 3, "PRESETS": 4}
    try:
        from synapse.panel.command_palette import PANEL_ROW_ORDER as panel_order
    except Exception:
        panel_order = ()

    # a) the 110 registry tools — classified on both axes (verb × context)
    try:
        from synapse.mcp._tool_registry import TOOL_DEFS
        for d in TOOL_DEFS:
            name, desc, destr = d[0], d[3], bool(d[6])
            title = name.replace("houdini_", "").replace("synapse_", "").replace("_", " ").title()
            verb, ctx = _classify(name, title, desc)
            entries.append(dict(domain=_domain(name), title=title, desc=desc,
                                send="Use the `%s` tool." % name, destructive=destr,
                                verb=verb, context=ctx, requires=(name,),
                                group="TOOLS", head=None, order=0))
    except Exception:
        pass

    # b) legacy knowledge: slash-commands + recipes + APEX + VEX (pre-tagged).
    #    PNL-L3A: command_palette owns the DATA; this is the one build path
    #    that turns it into rows. The five panel-answered commands arrive
    #    already marked (command_palette.PANEL_ANSWERED_COMMANDS) and the mark
    #    rides the row, so nothing downstream has to re-derive it from a
    #    second copy of the literals.
    try:
        from synapse.panel.command_palette import build_palette_entries
        for e in build_palette_entries():
            send = (e.command if e.category == "command" else
                    (_CATEGORY_PREFIX.get(e.category, "") + (e.description or e.label)).strip())
            answered = bool(getattr(e, "panel_answered", False))
            if answered:
                # PNL-L3B: the PANEL group, in the spec's order.
                group, head = "PANEL", "Panel"
                order = (list(panel_order).index(e.command)
                         if e.command in panel_order else len(panel_order))
            elif e.category == "command":
                # A prompt row (PNL-L3B rewrote or dropped every one of these)
                # is an ordinary tool row: it needs a model and a scene.
                group, head, order = "TOOLS", None, 0
            else:
                group, head, order = "RECIPES", "Recipes", 0
            entries.append(dict(domain=_CATEGORY_DOMAIN.get(e.category, "Commands"),
                                title=e.label, desc=e.description or "", send=send,
                                destructive=False, requires=tuple(getattr(e, "requires", ()) or ()),
                                verb=getattr(e, "verb", "build"),
                                context=getattr(e, "context", None),
                                panel_answered=answered,
                                group=group, head=head, order=order))
    except Exception:
        pass

    # c) galleries: material presets (build · Karma) + render tiers (render · Karma)
    for m in _MATERIAL_PRESETS:
        pretty = m.replace("_", " ").title()
        entries.append(dict(domain="Materials", title="Material: %s" % pretty,
                            desc="Create a %s material and assign it" % pretty.lower(),
                            send="Create a %s material (houdini_create_material) and assign it "
                                 "to the selected geometry." % m,
                            destructive=False, verb="build", context="Karma",
                            requires=("houdini_create_material",),
                            group="PRESETS", head="Presets", order=0))
    for tier in _RENDER_TIERS:
        entries.append(dict(domain="Render", title="Render: %s" % tier.title(),
                            desc="Render at %s quality" % tier,
                            send="Render the current scene at %s quality (render_progressively)." % tier,
                            destructive=False, verb="render", context="Karma",
                            requires=("synapse_render_progressively",),
                            group="PRESETS", head="Presets", order=0))

    # d) the quick actions (bc-wave BC-1): EXPLAIN / FIX / OPTIMIZE left the
    #    retired verb rail and live here as rows. synapse_panel._QUICK_ACTIONS
    #    stays their one source; the palette only reads it (lazy import: the
    #    panel is already loaded whenever the palette opens).
    try:
        from synapse.panel.synapse_panel import _QUICK_ACTIONS
        for index, (label, prompt) in enumerate(_QUICK_ACTIONS):
            verb, ctx = _classify(label.lower(), label, prompt)
            entries.append(dict(domain="Commands", title=label, desc=prompt,
                                send=prompt, destructive=False,
                                verb=verb, context=ctx,
                                group="ASK", head="Ask", order=index))
    except Exception:
        pass

    # PNL-L3B: group first (PANEL, ASK, RECIPES, TOOLS, PRESETS), then the
    # hand-ordered rank inside the two groups that have one, and only then the
    # old browsing order -- context (where), verb (what), title.
    entries.sort(key=lambda e: (group_rank.get(e.get("group") or "TOOLS", 3),
                                e.get("order") or 0,
                                _ctx_rank(e["context"]), e["verb"], e["title"]))
    return entries


class ToolPalette(QtWidgets.QWidget):
    """Frameless fuzzy palette over tools + recipes + commands + galleries."""

    command_selected = Signal(str)  # selected canonical command or prompt
    cancelled = Signal()
    # A row whose tool the panel's model cannot run: the reason, not a send.
    unavailable = Signal(str)

    # (row) -> reason or None. Set by the panel (capability_view): None means
    # no row is judged, which is the honest default when nothing is known.
    availability = None

    def __init__(self, parent=None, scale=None):
        super().__init__(parent)
        self.setObjectName("DsRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setWindowFlags(Qt.WindowType.Popup)
        # The popup is a SEPARATE top-level window — it does NOT inherit the
        # panel's stylesheet, so it must be styled at the SAME font-scale the
        # panel runs at, or its rows / search / chips render tiny next to a
        # host-scaled panel body (the "small, hardly readable" popup bug).
        # Default to the opener panel's live _font_scale; fall back to the token
        # default headless / when no scale is resolvable.
        if scale is None:
            scale = getattr(parent, "_font_scale", t.FONT_SCALE_DEFAULT)
        try:
            scale = float(scale)
        except (TypeError, ValueError):
            scale = t.FONT_SCALE_DEFAULT
        self._scale = scale
        self._screen_clamp = QtCore.QTimer(self)
        self._screen_clamp.setSingleShot(True)
        self._screen_clamp.timeout.connect(self._keep_on_screen)
        self.setProperty("rhythm_role", "stack")
        self.setProperty("panel_popup", "tool")
        # Preferred size only: fixed minima made the popup wider than its dock.
        self.resize(t.PANEL_PREF_WIDTH, t.PANEL_MIN_HEIGHT - t.SPACE_LG)
        self._rows = _load_entries()

        lay = QtWidgets.QVBoxLayout(self)

        self._search = QtWidgets.QLineEdit()
        self._search.setObjectName("DsField")
        # PNL-L3A: one name for the surface. The count told the artist how big
        # the registry is, which is the palette's problem, not theirs.
        self._search.setPlaceholderText("Search commands…")
        self._search.textChanged.connect(self._refilter)
        self._search.installEventFilter(self)
        lay.addWidget(self._search)

        # two axes — reach a tool by what you want DOne or by WHERE you are
        self._verb = None
        self._context = None
        self._verb_chips = {}
        self._ctx_chips = {}
        lay.addLayout(self._build_chip_row("verb", "DO"))
        lay.addLayout(self._build_chip_row("context", "WHERE"))
        self._style_chips()

        self._empty = c.label("No matches. Try another word or clear the filters.", role="caption", scale=self._scale)
        self._empty.setWordWrap(True)
        lay.addWidget(self._empty)
        self._reset = c.Button("Clear search and filters", variant="ghost")
        self._reset.clicked.connect(self.reset_search)
        lay.addWidget(self._reset)

        self._list = QtWidgets.QListWidget()
        self._list.setObjectName("DsList")
        # bc-wave BC-3: the list is a `stack` consumer - rhythm.apply gives
        # the view its spacing (4/6/3, paid both sides -> rows 8/12/6 apart);
        # the row box (SPACE_XL) is the shared ::item rule in the sheet.
        self._list.setProperty("rhythm_role", "stack")
        fit_rows(self._list)            # rows elide right, never scroll sideways
        self._list.itemActivated.connect(self._choose)
        self._list.itemClicked.connect(self._choose)
        lay.addWidget(self._list, 1)

        # One line (BC-3): the legend gives its rows back to the options.
        # DO x WHERE and the destructive gate are told where they act (chip
        # tags, the warn row tint + tooltip), not repeated here.
        hint = c.label("Up/Down navigate \u00b7 Enter choose \u00b7 Esc close", role="caption", scale=self._scale)
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self._populate(self._rows)
        qss.prepare_sweep_b_popup(self, self._scale)
        self._search.setFocus()

    # ------------------------------------------------------------------
    def _build_chip_row(self, kind, tag_text):
        """A three-column grid of the existing chips; 'All' clears the axis."""
        row = QtWidgets.QGridLayout()
        tag = c.label(tag_text, role="caption")
        tag.setObjectName("DsPaletteAxis")
        tag.setProperty("rhythm_role", "tag")
        row.addWidget(tag, 0, 0)
        chips = self._verb_chips if kind == "verb" else self._ctx_chips
        values = [None] + list(PALETTE_VERBS if kind == "verb" else PALETTE_CONTEXTS)
        for index, v in enumerate(values):
            text = "All" if v is None else (v.title() if kind == "verb" else v)
            btn = QtWidgets.QPushButton(text)
            btn.setObjectName("DsChip")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFlat(True)
            btn.clicked.connect(lambda _=False, k=kind, val=v: self._set_axis(k, val))
            chips[v] = btn
            # BC-3: the tag owns column 0; six chips fill three columns
            # beside it in two rows (was three rows), so the axis grids give
            # one row each back to the options. Same chips, same order.
            row.addWidget(btn, index // 3, index % 3 + 1)
        return row

    def showEvent(self, event):
        # Re-read the opener's profile on every opening, including cached popups.
        qss.prepare_sweep_b_popup(self, self._scale)
        super().showEvent(event)
        self._fit_rungs()
        self._keep_on_screen()
        # Native window frames can settle after showEvent. Recheck the final
        # frame without resizing the option list back to its preferred size.
        self._screen_clamp.start(0)
        self._search.setFocus()

    def _keep_on_screen(self):
        if not self.isVisible():
            return
        screen = self.screen() or QtWidgets.QApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        frame = self.frameGeometry()
        handle = self.windowHandle()
        margins = handle.frameMargins() if handle is not None else QtCore.QMargins()
        extra_width = max(0, frame.width() - self.width(), margins.left() + margins.right())
        extra_height = max(0, frame.height() - self.height(), margins.top() + margins.bottom())
        self.resize(min(self.width(), available.width() - extra_width),
                    min(self.height(), available.height() - extra_height))
        # Some native backends expose the frame only on QWindow; QWidget's
        # frameGeometry can still report the client size. Use the actual
        # client origin and native margins for the final screen-bound check.
        origin = self.mapToGlobal(QtCore.QPoint(0, 0))
        frame = QtCore.QRect(origin.x() - margins.left(), origin.y() - margins.top(),
                            self.width() + extra_width, self.height() + extra_height)
        x = max(available.left(), min(frame.x(), available.right() - frame.width() + 1))
        y = max(available.top(), min(frame.y(), available.bottom() - frame.height() + 1))
        self.move(self.pos() + QtCore.QPoint(x - frame.x(), y - frame.y()))

    def reset_search(self):
        """A fresh opening or explicit recovery starts with all choices."""
        self._rows = _load_entries()
        self._verb = self._context = None
        self._search.clear()
        self._style_chips()
        self._refilter("")
        self._search.setFocus()

    def _fit_rungs(self):
        """Grow toward the opener until the option list shows six rungs - a
        group head plus five options at the SPACE_48 pitch (BC-3: options
        read one at a time). The preferred height stays PANEL_MIN_HEIGHT -
        SPACE_LG (the search, two axis grids and the legend leave that size
        a head + three rows); the popup takes more only when its opener has
        it, never past opener.height() - SPACE_LG, so it cannot outgrow the
        dock it was opened from."""
        opener = self.parentWidget()
        if opener is None or self.layout() is None:
            return
        self.layout().activate()
        # Six rungs as the view lays them out: the view's spacing above the
        # first item, a SPACE_48 head cell and five SPACE_XL option cells,
        # each paying the spacing on both sides.
        gap = self._list.spacing()
        want = gap + sum(self._list.sizeHintForRow(i) + 2 * gap
                         for i in range(min(6, self._list.count())))
        have = self._list.viewport().height()
        room = opener.height() - t.SPACE_LG - self.height()
        grow = min(want - have, room)
        if grow > 0:
            self.resize(self.width(), self.height() + grow)

    def _set_axis(self, kind, value):
        """Set (or toggle off) the active filter on one axis, then re-filter."""
        if kind == "verb":
            self._verb = None if self._verb == value else value
        else:
            self._context = None if self._context == value else value
        self._style_chips()
        self._refilter(self._search.text())

    def _style_chips(self):
        for v, btn in self._verb_chips.items():
            self._style_chip(btn, v == self._verb)
        for v, btn in self._ctx_chips.items():
            self._style_chip(btn, v == self._context)

    def _style_chip(self, btn, active):
        # Styled by the canonical QPushButton#DsChip[active] QSS rule (Mile 7).
        btn.setProperty("active", bool(active))
        c.repolish(btn)

    # ------------------------------------------------------------------
    def _visible(self):
        """Rows passing the active verb + context filters (axis navigation)."""
        rows = self._rows
        if self._verb:
            rows = [e for e in rows if e.get("verb") == self._verb]
        if self._context:
            rows = [e for e in rows if e.get("context") == self._context]
        return rows

    def _populate(self, rows, grouped=True):
        # PNL-L3A: group heads describe the BROWSING order (context, then verb,
        # then title). A ranked result set is not in that order, so under a
        # typed query the heads would alternate row by row and say nothing.
        # They are drawn when the list is browsed, not when it is searched.
        self._list.clear()
        self._empty.setVisible(not rows)
        self._reset.setVisible(not rows)
        last_domain = None
        for e in rows:
            # PNL-L3B: PANEL / ASK / RECIPES / PRESETS name themselves; the
            # TOOLS band still heads by context (SOP / LOP / COP / Karma /
            # USD). Same SPACE_48 eyebrow cell either way (BC-3).
            group = e.get("head") or _ctx_label(e.get("context"))
            if grouped and group != last_domain:
                self._list.addItem(group_head_item(group, self._scale))
                last_domain = group
            reason = self._row_reason(e)
            label = ("  ⚠ " if e["destructive"] else "  ") + e["title"]
            item = QtWidgets.QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, e["send"])
            item.setData(_REASON_ROLE, reason)
            # The whole title first (a row wider than the view elides right -
            # fit_rows - so the tooltip is where it reads whole), then the
            # description / prompt.
            item.setToolTip("%s\n%s%s%s" % (
                e["title"], e["desc"],
                "\n\n(destructive — will ask before running)" if e["destructive"] else "",
                ("\n\n%s: %s" % ("Not available here" if _blocks(reason)
                                   else "May not work with this model", reason))
                if reason else ""))
            if reason:
                # Quiet, not hidden: the row still teaches what exists.
                try:
                    item.setForeground(QColor(t.TEXT_TERTIARY))
                except (AttributeError, TypeError, RuntimeError) as exc:
                    # Headless or a deleted item: the row keeps its default colour.
                    logger.debug("palette row not dimmed: %s", exc)
            elif e["destructive"]:
                try:
                    item.setForeground(QColor(t.WARN))
                except Exception:
                    pass
            self._list.addItem(item)
        for i in range(self._list.count()):
            if self._list.item(i).data(Qt.ItemDataRole.UserRole):
                self._list.setCurrentRow(i)
                break

    def _refilter(self, text):
        # PNL-L3A: the DO × WHERE chips narrow first (they are the artist's
        # explicit answer), then the typed query RANKS what is left instead of
        # flat-filtering it - shared scoring, one implementation, pure python
        # (command_palette.rank_rows). Ties keep the grouped order.
        q = text.strip().lower()
        rows = self._visible()              # apply the verb × context axes first
        if q:
            try:
                from synapse.panel.command_palette import rank_rows
            except Exception:
                rows = [e for e in rows
                        if q in e["title"].lower() or q in e["desc"].lower()
                        or q in e["send"].lower()]
            else:
                rows = rank_rows(q, rows)
        self._populate(rows, grouped=not q)

    def _row_reason(self, row):
        judge = self.availability
        if not callable(judge):
            return None
        try:
            return judge(row) or None
        except (ImportError, AttributeError, TypeError, ValueError, LookupError) as exc:
            # An unreadable verdict never blocks a row; the worker still
            # enforces the policy when the request is sent.
            logger.debug("palette row availability unreadable: %s", exc)
            return None

    def _choose(self, item):
        if not self.isVisible():
            return
        send = item.data(Qt.ItemDataRole.UserRole)
        reason = item.data(_REASON_ROLE)
        if send and reason:
            from synapse.panel import capability_view
            if capability_view.blocks(reason):
                # The policy refuses this on every model: say why, send nothing.
                self.close()
                self.unavailable.emit(reason)
                return
        if send:
            self.close()
            self.command_selected.emit(send)

    def _cancel(self):
        if self.isVisible():
            self.close()
            self.cancelled.emit()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self._cancel()
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, obj, event):
        if obj is self._search and event.type() == QtCore.QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                self._move(1 if key == Qt.Key.Key_Down else -1)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                it = self._list.currentItem()
                if it:
                    self._choose(it)
                return True
            if key == Qt.Key.Key_Escape:
                self._cancel()
                return True
        return super().eventFilter(obj, event)

    def _move(self, delta):
        n = self._list.count()
        if not n:
            return
        row = self._list.currentRow()
        for _ in range(n):
            row = (row + delta) % n
            if self._list.item(row).data(Qt.ItemDataRole.UserRole):
                self._list.setCurrentRow(row)
                return
