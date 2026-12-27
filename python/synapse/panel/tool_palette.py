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

import re

try:
    from PySide6 import QtWidgets, QtCore
    from PySide6.QtCore import Qt, Signal
    from PySide6.QtGui import QColor
except ImportError:  # pragma: no cover - Houdini ships PySide6
    from PySide2 import QtWidgets, QtCore
    from PySide2.QtCore import Qt, Signal
    from PySide2.QtGui import QColor

from synapse.panel import palette_groups
from synapse.panel.designsystem import tokens as t
from synapse.panel.designsystem import components as c
from synapse.panel.designsystem import qss
from synapse.panel.designsystem import fontload

try:
    from synapse.panel.tool_filter import (
        classify_tool, PALETTE_VERBS, PALETTE_CONTEXTS,
    )
except Exception:  # pragma: no cover
    classify_tool = None
    PALETTE_VERBS = ("build", "fix", "explain", "optimize", "render")
    PALETTE_CONTEXTS = ("SOP", "LOP", "COP", "Karma", "USD")


def _ctx_rank(ctx):
    return list(PALETTE_CONTEXTS).index(ctx) if ctx in PALETTE_CONTEXTS else len(PALETTE_CONTEXTS)


def _classify(name, title, desc):
    if classify_tool is None:
        return "build", None
    try:
        return classify_tool(name, title, desc)
    except Exception:
        return "build", None

def group_head_item(text, scale=t.FONT_SCALE_DEFAULT, first=True):
    """A palette group head (bc-wave BC-3): one SPACE_48 cell wearing the
    rhythm-label eyebrow - sans, uppercase, LABEL_RHYTHM (+0.08em),
    TEXT_TERTIARY - with the text sitting at the
    bottom of the cell (the label doctrine's 24 above / 12 below inside one
    48 rung). A later head is as much taller as the text is larger, so it stands
    apart from the row above it and near its own. Not selectable, not a row. Shared by both palettes."""
    head = QtWidgets.QListWidgetItem(str(text).upper())
    head.setFlags(Qt.ItemFlag.NoItemFlags)
    head.setSizeHint(QtCore.QSize(0, t.SPACE_48 if first else max(t.SPACE_48, t.scaled(t.SPACE_48, scale))))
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

    WORD, INK = Qt.ItemDataRole.UserRole + 1, Qt.ItemDataRole.UserRole + 2

    def _word(self, option, index):
        """(what stands at the right edge, its rectangle)"""
        word = index.data(self.WORD) or ""
        wide = option.fontMetrics.horizontalAdvance(word) if word else 0
        return word, option.rect.adjusted(option.rect.width() - wide - option.fontMetrics.height() // 2, 0,
                                          -(option.fontMetrics.height() // 2), 0)

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        word, rect = self._word(option, index)
        if word:                # the name ends before the word begins
            option.text = option.fontMetrics.elidedText(
                option.text, Qt.TextElideMode.ElideRight, rect.left() - option.rect.left() - 2 * option.fontMetrics.height())

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        word, rect = self._word(option, index)
        if word:
            painter.save()
            painter.setFont(option.font)
            painter.setPen(QColor(index.data(self.INK) or t.TEXT_TERTIARY))
            painter.drawText(rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, word)
            painter.restore()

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
                  SOP / LOP / COP / Karma / USD
        PRESETS   ten materials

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

    # a) the registry tools the panel gives a model — classified on both axes (verb × context)
    try:
        from synapse.mcp._tool_registry import TOOL_DEFS
        from synapse.panel.command_palette import DROPPED_TOOL_ROWS
        from synapse.panel.worker_policy import is_tool_advertised_for_worker
        for d in TOOL_DEFS:
            name, desc, destr = d[0], d[3], bool(d[6])
            if not is_tool_advertised_for_worker(name):
                continue        # the row asks the model, and the panel refuses it this tool
            if name in DROPPED_TOOL_ROWS:
                continue        # the tool has nothing real to do yet
            title = name.replace("houdini_", "").replace("synapse_", "").replace("_", " ").title()
            verb, ctx = _classify(name, title, desc)
            entries.append(dict(domain=_domain(name), title=title, desc=desc,
                                send="Use the `%s` tool." % name, destructive=destr,
                                verb=verb, context=ctx,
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
            send = (e.command if e.category == "command" else getattr(e, "request", "") or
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
                                destructive=False,
                                verb=getattr(e, "verb", "build"),
                                context=getattr(e, "context", None),
                                panel_answered=answered,
                                group=group, head=head, order=order))
    except Exception:
        pass

    # c) gallery: material presets (build · Karma). The render tiers left in 5.111:
    #    command_palette.DROPPED_RENDER_TIERS says why.
    for m in _MATERIAL_PRESETS:
        pretty = m.replace("_", " ").title()
        entries.append(dict(domain="Materials", title="Material: %s" % pretty,
                            desc="Create a %s material and assign it" % pretty.lower(),
                            send="Create a %s material (houdini_create_material) and assign it "
                                 "to the selected geometry." % m,
                            destructive=False, verb="build", context="Karma",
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


def _answers_typed_lines():
    """Whether the panel reads typed lines itself, so a row can be one."""
    try:
        from synapse.panel import prompt_drive
        return prompt_drive.enabled()
    except ImportError:
        return False


def _selected_kind():
    """What is selected in Houdini, for the rows at the top. "" without Houdini. A cheap main-thread read."""
    try:
        import hou
        return palette_groups.kind_of(hou.selectedNodes())
    except Exception:
        return ""


def _question(text):
    """"/why sizex" typed in the prompt opens this list at its "/", so the rest arrives here. The first row is then the
    whole question. Without it Enter sent the best match of the search, which was some other request."""
    said = re.fullmatch(r"\s*/?(trace|why|reach)\s+(\S.*?)\s*", text, re.I)
    if not said:
        return None
    line = "/%s %s" % (said.group(1).lower(), said.group(2))
    return {"title": line, "desc": "Answered by reading the scene, with no model.", "send": line, "destructive": False,
            "context": "", "head": "ASK"}


class ToolPalette(QtWidgets.QWidget):
    """Frameless fuzzy palette over tools + recipes + commands + galleries."""

    command_selected = Signal(str)  # selected canonical command or prompt
    cancelled = Signal()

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
        self._load()

        lay = QtWidgets.QVBoxLayout(self)

        self._search = QtWidgets.QLineEdit()
        self._search.setObjectName("DsField")
        # PNL-L3A: one name for the surface. The count told the artist how big
        # the registry is, which is the palette's problem, not theirs.
        self._search.setPlaceholderText("Search commands…")
        self._search.textChanged.connect(self._refilter)
        self._search.installEventFilter(self)
        lay.addWidget(self._search)

        # The groups are the order of the work. They replaced DO x WHERE (2026-12-27).
        self._group = None
        self._group_chips = {}
        lay.addLayout(self._build_groups())
        self._style_chips()

        self._empty = c.label("No matches. Try another word, or search all groups.", role="caption", scale=self._scale)
        self._empty.setWordWrap(True)
        lay.addWidget(self._empty)
        self._reset = c.Button("Clear the search", variant="ghost")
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
        # What a row does to the scene is told on the row, not repeated here.
        hint = c.label("A group shows all its tools \u00b7 Esc closes", role="caption", scale=self._scale)
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self._populate(self._visible())
        qss.prepare_sweep_b_popup(self, self._scale)
        self._search.setFocus()

    # ------------------------------------------------------------------
    def _build_groups(self):
        """"All" and the seven groups, two rows of four, in the order a CG supervisor works."""
        row = QtWidgets.QGridLayout()
        for index, group in enumerate([None, *range(len(palette_groups.GROUPS))]):
            text, head = ("All", "The main rows of every group") if group is None else palette_groups.GROUPS[group]
            btn = QtWidgets.QPushButton(text)
            btn.setObjectName("DsChip")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFlat(True)
            btn.setToolTip(head)
            btn.setAccessibleName(head if group is not None else "All groups")
            btn.clicked.connect(lambda _=False, g=group: self._set_group(g))
            self._group_chips[group] = btn
            row.addWidget(btn, index // 4, index % 4)
        for column in range(4):
            row.setColumnStretch(column, 1)
        return row

    def _load(self):
        """The rows in their places, and what is selected. Called at each opening."""
        self._rows = palette_groups.arrange(_load_entries(), answers=_answers_typed_lines())
        self._selected = _selected_kind()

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
        self._load()
        self._group = None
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

    def _set_group(self, group):
        """Show one group, or all of them again when it is pressed twice."""
        self._group = None if self._group == group else group
        self._style_chips()
        self._refilter(self._search.text())

    def _style_chips(self):
        for group, btn in self._group_chips.items():
            self._style_chip(btn, group == self._group)

    def _style_chip(self, btn, active):
        # Styled by the canonical QPushButton#DsChip[active] QSS rule (Mile 7).
        btn.setProperty("active", bool(active))
        c.repolish(btn)

    # ------------------------------------------------------------------
    def _visible(self, typed=False):
        """What a search looks through: every row, or the chosen group. Without one, the list as it opens."""
        if typed:
            return [e for e in self._rows if self._group is None or e["place"] == self._group]
        rows = palette_groups.browse(self._rows, self._group)
        return rows if self._group is not None else [*palette_groups.for_selection(self._rows, self._selected), *rows]

    def _populate(self, rows, grouped=True):
        # PNL-L3A: group heads describe the BROWSING order (palette_groups).
        # A ranked result set is not in that order, so under a
        # typed query the heads would alternate row by row and say nothing.
        # They are drawn when the list is browsed, not when it is searched.
        self._list.clear()
        self._empty.setVisible(not rows)
        self._reset.setVisible(not rows)
        last_domain = None
        for e in rows:
            group = e["head"]           # one SPACE_48 eyebrow cell (BC-3)
            if grouped and group != last_domain:
                self._list.addItem(group_head_item(group, self._scale, first=last_domain is None))
                last_domain = group
            item = QtWidgets.QListWidgetItem("  " + e["title"])
            item.setData(Qt.ItemDataRole.UserRole, e["send"])
            # The whole title first (a row wider than the view elides right -
            # fit_rows - so the tooltip is where it reads whole), then the
            # description / prompt.
            word, heavy = palette_groups.effect(e)
            item.setToolTip("%s\n%s%s" % (e["title"], e["desc"], "\n\n" + palette_groups.SAYS[word] if word else ""))
            item.setData(_FitRowsDelegate.WORD, word)
            if heavy:                   # amber only where a press can't be taken back
                item.setData(_FitRowsDelegate.INK, t.WARN)
            self._list.addItem(item)
        for i in range(self._list.count()):
            if self._list.item(i).data(Qt.ItemDataRole.UserRole):
                self._list.setCurrentRow(i)
                break

    def _refilter(self, text):
        # PNL-L3A: a chosen group narrows first (it is the artist's
        # explicit answer), then the typed query RANKS what is left instead of
        # flat-filtering it - shared scoring, one implementation, pure python
        # (command_palette.rank_rows). Ties keep the grouped order.
        q = text.strip().lower()
        rows = self._visible(typed=bool(q))
        if q:
            try:
                from synapse.panel.command_palette import rank_rows
            except Exception:
                rows = [e for e in rows
                        if q in e["title"].lower() or q in e["desc"].lower()
                        or q in e["send"].lower()]
            else:
                rows = rank_rows(q, rows)
        asked = _question(text)
        self._populate([asked, *rows] if asked else rows, grouped=not q)

    def _choose(self, item):
        if not self.isVisible():
            return
        send = item.data(Qt.ItemDataRole.UserRole)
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
