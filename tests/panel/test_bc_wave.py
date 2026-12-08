"""design/bc-wave — direction B + C pins (Joe's ruling 2026-09-05).

One file, one test per spec item, each committed RED before its fix:

  BC-1  the verb rail retires; EXPLAIN / FIX / OPTIMIZE live in the slash
        palette, BUILD HDA in the overflow; the CHAT face is transcript ->
        composer with nothing clipped at 340.
  BC-2  the rail says one truth: a state sentence that never elides.
  BC-3  slash-palette rows breathe on the grid.
  BC-4  one signal per fact at boot; beats on the grid.
  BC-5  the profile row folds into the overflow; the conversation takes >= 50%.
        (J4, Joe's five 2026-09-05, superseded the fold with retire: the
        overflow carries no Profile either - see test_profile_row_retired.)
  BC-6a consent card in the panel's own vocabulary; turn receipt offers revert.
  BC-6b consent surfaces inline on CHAT (gated on the human G3 edit).

Real Qt only (hython 22.0.400 offscreen); skips under stock Python. Builds
against a scratch settings file so the artist's real picks are never read
or written (settings.py honours SYNAPSE_PANEL_SETTINGS).
"""
import os
import sys
import tempfile
import types

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(os.path.dirname(_HERE))
for _p in (_ROOT, os.path.join(_ROOT, "python")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

_hou = types.ModuleType("hou")
sys.modules.setdefault("hou", _hou)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SYNAPSE_REDUCED_MOTION", "1")
if not os.environ.get("SYNAPSE_PANEL_SETTINGS"):
    os.environ["SYNAPSE_PANEL_SETTINGS"] = os.path.join(
        tempfile.mkdtemp(prefix="synapse_bc_"), "panel_settings.json")

try:
    from PySide6 import QtWidgets, QtGui, QtCore
    _HAVE_QT = True
except ImportError:
    try:
        from PySide2 import QtWidgets, QtGui, QtCore
        _HAVE_QT = True
    except ImportError:
        _HAVE_QT = False

if _HAVE_QT:
    try:
        _qapp = getattr(QtWidgets, "QApplication", None)
        if not (isinstance(_qapp, type) and "PySide" in getattr(_qapp, "__module__", "")):
            _HAVE_QT = False
    except Exception:
        _HAVE_QT = False

import pytest

if not _HAVE_QT:
    pytestmark = pytest.mark.skip(reason="PySide unavailable - run via hython")

PROFILES = ("curious", "expert", "ml")
DENSITY = {"curious": "airy", "expert": "standard", "ml": "tight"}
W, H = 340, 760

_APP = None


def _app():
    global _APP
    if _APP is None:
        _APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        from synapse.panel.designsystem import fontload
        fontload.load_application_fonts()
    return _APP


def _panel(profile="expert"):
    """A composed panel at the docking pref width, driven to the CHAT face."""
    _app()
    from synapse.panel.synapse_panel import SynapsePanel
    p = SynapsePanel()
    p._recompose(profile)
    p.resize(W, H)
    p.show()
    _app().processEvents()
    p._set_face("direct")
    p._converse_stack.setCurrentIndex(0)
    _app().processEvents()
    return p


def _chat_face(panel):
    return panel._faces.widget(0)


def _visible_buttons(root):
    return [b for b in root.findChildren(QtWidgets.QAbstractButton) if b.isVisible()]


# --------------------------------------------------------------------- BC-1
def test_verb_rail_retired_and_verbs_reachable():
    from synapse.panel.synapse_panel import SynapsePanel, _QUICK_ACTIONS
    from synapse.panel.tool_palette import ToolPalette
    assert not hasattr(SynapsePanel, "_build_act"), "the verb rail builder must be gone"
    for profile in PROFILES:
        p = _panel(profile)
        try:
            assert not hasattr(p, "_font_btn"), "Aa duplicated the overflow's text-size entries"
            # The three quick actions are palette rows: title = label, send = prompt.
            pal = ToolPalette(p, scale=p._chrome_scale)
            sends = {pal._list.item(i).data(QtCore.Qt.ItemDataRole.UserRole)
                     for i in range(pal._list.count())}
            for _label, prompt in _QUICK_ACTIONS:
                assert prompt in sends, prompt
            pal.close()
            # BUILD HDA is an overflow action.
            menu = p._build_overflow_menu()
            texts = [a.text() for a in menu.actions()]
            assert any(t.startswith("Build HDA") for t in texts), texts
            # The CHAT face is [converse stack] ... [composer]; no act band, no divider.
            face = _chat_face(p)
            lay = face.layout()
            assert lay.itemAt(0).widget() is p._converse_stack
            assert lay.itemAt(lay.count() - 1).widget() is p._input.parentWidget()
            assert not face.findChildren(QtWidgets.QWidget, "DsDivider")
            # Nothing elided at 340 (F1): every visible text-bearing button
            # holds its hint. (The icon-only attach glyph sits at a fixed 52
            # against a 74 hint - F10's attach redesign, out of this wave; the
            # 36px icon draws whole inside 52, so no glyph is cut.)
            clipped = [(b.objectName(), b.text(), b.width(), b.sizeHint().width())
                       for b in _visible_buttons(face)
                       if b.text() and b.width() < b.sizeHint().width()]
            assert not clipped, (profile, clipped)
        finally:
            p.close()


# --------------------------------------------------------------------- BC-2
def _rail(panel):
    return panel._region_cache["_build_rail"]


def _in_a_layout(w):
    parent = w.parentWidget()
    lay = parent.layout() if parent is not None else None
    return lay is not None and lay.indexOf(w) != -1


def test_rail_one_state_sentence_never_elides():
    from synapse.panel.designsystem import tokens as t
    bounds = {"curious": 400, "expert": 380, "ml": 380}
    for profile in PROFILES:
        p = _panel(profile)
        try:
            rail = _rail(p)
            # Exactly one visible text label on the rail besides the wordmark.
            labels = [w for w in rail.findChildren(QtWidgets.QLabel)
                      if w.isVisible() and w.text() and w is not p._wordmark]
            assert labels == [p._header_status], [(w.objectName(), w.text()) for w in labels]
            sentence = p._header_status
            assert sentence.width() >= sentence.sizeHint().width(), (
                profile, sentence.text(), sentence.width(), sentence.sizeHint().width())
            # One truth at boot: not connected (headless), said once.
            assert sentence.text() == t.STATUS["disconnected"][2]
            assert p._mark._state == "disconnected"
            # Nothing on the rail gives way silently (no Ignored policy).
            ignored = [w.objectName() or type(w).__name__
                       for w in rail.findChildren(QtWidgets.QWidget)
                       if w.isVisible()
                       and w.sizePolicy().horizontalPolicy() == QtWidgets.QSizePolicy.Policy.Ignored]
            assert not ignored, ignored
            # Working: Stop shows separately; Connect stays beside Doctor but
            # cannot reconnect until idle. The sentence ignores tool chatter.
            p._set_busy(True)
            _app().processEvents()
            assert p._stop_btn.isVisible() and p._connect_btn.isVisible()
            assert not p._connect_btn.isEnabled()
            for recompose in (p._regate_stop, lambda: p._recompose(profile)):
                recompose()
                _app().processEvents()
                assert p._stop_btn.isVisible() and p._connect_btn.isVisible()
                assert not p._connect_btn.isEnabled()
                row = p._connect_btn.parentWidget().layout()
                assert row.indexOf(p._connect_btn) < row.indexOf(p._doctor_btn)
                # Stop now belongs directly below Send in the composer.
                assert p._stop_btn.parentWidget() is p._input
                assert p._stop_btn.geometry().top() > p._send_btn.geometry().bottom()
                assert p._stop_btn.geometry().right() == p._send_btn.geometry().right()
                assert p._stop_btn.width() == p._send_btn.width()
                assert p._stop_btn.width() >= p._stop_btn.sizeHint().width()
            assert sentence.text() == t.STATUS["working"][2]
            p._on_tool_status("houdini_render", "running", "")
            assert sentence.text() == t.STATUS["working"][2]
            p._on_stop()
            assert sentence.text().startswith("Stopping")
            assert sentence.width() >= sentence.sizeHint().width()
            p._set_busy(False)
            _app().processEvents()
            assert sentence.text() == "Result ready"
            assert p._connect_btn.isVisible() and not p._stop_btn.isVisible()
            assert p._connect_btn.isEnabled()
            # The rail fits the docking bound for its density.
            assert rail.minimumSizeHint().width() <= bounds[profile], (
                profile, rail.minimumSizeHint().width())
            # The chrome that left the rail is read through the overflow.
            texts = [a.text() for a in p._build_overflow_menu().actions()]
            # PNL-L3A (ruling R2-misc, "one registry, one name"): the overflow
            # action was renamed Palette -> Commands so the surface carries one
            # name across the footer button, the placeholder and this menu.
            # Amended by declaration; the predicate (the chrome that left the
            # rail is reachable here) is unchanged.
            for want in ("Commands", "Ground the corpus", "Health", "Help"):
                assert any(x.startswith(want) for x in texts), (want, texts)
            # The Local only switch reads the selected Project rules each build.
            [local_only] = [a for a in p._build_overflow_menu().actions() if a.text() == "Local only"]
            checked, enabled, _ = p._local_only_state()
            assert local_only.isCheckable()
            assert (local_only.isChecked(), local_only.isEnabled()) == (checked, enabled)
            # Under saved Local only rules the action reads checked, and
            # unticking it writes the rules; unreadable rules disable it.
            import os, tempfile
            from synapse import model_access as access
            prior = os.environ.get("SYNAPSE_MODEL_POLICY")
            with tempfile.TemporaryDirectory() as rules_dir:
                rules = os.path.join(rules_dir, "model_access.json")
                os.environ["SYNAPSE_MODEL_POLICY"] = rules
                try:
                    access.save_policy("local_only", path=rules)
                    [local_only] = [a for a in p._build_overflow_menu().actions() if a.text() == "Local only"]
                    assert local_only.isChecked() and local_only.isEnabled()
                    local_only.trigger()
                    assert access.load_policy().mode == "ask"
                    [local_only] = [a for a in p._build_overflow_menu().actions() if a.text() == "Local only"]
                    assert not local_only.isChecked()
                    with open(rules, "w", encoding="utf-8") as handle:
                        handle.write("{")
                    [local_only] = [a for a in p._build_overflow_menu().actions() if a.text() == "Local only"]
                    assert local_only.isChecked() and not local_only.isEnabled()
                finally:
                    if prior is None:
                        os.environ.pop("SYNAPSE_MODEL_POLICY", None)
                    else:
                        os.environ["SYNAPSE_MODEL_POLICY"] = prior
                    access.revoke_session_approvals()
            # Hidden owners: constructed for their writers, in no layout.
            # (Joe's Addendum 2: the model token is NOT one of them - it
            # stays visible top right; see test_author_token_visible_top_right.)
            for name in ("_foot_label", "_foot_dot", "_meter_lbl", "_palette_hint",
                         "_corpus_btn", "_help_btn"):
                w = getattr(p, name)
                assert not w.isVisible() and not _in_a_layout(w), name
            assert not hasattr(p, "_observe")
            assert not hasattr(p, "_health_strip")
        finally:
            p.close()


def test_author_token_visible_top_right():
    """The model remains visible; Soft Editorial uses a friendly sans label.

    The 2026-09-23 approval changes the presentation from an exact mono token
    to a human-readable name, while accessible text retains exact identity.
    Geometry, a readable type floor and direct access to the picker remain.
    """
    from synapse.panel.designsystem import tokens as t, fontload
    _app()   # a QFont before the QApplication is a silent hython abort
    sans = QtGui.QFontInfo(fontload.apply_family(QtGui.QFont(), mono=False)).family()
    for profile in PROFILES:
        p = _panel(profile)
        try:
            rail = _rail(p)
            tok = p._author_lbl
            assert tok.isVisible() and _in_a_layout(tok), profile
            assert tok.text() and tok.text() == p._author_display_label(), tok.text()
            assert tok.accessibleName() == "Generation model: " + p._provider_id + "/" + p._active_model()
            assert tok.minimumWidth() >= tok.sizeHint().width(), (
                profile, tok.minimumWidth(), tok.sizeHint().width())
            assert tok.width() >= tok.sizeHint().width(), (
                profile, tok.text(), tok.width(), tok.sizeHint().width())
            # Top right of the rail: right edge inside the rail's gutter, on
            # the wordmark's row (the identity row), right of the panel's midline.
            tl = tok.mapTo(rail, QtCore.QPoint(0, 0))
            wl = p._wordmark.mapTo(rail, QtCore.QPoint(0, 0))
            assert tl.x() + tok.width() <= rail.width() - t.GUTTER + 1, (
                profile, tl.x(), tok.width(), rail.width())
            assert tl.x() > rail.width() // 2, (profile, tl.x())
            assert abs((tl.y() + tok.height() // 2) - (wl.y() + p._wordmark.height() // 2))                 <= p._wordmark.height(), (profile, tl.y(), wl.y())
            # The readable model name uses the prose family; IDs remain in
            # the accessible name and picker details, not a mono headline.
            f = tok.font()
            assert QtGui.QFontInfo(f).family() == sans
            assert QtGui.QFontInfo(f).pixelSize() >= t.scaled(t.SIZE_BODY, p._chrome_scale)
            assert f.weight() == t.WEIGHT_REGULAR
            # Never in the overflow.
            texts = [a.text() for a in p._build_overflow_menu().actions()]
            assert tok.text() not in texts
            # G3 target floor: the token is a click target >= 26px tall.
            assert tok.sizeHint().height() >= 26, tok.sizeHint().height()
        finally:
            p.close()


def _hue_buckets(widget):
    """The review's hue predicate (REVIEW.md, P1 / F4): 15-degree hue buckets
    over every chromatic pixel (chroma > 24) of an offscreen grab of the
    widget - the same arithmetic as the acceptance's Pillow line, on Qt."""
    import colorsys
    img = widget.grab().toImage().convertToFormat(QtGui.QImage.Format.Format_RGB888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    raw = bytes(img.constBits())
    colours = set()
    for y in range(h):
        row = raw[y * bpl:y * bpl + 3 * w]
        colours.update(zip(row[0::3], row[1::3], row[2::3]))
    return {int(colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)[0] * 360) // 15
            for r, g, b in colours if max(r, g, b) - min(r, g, b) > 24}


def test_chat_face_uses_stable_model_identity_with_separate_status():
    """The 2026-09-24 color approval matches model selection to the coral ring.

    This deliberately supersedes J1's model-as-status-light color contract.
    State remains observable and truthful, but may not recolor the model.
    The limited accent palette is still measured on the composed panel.
    """
    import re
    from synapse.panel.designsystem import tokens as t, qss
    assert t.MODEL_ACCENT == t.CHAT_ASSISTANT
    sheet = qss.stylesheet()
    blocks = {m.group(1) or "rest": m.group(2).lower() for m in
              re.finditer(r"QPushButton#DsAuthor(:hover)?\s*\{([^}]*)\}", sheet)}
    assert set(blocks) == {"rest", ":hover"}, list(blocks)
    for name, body in blocks.items():
        assert t.MODEL_ACCENT.lower() in body, (name, body)
        for hue in (t.CHAT_USER, t.CONIFEROUS):
            assert hue.lower() not in body, (name, hue)
    # Liveness can remain a widget property, but no color override may change
    # the visual identity of the selected model.
    live = {m.group(1): m.group(2).lower() for m in
            re.finditer(r'QPushButton#DsAuthor\[liveness="(\w+)"\]\s*\{([^}]*)\}', sheet)}
    for name, body in live.items():
        color = re.search(r"(?:^|;)\s*color\s*:\s*([^;]+)", body)
        assert color is None or color.group(1).strip() == t.MODEL_ACCENT.lower(), (name, body)
    for profile in PROFILES:
        p = _panel(profile)
        pid0 = p._provider_id
        try:
            # Drive both connection edges explicitly: the suite's hou stub
            # may already have supplied a synthetic connected context at boot.
            p._conn_state = "disconnected"
            p._render_state()
            _app().processEvents()
            rest = _hue_buckets(p)
            assert len(rest) <= 3, (profile, sorted(rest))
            assert 0 in rest, (profile, "SYNAPSE coral missing", sorted(rest))
            assert p._author_lbl.property("liveness") == "off"
            assert p._author_lbl.palette().color(QtGui.QPalette.ButtonText) == QtGui.QColor(t.MODEL_ACCENT)
            p._set_provider("ollama")        # keyless engine: keyed without a secret
            p._apply_context({"frame": 1, "selected_nodes": [], "scene_file": ""})
            _app().processEvents()
            connected = _hue_buckets(p)
            assert len(connected) <= 4, (profile, sorted(connected))
            assert 0 in connected, (profile, sorted(connected))
            assert p._author_lbl.property("liveness") == "live"
            assert p._author_lbl.palette().color(QtGui.QPalette.ButtonText) == QtGui.QColor(t.MODEL_ACCENT)
            p._set_busy(True)
            _app().processEvents()
            assert p._author_lbl.property("liveness") == "working"
            assert p._author_lbl.palette().color(QtGui.QPalette.ButtonText) == QtGui.QColor(t.MODEL_ACCENT)
            p._set_busy(False)
            _app().processEvents()
            assert p._author_lbl.property("liveness") == "live"
            assert p._author_lbl.palette().color(QtGui.QPalette.ButtonText) == QtGui.QColor(t.MODEL_ACCENT)
        finally:
            p._set_provider(pid0)            # the module-wide scratch file stays on its pick
            p.close()


# --------------------------------------------------------------------- BC-3
DENSITIES = ("airy", "standard", "tight")


def _ds_root(density, w=W, h=396):
    """A DsRoot stamped with a density - the opener the popups read."""
    from synapse.panel.designsystem import qss
    root = QtWidgets.QWidget()
    root.setObjectName("DsRoot")
    root.setProperty("density", density)
    root.setStyleSheet(qss.stylesheet())
    root.resize(w, h)
    root.show()
    _app().processEvents()
    return root


def _open_palettes(root):
    """Both palettes as the opener shows them (ToolPalette grows toward the
    opener until six rungs show; CommandPaletteWidget is capped at 400)."""
    from synapse.panel.tool_palette import ToolPalette
    from synapse.panel.command_palette import CommandPaletteWidget
    tp = ToolPalette(root)
    tp.show()
    cp = CommandPaletteWidget(root)
    cp.show_palette()
    _app().processEvents()
    return tp, cp


def _heads_and_rows(lst):
    items = [lst.item(i) for i in range(lst.count())]
    sel = QtCore.Qt.ItemFlag.ItemIsSelectable
    return ([it for it in items if not (it.flags() & sel)],
            [it for it in items if it.flags() & sel], items)


def test_palette_rows_breathe():
    """Ruling item 3: the option list gets real vertical rhythm from the roles.

    Rows are SPACE_XL (40) boxes on a 48/52/46 pitch (the list is a `stack`
    consumer: view spacing 4/6/3 paid on both sides = gap(SPACE_SM) between
    rows), group heads are SPACE_48 cells wearing the rhythm-label eyebrow
    (mono, upper, SEND +0.08em), and at least five options read whole at
    340x396 standard - for the slash palette AND the Ctrl+K palette."""
    from synapse.panel.designsystem import tokens as t
    _app()
    for density in DENSITIES:
        # The opener is the panel at the wave's docking size (340x760).
        root = _ds_root(density, h=H)
        try:
            for pal in _open_palettes(root):
                name = type(pal).__name__
                lst = pal._list
                heads, rows, items = _heads_and_rows(lst)
                assert heads and len(rows) >= 5, (name, len(heads), len(rows))
                gap = t.gap(t.SPACE_XS, density)
                # Five options read whole at the size the opener shows the
                # popup (a 396 ToolPalette holds a head + three: the search,
                # two axis grids and the legend own the rest, so it grows
                # toward the opener - never past it - until six rungs show).
                if density == "standard":
                    vp_h = lst.viewport().height()
                    full = [it for it in rows
                            if lst.visualItemRect(it).top() >= 0
                            and lst.visualItemRect(it).bottom() < vp_h]
                    assert len(full) >= 5, (name, pal.height(), vp_h, len(full))
                    assert pal.height() <= root.height() - t.SPACE_LG, (name, pal.height())
                # Row box and pitch, measured at the design size 340x396.
                pal.resize(W, 396)
                _app().processEvents()
                assert lst.spacing() == gap, (name, density, lst.spacing(), gap)
                # Row box and pitch: the first two adjacent option rows.
                pair = next((items[i], items[i + 1]) for i in range(len(items) - 1)
                            if items[i] in rows and items[i + 1] in rows)
                r0, r1 = lst.visualItemRect(pair[0]), lst.visualItemRect(pair[1])
                assert r0.height() == t.SPACE_XL, (name, density, r0.height())
                assert r1.y() - r0.y() == t.SPACE_XL + 2 * gap, (name, density, r1.y() - r0.y())
                # Group head: one SPACE_48 cell, the eyebrow type.
                h0 = lst.visualItemRect(heads[0])
                assert h0.height() == t.SPACE_48, (name, density, h0.height())
                f = heads[0].font()
                assert f.capitalization() == QtGui.QFont.Capitalization.AllUppercase, name
                assert abs(f.letterSpacing() - 108.0) < 0.05, (name, f.letterSpacing())
                pal.close()
        finally:
            root.close()


def _assert_rows_fit(lst, name):
    """No row is cut mid-word: nothing scrolls sideways, every row's rect sits
    inside the viewport (so a title wider than the view elides right - the
    view's mode - instead of widening the list), and a row whose full title
    exceeds the view carries that title whole on its tooltip. The fit is
    exercised, not vacuous: the data set holds rows wider than 340."""
    vp = lst.viewport().width()
    fm = QtGui.QFontMetrics(lst.font())
    rows = [it for it in (lst.item(i) for i in range(lst.count()))
            if it.flags() & QtCore.Qt.ItemFlag.ItemIsSelectable]
    assert rows, name
    assert lst.horizontalScrollBar().maximum() == 0, (name, lst.horizontalScrollBar().maximum())
    assert lst.textElideMode() == QtCore.Qt.TextElideMode.ElideRight, name
    over = [it for it in rows if fm.horizontalAdvance(it.text()) > vp]
    assert over, (name, vp, "no row wider than the view - the elision would be unexercised")
    for it in rows:
        r = lst.visualItemRect(it)
        assert 0 < r.width() <= vp, (name, it.text(), r.width(), vp)
    # Every word of a row that elides is readable whole on its tooltip (the
    # Ctrl+K tooltip is HTML: read it as the plain text it shows).
    import re
    rich = (getattr(getattr(QtGui, "Qt", None), "mightBeRichText", None)
            or getattr(QtCore.Qt, "mightBeRichText"))      # PySide 6.8: QtGui.Qt
    for it in over:
        tip = it.toolTip()
        if rich(tip):                           # what QToolTip itself decides
            doc = QtGui.QTextDocument()
            doc.setHtml(tip)
            tip = doc.toPlainText()
        plain = tip
        # '.' stays out of the token class: the Ctrl+K row shapes its own
        # description as desc[:52] + '...' (a prefix the tooltip completes).
        words = [w for w in re.findall(r"[\w/:-]+", it.text()) if re.search(r"\w", w)]
        missing = [w for w in words if w not in plain]
        assert words and not missing, (name, it.text(), missing, plain)


def test_palette_rows_never_cut_at_340():
    """CRUX repair (2026-09-05, 'palette rows cut mid-word' - the wave's own
    item 3, blocker F1's class): as the panel opens it at 340 the slash
    palette takes the dock's width - not the 256px sizeHint adjustSize()
    shrank it to - sits inside the dock horizontally, and no row is cut
    mid-word behind a horizontal scrollbar: a row wider than the view elides
    right with its whole title on the tooltip. The Ctrl+K palette is under
    the same rule."""
    from synapse.panel.command_palette import CommandPaletteWidget
    for profile in PROFILES:
        p = _panel(profile)
        try:
            p._open_palette()
            _app().processEvents()
            pal = p._palette
            assert pal.isVisible(), profile
            assert pal.width() == p.width(), (profile, pal.width(), p.width())
            # Inside the dock horizontally, client rect against client rect.
            # Qt places an unshown window by its FRAME, and the offscreen QPA
            # charges the frameless popup the 2px frame it never gets (the
            # panel's own client sits at frame + 2 for the same reason), so
            # that platform offset is the tolerance - 0 on a real seat.
            left = p.mapToGlobal(QtCore.QPoint(0, 0)).x()
            tol = p.geometry().x() - p.frameGeometry().x()
            pal_left = pal.mapToGlobal(QtCore.QPoint(0, 0)).x()
            assert left <= pal_left and pal_left + pal.width() <= left + p.width() + tol, (
                profile, pal_left, pal.width(), left, p.width(), tol)
            _assert_rows_fit(pal._list, type(pal).__name__)
            pal.close()
            cp = CommandPaletteWidget(p)
            cp.show_palette()
            _app().processEvents()
            _assert_rows_fit(cp._list, type(cp).__name__)
            cp.close()
        finally:
            p.close()


# --------------------------------------------------------------------- BC-4
def test_one_signal_per_fact_at_boot():
    """Ruling item 5 (ADHD spacing, light touch): outside the transcript the
    CHAT face says its idle state ONCE (the rail sentence) - the ribbon is
    absence, not 'no scene context'; the composer tells '/' exactly once
    (back in the placeholder since PNL-L3A - the composer is the control that
    answers '/', so it is the control that says so; G3 pins the telling, not
    the site) and its legend sits at
    the chrome floor; the
    composer is a `stack` (grip / input / legend at 4/6/3); the recall card
    is a `band` through the applier, with no exemption lines left."""
    import io
    from synapse.panel.designsystem import tokens as t, rhythm
    src = open(os.path.join(_ROOT, "python", "synapse", "panel", "recall_card.py"),
               encoding="utf-8").read()
    assert "rhythm-exempt" not in src, "recall_card.py still carries exemption lines"
    for profile in PROFILES:
        p = _panel(profile)
        try:
            density = DENSITY[profile]
            assert p._ctx_label.text() == "", (profile, p._ctx_label.text())
            khint = p._khint
            assert QtGui.QFontInfo(khint.font()).pixelSize() >= t.scaled(t.SIZE_SMALL, p._chrome_scale), (
                profile, QtGui.QFontInfo(khint.font()).pixelSize())
            # The telling has MOVED twice and was never weakened: CRIT.md
            # 2026-09-15 #16 sent it to the Commands tooltip, PNL-L3A brought
            # it back to the placeholder (a hint behind a hover is not a
            # telling) in copy that still reads whole at 340. Still exactly one
            # '/' across the composer's surfaces at boot - that is the pin.
            tellings = (p._input.placeholderText().count("/")
                        + khint.text().count("/")
                        + p._commands_btn.toolTip().count("/"))
            assert tellings == 1, (profile, p._input.placeholderText(),
                                   khint.text(), p._commands_btn.toolTip())
            composer = p._input.parentWidget()
            assert composer.property("rhythm_role") == "stack"
            assert composer.layout().spacing() == t.gap(t.SPACE_XS, density), (
                profile, composer.layout().spacing())
            # No hand-added spacer between the input row and the legend.
            assert all(composer.layout().itemAt(i).spacerItem() is None
                       for i in range(composer.layout().count()))
            card = p._recall_card
            assert card.property("rhythm_role") == "band"
            rhythm.apply(card, density)
            m = card.layout().contentsMargins()
            assert card.layout().spacing() == 0
            assert (m.left(), m.top(), m.right(), m.bottom()) == (0, 0, 0, 0)
        finally:
            p.close()


def test_composer_telling_reads_whole_at_340():
    """CRUX repair (2026-09-05, "the only '/' telling is cut mid-sentence"):
    the composer's one '/' telling (the placeholder, off it only between
    CRIT.md 2026-09-15 #16 and PNL-L3A; G3 pins the telling, not the site),
    and a QTextEdit placeholder sits outside the labels no-elide predicate,
    so this pins it directly. Held constant: nothing on screen the artist
    cannot read at 340. In every profile at 340x760 the placeholder's advance
    in the input's own font fits the viewport's text width (viewport minus the
    document margin both sides - the rect QTextEdit paints it in), so it reads
    whole on one line; and the composer still tells '/' exactly once."""
    for profile in PROFILES:
        p = _panel(profile)
        try:
            inp = p._input
            text = inp.placeholderText()
            fm = QtGui.QFontMetrics(inp.font())
            margin = int(inp.document().documentMargin())
            avail = inp.viewport().width() - 2 * margin
            assert fm.horizontalAdvance(text) <= avail, (
                profile, text, fm.horizontalAdvance(text), avail)
            # Telling carried by the placeholder again (PNL-L3A); the
            # no-wrap predicate above is untouched and still the point.
            assert (text.count("/") + p._khint.text().count("/")
                    + p._commands_btn.toolTip().count("/")) == 1, (
                text, p._khint.text(), p._commands_btn.toolTip())
        finally:
            p.close()


# --------------------------------------------------------------------- BC-5
def _overflow_actions(menu):
    """Every QAction reachable from ``menu``, submenus included."""
    out = []
    for act in menu.actions():
        out.append(act)
        sub = act.menu()
        if sub is not None:
            out.extend(_overflow_actions(sub))
    return out


def test_profile_row_retired():
    """Ruling item 6 (BC-5) folded the profile row into the overflow so the
    conversation holds a majority of the pane. RULING_JOE_FIVE J4 (2026-09-05)
    supersedes the fold with retire: the profile switch leaves the UI, so
    the overflow carries no submenu titled 'Profile' and no profile action
    anywhere (retargeted from the 'Profile >' / three checkable actions /
    trigger-recomposes-live pins - moved with the ruling, not weakened).
    Held from BC-5: no DsTabRow in the composed tree, and the measured goal
    chat.h / 760 >= 0.5 in every
    density at 340x760 - still driven per density through _panel(profile)
    -> _recompose, which is machinery, not an artist-reachable switch."""
    from synapse.panel.synapse_panel import SynapsePanel
    assert not hasattr(SynapsePanel, "_build_mode_bar"), "the tab strip builder must be gone"
    assert not hasattr(SynapsePanel, "_build_profile_actions"), "the overflow actions must be gone (J4)"
    for profile in PROFILES:
        p = _panel(profile)
        try:
            assert not p.findChildren(QtWidgets.QWidget, "DsTabRow"), profile
            # Artist-requested 2026-09-22: remove TOKEN and the now-redundant
            # CHAT switcher in every density. The geometry goal is unchanged.
            assert p._face_pills == {}
            assert not [b for b in p.findChildren(QtWidgets.QAbstractButton)
                        if b.text() in ("CHAT", "TOKEN")]
            menu = p._build_overflow_menu()
            # Reach submenus through the parent (findChildren keeps C++
            # ownership with the menu; a bare QAction.menu() wrapper does not).
            titles = [m.title() for m in menu.findChildren(QtWidgets.QMenu)]
            assert "Profile" not in titles, titles
            leaks = [(a.text(), a.data()) for a in _overflow_actions(menu)
                     if a.isCheckable() and a.data() in PROFILES]
            assert not leaks, leaks
            # The conversation takes the majority at rest. Two readings, both
            # honest: (a) at first run L5-22 opens the composer divider at half
            # the space the chat and the prompt share (settings
            # .composer_start_height), so the transcript is never smaller than
            # the prompt; (b) with the composer at its floor - the state the
            # ruling's instrument (measure_regions.py) reads - the transcript
            # holds >= 50% of the 760 pane. Chrome (rail + ribbon + insets) is
            # what BC-5 governs; the divider is the artist's (L6).
            assert p._chat.height() >= p._input.height(), (
                profile, p._chat.height(), p._input.height())
            p._input.set_user_height(p._input._floor)
            _app().processEvents()                 # the composer's own LayoutRequest
            _chat_face(p).layout().activate()      # then the face re-lays
            _app().processEvents()
            share = p._chat.height() / H
            assert share >= 0.5, (profile, p._chat.height(), share)
        finally:
            p.close()


# -------------------------------------------------------------------- BC-6a
def _proposal(level):
    return {"proposal_id": "p-%s" % level, "level": level,
            "operation": "delete_node" if level == "review" else "submit_render",
            "agent_id": "HANDS", "description": "bc-wave probe", "created_at": ""}


def _verbs(card):
    return {b.text(): b for b in card.findChildren(QtWidgets.QPushButton, "DsVerb")}


def _tags(card):
    return [w for w in card.findChildren(QtWidgets.QLabel)
            if w.property("rhythm_role") == "tag" and w.isVisible()]


def test_consent_card_vocabulary():
    """F4: the consent card speaks the panel's own vocabulary - a DsCard with
    the three bands, DsVerb verbs at the 26px / SPACE_32 target floor; REVIEW
    gets '<- REVERT' (CLAUDE.md 1.2: REVIEW continues unless rejected, so the
    verb after the fact is a revert); a decision reads as a tag, never a hue.

    CRIT.md 2026-09-15 ranked change 2 (P6 + P1) moved the level half of this
    pin. It used to hold "the level as a `tag` (HOT_SOFT only via
    status=BLOCKED for CRITICAL), APPROVE the one accented thing on the card,
    REJECT hot" - three assertions on an anatomy the crit deleted, because the
    tag shipped the enum "APPROVE" one band above a footer verb "APPROVE" that
    meant something else (gate_widget.py:218 vs :265), while the authored
    GATE_LEVELS phrases (tokens.py:624-627) had zero references anywhere.

    The mechanism the pin exists to protect is unchanged and still pinned: the
    level must be legible on the card, and the two verbs must not read as
    equals. What it pins now is the anatomy that carries them -

      - the header says the GATE_LEVELS phrase, sentence case, in the sans
        label role (never the rhythm `tag` role, which forces mono +
        AllUppercase + 0.06em via rhythm.py:62-78 and would ship "APPROVE?");
      - no tag on the card carries the level enum;
      - the hierarchy is weight, not hue: "Approve" bold, "Reject" not, and
        nothing on the card is accented. A timeout defaults to rejection
        (CLAUDE.md 1.2.1), so Approve is the consequential verb;
      - CRITICAL, which used to be the one BLOCKED tag, is carried by its
        phrase "Confirm" plus the body line "Arbitrary code execution".
    """
    import inspect
    from synapse.panel import gate_widget as gw
    from synapse.panel.designsystem import tokens as t, rhythm
    src = inspect.getsource(gw)
    assert "_LEVEL_COLORS" not in src, "level hues must be gone from the module"
    for density in DENSITIES:
        root = _ds_root(density, h=760)
        try:
            cards = {}
            for level in ("review", "approve", "critical"):
                card = gw._ProposalCard(_proposal(level), parent=root)
                root.layout() or QtWidgets.QVBoxLayout(root)
                root.layout().addWidget(card)
                cards[level] = card
            rhythm.apply(root, density)
            root.show()
            _app().processEvents()
            for level, card in cards.items():
                assert card.objectName() == "DsCard", level
                assert card.property("rhythm_role") == "band", level
                assert card.layout().spacing() == 0
                for band in ("DsCardHeader", "DsCardBody", "DsCardFooter"):
                    assert card.findChildren(QtWidgets.QWidget, band), (level, band)
                verbs = _verbs(card)
                if level == "review":
                    assert list(verbs) == ["← REVERT"], list(verbs)
                    assert verbs["← REVERT"].property("tone") in (None, ""), level
                else:
                    assert set(verbs) == {"Reject", "Approve"}, list(verbs)
                    # CRIT ranked change 2: hierarchy in weight, not hue.
                    assert verbs["Approve"].font().bold(), level
                    assert not verbs["Reject"].font().bold(), level
                    for text, v in verbs.items():
                        assert v.property("tone") in (None, ""), (level, text)
                # Nothing on the card is accented any more (the APPROVE accent
                # went with the tone; F4's "never a hue" now covers the verbs).
                accented = [w for w in card.findChildren(QtWidgets.QWidget)
                            if w.property("tone") == "accent"]
                assert accented == [], (level, [w.property("tone") for w in accented])
                for text, v in verbs.items():
                    assert v.isVisible(), (level, text)
                    assert min(v.width(), v.height()) >= 26, (level, text, v.width(), v.height())
                    assert v.height() >= t.SPACE_32, (level, text, v.height())
                # The header says the phrase the card owns, as a sans
                # label-role title - never the enum, never a rhythm tag.
                phrase = t.GATE_LEVELS[level.upper()][1]
                assert card._badge.text() == phrase, (level, card._badge.text())
                assert card._badge.property("role") == "label", level
                assert card._badge.property("rhythm_role") in (None, ""), level
                assert card._badge.font().pixelSize() == t.scaled(t.SIZE_UI, 1.0), level
                assert not card._badge.font().bold(), level
                assert card._badge.text() != level.upper(), level
                assert not [w for w in _tags(card) if w.text() == level.upper()], (
                    level, [w.text() for w in _tags(card)])
                # CRITICAL is carried by "Confirm" + the body line, not a hue.
                if level == "critical":
                    assert phrase == "Confirm", phrase
                    assert card._critical_label is not None
                    assert card._critical_label.text() == "Arbitrary code execution"
                    assert card._critical_label.isVisible()
            # A decision is a tag, never a hue: verbs hide, the card disables.
            card = cards["approve"]
            card.mark_decided("rejected")
            _app().processEvents()
            assert all(not v.isVisible() for v in _verbs(card).values())
            decided = [w for w in _tags(card) if w.text() == "REJECTED"]
            assert decided and decided[0].property("status") == "BLOCKED"
            assert not card.isEnabled()
            # Not recorded: a tag too, and the card stays live (RULING 18).
            card = cards["critical"]
            card.mark_gate_unreachable()
            _app().processEvents()
            assert card.isEnabled() and all(v.isVisible() for v in _verbs(card).values())
            assert any(w.text() == "NOT RECORDED" and w.property("status") == "BLOCKED"
                       for w in _tags(card))
        finally:
            root.close()


def test_turn_receipt_offers_revert_on_chat():
    """F11: after a quiet turn that changed the scene, the CHAT surface offers
    an artist-clickable REVERT (the turn receipt in the consent slot); it is
    gone again once the artist sends the next message."""
    from unittest import mock
    from synapse.server import session_store
    for profile in PROFILES:
        p = _panel(profile)
        try:
            p._start_worker = lambda: None     # the seam under test is the UI, not the worker
            p._set_busy(True)
            p._on_tool_status("houdini_create_node", "running", "/obj/geo1")
            p._on_tool_status("houdini_create_node", "done", "/obj/geo1")
            with mock.patch.object(session_store, "save_conversation", lambda *a, **k: True):
                p._on_done()               # never the artist's session store
            _app().processEvents()
            assert p._faces.currentIndex() == 0, profile
            face = _chat_face(p)
            reverts = [b for b in face.findChildren(QtWidgets.QAbstractButton)
                       if b.isVisible() and "REVERT" in b.text()]
            assert len(reverts) == 1, (profile, [b.text() for b in reverts])
            assert p._consent_slot.isVisible()
            assert p._consent_slot.property("rhythm_role") == "card"
            badge = [w for w in p._consent_slot.findChildren(QtWidgets.QLabel)
                     if w.isVisible() and "CHANGE" in w.text()]
            assert badge and badge[0].property("rhythm_role") == "tag", profile
            # F11 measures whether a new send CLEARS the receipt. It does not
            # measure consent -- but _hide_turn_receipt() (synapse_panel.py:3156)
            # sits DOWNSTREAM of the consent gate at :3132, so _send cannot reach
            # it without a permitted connection. The env supplies a real key, so
            # a real cloud spec is built and the gate legitimately asks.
            #
            # Stub the ANSWER, keep the GATE. _prepare_connection, _route_connection
            # and the whole post-gate _send body stay real; the only thing removed
            # is the reply to a question this test does not ask.
            #
            # NOT a pre-issued session grant: writing a real approval keyed to the
            # artist's key digest into the process-global consent anchor would
            # silently pre-approve every later _send in the same hython process.
            #
            # What this stops covering: that _allow_connection's early returns
            # actually admit a permitted connection. Owned by
            # tests/test_model_session_access.py, tests/test_panel_reload_memory_owner.py:153
            # and tests/test_first_session_panel.py:36 (the DECLINE half).
            assert p._prepare_connection is not None
            gate = mock.Mock(return_value=True)
            p._allow_connection = gate
            p._send("x")
            _app().processEvents()
            # The compensation for the stub: a regression that made _send stop
            # consulting permission at all still goes red here.
            assert gate.call_count == 1, (profile, gate.call_count)
            assert not any(b.isVisible() and "REVERT" in b.text()
                           for b in face.findChildren(QtWidgets.QAbstractButton)), profile
            assert not p._consent_slot.isVisible()
        finally:
            p.close()


def test_turn_receipt_goes_after_the_artists_own_undo():
    """STALERECEIPT (the recorded GUI check, 2026-10-02): after Edit > Undo the
    receipt stayed and offered to revert a change no longer in the scene. The
    two-second context read carries the undo history's labels; the receipt goes
    when they no longer hold the turn, and stays while the turn is still there
    under whatever the artist did next. The real widgets, the real slot."""
    from unittest import mock
    from synapse.server import session_store
    before = ("Artist: create light", "Load scene")
    after = ("SYNAPSE: Draw camera path",) + before
    scene = {"selected_nodes": [], "current_network": "", "scene_file": "/proj/shot.hip", "frame": 7.0}

    def reverts(panel):
        return [b for b in _chat_face(panel).findChildren(QtWidgets.QAbstractButton)
                if b.isVisible() and "REVERT" in b.text()]

    p = _panel("expert")
    try:
        p._start_worker = lambda: None
        p._set_busy(True)
        p._on_tool_status("synapse_spatial_trail", "running", "")
        p._on_tool_status("synapse_spatial_trail", "done", "")
        with mock.patch.object(session_store, "save_conversation", lambda *a, **k: True):
            p._on_done()
        _app().processEvents()
        assert len(reverts(p)) == 1 and p._consent_slot.isVisible()
        # This file's hou is a bare module, so _on_done read no undo history.
        # Give the turn the record a real session leaves.
        p._turn_undo_before, p._turn_undo_after = before, after

        for labels in (None, after, ("Change Selection",) + after):
            p._apply_context(dict(scene, undo_labels=labels))
            _app().processEvents()
            assert len(reverts(p)) == 1, labels            # still on the stack, or not readable
        p._apply_context(scene)                            # an older caller's context: no labels
        _app().processEvents()
        assert len(reverts(p)) == 1
        assert p._ctx_label.text() == "shot.hip · f7"       # the ribbon still renders

        p._apply_context(dict(scene, undo_labels=before))  # the artist's own Ctrl+Z
        _app().processEvents()
        assert reverts(p) == [] and not p._consent_slot.isVisible()
        assert p._turn_undo_after == after                 # the record stays; REVERT's refusal is the net
        assert p._ctx_label.text() == "shot.hip · f7"
    finally:
        p.close()


# ---------------------------------------------------------------------- W7
def test_wordmark_lockup_measured():
    """Joe's addendum: 'The SYNAPSE title needs to be 1pt larger and 5px
    farther to the right of the orange circle.' Measured at PANEL_PREF_WIDTH
    in every density: the wordmark renders at 15px (chrome scale applied),
    the mark-to-wordmark gap is the identity row's stack gap + WORDMARK_GAP,
    and the wordmark still never elides."""
    from synapse.panel.designsystem import tokens as t
    for profile in PROFILES:
        p = _panel(profile)
        try:
            density = DENSITY[profile]
            rail = _rail(p)
            wm, mark = p._wordmark, p._mark
            assert QtGui.QFontInfo(wm.font()).pixelSize() == round(15 * p._chrome_scale), (
                profile, QtGui.QFontInfo(wm.font()).pixelSize())
            mx = mark.mapTo(rail, QtCore.QPoint(0, 0)).x() + mark.width()
            wx = wm.mapTo(rail, QtCore.QPoint(0, 0)).x()
            assert wx - mx == t.gap(t.SPACE_XS, density) + t.WORDMARK_GAP, (
                profile, wx - mx, t.gap(t.SPACE_XS, density), t.WORDMARK_GAP)
            assert wm.minimumWidth() >= wm.sizeHint().width()
            assert wm.width() >= wm.sizeHint().width(), (profile, wm.width(), wm.sizeHint().width())
        finally:
            p.close()


# -------------------------------------------------------------------- BC-6b
def test_consent_inline_on_chat():
    """Direction C: consent surfaces where the talking happens. A raised
    actionable gate lands its card in the CHAT consent slot and never moves
    the view; quiet state (busy, tool status) shows no card and never moves
    it either; INFORM is ignored; a decision that landed hides the card and
    the slot."""
    for profile in PROFILES:
        p = _panel(profile)
        try:
            gate = p._gate
            assert p._faces.currentIndex() == 0
            # Quiet state first: nothing surfaces, nothing switches.
            p._set_busy(True)
            p._on_tool_status("houdini_render", "running", "")
            _app().processEvents()
            assert p._faces.currentIndex() == 0
            assert not p._consent_slot.isVisible()
            p._set_busy(False)
            # INFORM is noise: no card.
            gate._add_proposal_card({"proposal_id": "p-inform", "level": "inform",
                                     "operation": "create_node"})
            p._on_gate_raised({"proposal_id": "p-inform", "level": "inform",
                               "operation": "create_node"})
            _app().processEvents()
            assert "p-inform" not in gate._cards and not p._consent_slot.isVisible()
            # An actionable gate: the card is on CHAT, inside the slot, with
            # its APPROVE verb; the face does not switch.
            prop = {"proposal_id": "p-x", "level": "approve", "operation": "submit_render",
                    "agent_id": "CONDUCTOR", "description": "render to disk"}
            gate._add_proposal_card(prop)
            p._on_gate_raised(prop)
            _app().processEvents()
            assert p._faces.currentIndex() == 0, profile
            card = gate._cards["p-x"]
            assert card.objectName() == "DsCard"
            assert p._consent_slot.isAncestorOf(card), profile
            assert p._consent_slot.isVisible() and card.isVisible()
            # CRIT ranked change 2: the footer verb is sentence case now.
            approve = [b for b in card.findChildren(QtWidgets.QPushButton, "DsVerb")
                       if b.text() == "Approve"]
            assert approve and approve[0].isVisible()
            # The decision landed (a remote/recorded approval): card + slot hide.
            gate._on_remote_decision("p-x", "approved")
            _app().processEvents()
            assert not card.isVisible() and not p._consent_slot.isVisible(), profile
            assert p._faces.currentIndex() == 0
        finally:
            p.close()
