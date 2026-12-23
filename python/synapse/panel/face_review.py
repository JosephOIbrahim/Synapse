"""FaceReview — the Review face: *the payoff* (Pentagram pass, Mile 5).

When the work lands, this is the surface that has to be trustworthy enough to
walk away from. It makes the **render the hero** (the only chromatic event),
states a taut benefit **verdict**, credits the **authorship/provenance** like a
named partner (apex_trace / routing_log), surfaces **quality flags** — including
the BL-007 (silent no-output) and BL-008 (silent material-binding loss)
detections — embeds the graduated **GateWidget** for consent, and offers
**accept / commit** with a manual Undo note.

Panel-layer only: ``Commit to /stage`` never writes the USD substrate itself.
No commit path exists yet, so it raises no gate either: the panel says so in
chat (PUX-03). Every dependency is optional so the face always instantiates.
"""

import os

try:
    from PySide6 import QtWidgets, QtGui, QtCore
    from PySide6.QtCore import Qt, Signal
except ImportError:  # pragma: no cover - Houdini ships PySide6
    from PySide2 import QtWidgets, QtGui, QtCore
    from PySide2.QtCore import Qt, Signal

from synapse.panel.designsystem import tokens as t
from synapse.panel.designsystem import components as c
from synapse.panel.designsystem import fontload, qss

try:
    from synapse.panel.gate_widget import GateWidget
except Exception:  # pragma: no cover
    GateWidget = None
try:
    from synapse.panel.routing_log import get_routing_log
except Exception:  # pragma: no cover
    get_routing_log = None
try:
    from synapse.panel.render_preflight import run_preflight
except Exception:  # pragma: no cover
    run_preflight = None

# quality-flag status → dot color (v9: the muted comp hues — GROW/WARN/ERROR
# stay full-strength for gates/badges; the done-state verdict grammar is quiet)
_FLAG_COLOR = {
    "ok": t.CONIFEROUS, "pass": t.CONIFEROUS,
    "warn": t.HOT_SOFT,
    "fail": t.NO_SOFT, "no": t.NO_SOFT,
}

# RETINA receipt roll-up verdict → badge color, the same QUIET SOFT trio the
# quality-flag dots use (roll-up is fail > inconclusive > pass; §events.roll_up).
_RECEIPT_VERDICT_COLOR = {
    "pass": t.CONIFEROUS, "inconclusive": t.HOT_SOFT, "fail": t.NO_SOFT,
}


def _receipt_dot_color(passed):
    """Tri-state check dot: ``True`` -> CONIFEROUS (pass), ``False`` → NO_SOFT
    (fail), ``None``/anything else → HOT_SOFT (inconclusive). An inconclusive
    check (``pass=None``) MUST NOT render as a pass — the honesty rule."""
    if passed is True:
        return t.CONIFEROUS
    if passed is False:
        return t.NO_SOFT
    return t.HOT_SOFT


def bl007_flag(output_path):
    """BL-007 (silent no-output): a render is only real if a file landed at the
    configured path with size > 0. Pure os check — no hou, so it is testable
    standalone and honest about the husk-no-op-on-Indie failure mode."""
    try:
        if output_path and os.path.isfile(output_path) and os.path.getsize(output_path) > 0:
            return ("ok", "output written")
    except Exception:
        pass
    return ("fail", "EXR not written — BL-007")


def detect_render_flags(render_node="", output_path=""):
    """Best-effort live quality flags for the Review face. Combines the render
    preflight report with the BL-007 output-on-disk check. Returns a list of
    (status, text). Degrades to a single BL-007 row outside Houdini."""
    flags = []
    if run_preflight is not None:
        try:
            report = run_preflight(render_node)
            flags.append(("ok" if report.ready else "fail",
                          "render ready" if report.ready else "render not ready"))
            for chk in report.checks:
                if chk.status in ("fail", "warn"):
                    text = chk.message
                    # surface BL-008 framing on the material-binding check
                    if chk.name == "materials":
                        text += " — BL-008"
                    flags.append((chk.status, text))
        except Exception:
            pass
    flags.append(bl007_flag(output_path))
    return flags


# One plain line per verb: what it does, and where it does nothing yet.
_VERB_TIPS = {
    "⤢ open in render view":
        "Does nothing yet: opening Houdini's Render View from the panel is not built.",
    "▸ detail": "Show or hide where this result came from and the paths it touched.",
    "ACCEPT": "Go back to the conversation. Changes nothing in the scene.",
    "COMMIT TO /STAGE?": "Not available from the panel yet: nothing is written to /stage.",
}


def _verb(text, on_click, tone=None):
    """Type-set action — mono, no pill chrome (matches Direct's act bar). Styled
    by the canonical QPushButton#DsVerb QSS rule; ``tone`` selects the color."""
    btn = QtWidgets.QPushButton(text)
    btn.setToolTip(_VERB_TIPS[text])
    btn.setObjectName("DsVerb")
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setFlat(True)
    if tone:
        btn.setProperty("tone", tone)
    btn.clicked.connect(on_click)
    return btn


class RenderHero(QtWidgets.QWidget):
    """The render, made the hero — the one chromatic event on the surface.

    Shows the actual frame (a QPixmap) when a real on-disk frame is in hand; with
    no frame it paints nothing and the parent hides it in favour of the compact
    render-view locator (the render is Houdini's job)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DsSection")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._pix = None
        self._meta = ""
        self.setMinimumHeight(168)

    def sizeHint(self):
        return QtCore.QSize(340, 191)   # 16:9

    def heightForWidth(self, w):
        return int(w * 9 / 16)

    def set_image(self, path):
        pix = None
        try:
            if path and os.path.isfile(path):
                pix = QtGui.QPixmap(path)
                if pix.isNull():
                    pix = None
        except Exception:
            pix = None
        self._pix = pix
        self.update()
        return pix is not None

    def set_meta(self, text):
        self._meta = text or ""
        self.update()

    def paintEvent(self, _event):
        # Real-frame-only: with no on-disk frame, paint nothing (the parent hides
        # this widget and shows the locator). No decorative placeholder.
        if self._pix is None:
            return
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        r = QtCore.QRectF(self.rect())
        scaled = self._pix.scaled(
            self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
        x = (scaled.width() - self.width()) / 2.0
        y = (scaled.height() - self.height()) / 2.0
        p.drawPixmap(QtCore.QPointF(-x, -y), scaled)
        self._paint_vignette(p, r)
        if self._meta:
            self._paint_meta(p, r)
        p.end()

    def _paint_vignette(self, p, r):
        vig = QtGui.QRadialGradient(r.center(), max(r.width(), r.height()) * 0.62)
        vig.setColorAt(0.55, QtGui.QColor(0, 0, 0, 0))
        vig.setColorAt(1.0, QtGui.QColor(0, 0, 0, 115))
        p.fillRect(r, QtGui.QBrush(vig))

    @staticmethod
    def _meta_font():
        # DES-D06: the `status` role (TYPE_ROLES: mono, SIZE_SMALL, DATA
        # tracking) on the bundled Space Mono, the same call this face's DATA
        # rows use. It was setPixelSize(10) in a generic 'monospace' family:
        # under FONT_FLOOR_PX and off the bundle (offscreen it resolved to Courier).
        return fontload.tracked_font("DATA", t.SIZE_SMALL, mono=True)

    def _paint_meta(self, p, r):
        p.setFont(self._meta_font())
        # inert metadata over the frame — the warm mushroom note, not a cool
        # grey literal, and not the live-text ramp (this is caption, not copy).
        p.setPen(QtGui.QColor(t.MUSHROOM))
        p.drawText(QtCore.QRectF(r.left() + 10, r.bottom() - 20, r.width() - 20, 16),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), self._meta)


class FaceReview(QtWidgets.QWidget):
    """The Review face content surface. The panel switches here on 'done' and
    feeds it via ``show_result`` / the individual setters."""

    accepted = Signal()
    reverted = Signal()
    committed = Signal()
    open_render_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("DsSection")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        col = QtWidgets.QVBoxLayout(self)
        # shell: the face is an edge container like the direct face - the
        # GUTTER inset and SPACE_SM air come from the role (one point of
        # view across faces; RULING-3 mechanism, landing r3 repair).
        self.setProperty("rhythm_role", "shell")


        # — the done sub-state shows the same cook bar, full (comp) —
        self._cookbar = QtWidgets.QProgressBar()
        self._cookbar.setObjectName("DsCookBar")
        self._cookbar.setTextVisible(False)
        self._cookbar.setFixedHeight(3)
        self._cookbar.setRange(0, 1)
        self._cookbar.setValue(1)
        col.addWidget(self._cookbar)

        # — the render, the hero —
        self._hero = RenderHero()
        col.addWidget(self._hero)

        # — taut benefit verdict (comp .verdict: SIZE_HERO/500, ~360px measure) —
        self._verdict = c.label("", role="title")
        self._verdict.setWordWrap(True)
        qss.sweep_a_style(self._verdict, "review_verdict")
        # PNL-L4: 21 was a fifth rung invented at the call site. The verdict
        # IS the display rung, so it names it: t.SIZE_HERO (19).
        self._verdict.setFont(fontload.tracked_font("DISPLAY", t.SIZE_HERO, weight=500))
        self._verdict.setMaximumWidth(360)
        col.addWidget(self._verdict, 0, Qt.AlignmentFlag.AlignLeft)

        # — no-frame locator — when no real frame is on disk, the render stays
        # Houdini's job: show the frame/AOV/path meta + a verb that surfaces the
        # existing render view (display-only, never spawns a pane). Hidden when a
        # real thumbnail is in hand (set_render drives the swap). —
        self._locator = QtWidgets.QWidget()
        self._locator.setObjectName("DsSection")
        self._locator.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        loc = QtWidgets.QHBoxLayout(self._locator)
        self._locator.setProperty("rhythm_role", "stack")

        self._locator_meta = c.label("", role="code")
        self._locator_meta.setWordWrap(True)
        qss.sweep_a_style(self._locator_meta, "review_meta")
        loc.addWidget(self._locator_meta, 1)
        loc.addWidget(_verb("⤢ open in render view",
                            lambda _=False: self.open_render_requested.emit()))
        # The button does nothing yet, so it is not offered.
        loc.itemAt(loc.count() - 1).widget().setVisible(False)
        self._locator.setVisible(False)
        col.addWidget(self._locator)

        # — credit grid (comp): a 64px mono key column · DECISION rows lead ·
        # SIGNED folds in as a grid row (display-only authorship — it NEVER
        # authors USD / customData). Rebuilt from state on every set. —
        self._decisions = []        # [(label, value, note)] — DECISION rows
        self._signed_author = ""    # the SIGNED row's model (display-only)
        self._signed = None         # the live SIGNED value QLabel (rebuilt)
        credit_wrap = QtWidgets.QWidget()
        credit_wrap.setObjectName("DsSection")
        credit_wrap.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        credit_wrap.setMaximumWidth(440)     # reading measure (WIDE DOCKS rule)
        self._credit_grid = QtWidgets.QGridLayout(credit_wrap)
        credit_wrap.setProperty("rhythm_role", "stack")
        self._credit_grid.setColumnMinimumWidth(0, 64)
        self._credit_grid.setColumnStretch(1, 1)


        col.addWidget(credit_wrap, 0, Qt.AlignmentFlag.AlignLeft)
        self._rebuild_credit()

        # — quality flags / status dots (preflight + BL-007 / BL-008) —
        self._flags_box = QtWidgets.QVBoxLayout()
        self._flags_box.setSpacing(1)  # rhythm-exempt: nested flags layout has no widget owner; wrapping changes the hierarchy
        col.addLayout(self._flags_box)

        # — RETINA render receipt (T0 file-truth): the real perception verdict,
        # fed by set_receipt from the worker's off-thread compute. Hidden at rest
        # (zero height until a render lands — protects the 400px docking floor);
        # never shows a faked pass. —
        self._receipt_wrap = QtWidgets.QWidget()
        self._receipt_wrap.setObjectName("DsSection")
        self._receipt_wrap.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._receipt_wrap.setMaximumWidth(440)   # reading measure (WIDE DOCKS rule)
        self._receipt_box = QtWidgets.QVBoxLayout(self._receipt_wrap)
        self._receipt_wrap.setProperty("rhythm_role", "stack")

        self._receipt_wrap.setVisible(False)
        col.addWidget(self._receipt_wrap, 0, Qt.AlignmentFlag.AlignLeft)

        # — expandable detail: VIA provenance + touched paths, collapsed by
        # default (simplified synthesis keeps the headline taut) —
        self._detail_btn = _verb("▸ detail", lambda _=False: self._toggle_detail())
        col.addWidget(self._detail_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self._detail = QtWidgets.QWidget()
        self._detail.setObjectName("DsSection")
        self._detail.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        dcol = QtWidgets.QVBoxLayout(self._detail)
        self._detail.setProperty("rhythm_role", "stack")

        self._via_box = QtWidgets.QVBoxLayout()
        self._via_box.setSpacing(1)  # rhythm-exempt: nested provenance layout has no widget owner; wrapping changes the hierarchy
        dcol.addLayout(self._via_box)
        self._paths = c.label("", role="code")
        self._paths.setWordWrap(True)
        qss.sweep_a_style(self._paths, "review_meta")
        dcol.addWidget(self._paths)
        self._detail.setVisible(False)
        self._detail_expanded = False
        col.addWidget(self._detail)

        # — consent gate (graduated GATE_LEVELS, embedded here) —
        if GateWidget is not None:
            self.gate = GateWidget(parent=self)
            col.addWidget(self.gate)
        else:
            self.gate = None

        # — the close: accept / manual history note / commit (comp .acts: HAIR top rule,
        # 440px measure, LABEL_SM mono verbs; Commit reads as a question) —
        col.addSpacing(t.SPACE_LG)
        acts_wrap = QtWidgets.QWidget()
        acts_wrap.setObjectName("DsActs")
        acts_wrap.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        acts_wrap.setMaximumWidth(440)       # reading measure (WIDE DOCKS rule)
        acts = QtWidgets.QHBoxLayout(acts_wrap)
        acts_wrap.setProperty("rhythm_role", "group")  # QSS padding can't move children

        _acts_font = fontload.tracked_font("LABEL_SM", t.SIZE_SMALL, mono=True)  # PNL-L4
        from synapse.panel.turn_revert import history_note
        accept = _verb("ACCEPT", lambda _=False: self.accepted.emit(), tone="ok")
        accept.setFont(_acts_font)
        acts.addWidget(accept)
        acts.addWidget(history_note())
        acts.addStretch(1)
        commit = _verb("COMMIT TO /STAGE?", lambda _=False: self.committed.emit(),
                       tone="hot")
        commit.setFont(_acts_font)
        acts.addWidget(commit)
        col.addWidget(acts_wrap, 0, Qt.AlignmentFlag.AlignLeft)
        col.addStretch(1)

        self._verdict.setText("Standing by for the next result.")
        # rest state has no real frame → hide the hero, show the compact locator
        self._hero.setVisible(False)
        self._locator.setVisible(True)

    # -- setters ---------------------------------------------------------
    def set_render(self, path=None, meta=None):
        has_frame = self._hero.set_image(path)
        if meta is not None:
            self._hero.set_meta(meta)
            self._locator_meta.setText(meta)
        # real frame → thumbnail visible, locator hidden; no frame → hero hidden,
        # the locator surfaces the render-view verb + meta (no 168px of décor).
        self._hero.setVisible(has_frame)
        self._locator.setVisible(not has_frame)

    def set_verdict(self, text):
        self._verdict.setText(text or "")

    def set_signed(self, author):
        """The SIGNED authorship credit — DISPLAY ONLY, a credit-grid row (v9).
        Reports who produced the result (the panel's model). It NEVER authors
        USD / customData. Same signature as the retired standalone label."""
        self._signed_author = author or ""
        self._rebuild_credit()

    def _credit_key(self, label):
        """Col-0 key: SIZE_SMALL mono LABEL_SM, tertiary, pre-uppercased."""
        key = QtWidgets.QLabel(str(label).upper())
        key.setFont(fontload.tracked_font("LABEL_SM", t.SIZE_SMALL, mono=True))  # PNL-L4
        qss.sweep_a_style(key, "review_key")
        key.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        return key

    def _credit_value(self, value, note):
        """Col-1 value line: SIGNAL value + ' — ' TEXT_SECONDARY note."""
        row = QtWidgets.QLabel()
        row.setTextFormat(Qt.TextFormat.RichText)
        row.setWordWrap(True)
        row.setFont(fontload.tracked_font("DATA", t.SIZE_SMALL, mono=True))  # PNL-L4
        row.setText(
            '<span style="color:%s;">%s</span>'
            '<span style="color:%s;">%s</span>' % (
                t.SIGNAL, value,
                t.TEXT_SECONDARY, (" — " + note) if note else "",
            )
        )
        return row

    def _rebuild_credit(self):
        """Rebuild the credit grid from state: DECISION rows lead, SIGNED
        closes. ``self._signed`` stays the live SIGNED value label so the
        display-only pin (tests) keeps a stable handle."""
        self._clear(self._credit_grid)
        r = 0
        for label, value, note in self._decisions:
            self._credit_grid.addWidget(self._credit_key(label), r, 0)
            self._credit_grid.addWidget(self._credit_value(value, note), r, 1)
            r += 1
        self._signed_key = self._credit_key("SIGNED")
        self._signed = self._credit_value(self._signed_author, "")
        show = bool(self._signed_author)
        self._signed_key.setVisible(show)
        self._signed.setVisible(show)
        self._credit_grid.addWidget(self._signed_key, r, 0)
        self._credit_grid.addWidget(self._signed, r, 1)

    def set_credit(self, items):
        """items: list of (label, value, note). DECISION leads the credit grid;
        VIA / ROUTED / other provenance fold into the expandable detail
        (the simplified synthesis keeps the headline taut)."""
        self._decisions = [(label, value, note) for label, value, note in items or []
                           if str(label).upper() == "DECISION"]
        self._clear(self._via_box)
        for label, value, note in items or []:
            if str(label).upper() != "DECISION":
                self._via_box.addWidget(self._legacy_credit_row(label, value, note))
        self._rebuild_credit()

    def _legacy_credit_row(self, label, value, note):
        """The folded-detail provenance row (VIA / ROUTED) — unchanged form."""
        row = QtWidgets.QLabel()
        row.setTextFormat(Qt.TextFormat.RichText)
        row.setWordWrap(True)
        row.setText(
            '<span style="color:%s; font-family:%s; letter-spacing:1px;">%s </span>'
            '<span style="color:%s;">%s</span>'
            '<span style="color:%s;">%s</span>' % (
                t.TEXT_TERTIARY, t.FONT_MONO, label,
                t.SIGNAL, value,
                t.TEXT_SECONDARY, ("  — " + note) if note else "",
            )
        )
        return row

    def _toggle_detail(self):
        self._detail_expanded = not self._detail_expanded
        self._detail.setVisible(self._detail_expanded)
        self._detail_btn.setText("▾ detail" if self._detail_expanded else "▸ detail")

    def set_flags(self, flags):
        """flags: list of (status, text). status in ok/pass/warn/fail/no.
        v9: muted dot hues (CONIFEROUS/NO_SOFT/HOT_SOFT) + SIZE_SMALL mono secondary text."""
        self._clear(self._flags_box)
        for status, text in flags or []:
            color = _FLAG_COLOR.get(status, t.TEXT_SECONDARY)
            row = QtWidgets.QLabel()
            row.setTextFormat(Qt.TextFormat.RichText)
            row.setWordWrap(True)
            row.setFont(fontload.tracked_font("DATA", t.SIZE_SMALL, mono=True))
            row.setText(
                '<span style="color:%s;">&#9679;</span> '
                '<span style="color:%s;">%s</span>' % (color, t.TEXT_SECONDARY, text)
            )
            self._flags_box.addWidget(row)

    def set_receipt(self, event):
        """The RETINA T0 (file-truth) render receipt.

        ``event`` is a perception-event envelope (``retina.events`` shape) or
        ``None``. ``None`` → an honest, QUIET 'no receipt' row (SLATE, never
        green): perception was not wired for this render. An envelope → a claim
        line + a rolled-up verdict badge + one tri-state dot-row per check. The
        badge uses ``event["verdict"]`` (fail > inconclusive > pass); an
        inconclusive check (``pass=None``) never renders as a pass.
        """
        self._clear(self._receipt_box)
        if not event or not isinstance(event, dict):
            self._receipt_box.addWidget(self._receipt_row(
                t.SLATE, "no receipt yet — perception not wired for this render"))
            self._receipt_wrap.setVisible(True)
            return
        verdict = str(event.get("verdict", "inconclusive"))
        claim = str(event.get("claim", "render:file_truth"))
        self._receipt_box.addWidget(self._receipt_header(claim, verdict))
        for chk in event.get("checks", []) or []:
            name = str(chk.get("name", "?")) if isinstance(chk, dict) else str(chk)
            passed = chk.get("pass") if isinstance(chk, dict) else None
            self._receipt_box.addWidget(
                self._receipt_row(_receipt_dot_color(passed), name))
        self._receipt_wrap.setVisible(True)

    def _receipt_header(self, claim, verdict):
        """Receipt header: a RECEIPT key + the claim + a rolled-up verdict badge
        (dot + verdict word, colored by the SOFT trio). LABEL_SM mono, quiet."""
        color = _RECEIPT_VERDICT_COLOR.get(verdict, t.HOT_SOFT)
        row = QtWidgets.QLabel()
        row.setTextFormat(Qt.TextFormat.RichText)
        row.setWordWrap(True)
        row.setFont(fontload.tracked_font("LABEL_SM", t.SIZE_SMALL, mono=True))
        row.setText(
            '<span style="color:%s; letter-spacing:1px;">RECEIPT </span>'
            '<span style="color:%s;">%s</span>  '
            '<span style="color:%s;">&#9679; %s</span>' % (
                t.TEXT_TERTIARY, t.TEXT_SECONDARY, claim,
                color, verdict.upper())
        )
        return row

    def _receipt_row(self, color, text):
        """One receipt dot-row — the same RichText dot idiom as the quality
        flags (SIZE_SMALL mono, TEXT_SECONDARY body)."""
        row = QtWidgets.QLabel()
        row.setTextFormat(Qt.TextFormat.RichText)
        row.setWordWrap(True)
        row.setFont(fontload.tracked_font("DATA", t.SIZE_SMALL, mono=True))
        row.setText(
            '<span style="color:%s;">&#9679;</span> '
            '<span style="color:%s;">%s</span>' % (color, t.TEXT_SECONDARY, text)
        )
        return row

    def set_paths(self, paths):
        if paths:
            self._paths.setText("\n".join("~ %s" % p for p in paths))
            self._paths.setVisible(True)
        else:
            self._paths.setVisible(False)

    def show_result(self, verdict=None, credit=None, flags=None, paths=None,
                    render=None, meta=None, signed=None):
        """Populate the whole surface for a landed result (one call)."""
        if render is not None or meta is not None:
            self.set_render(render, meta)
        if verdict is not None:
            self.set_verdict(verdict)
        if signed is not None:
            self.set_signed(signed)
        if credit is not None:
            self.set_credit(credit)
        if flags is not None:
            self.set_flags(flags)
        if paths is not None:
            self.set_paths(paths)

    def refresh_provenance(self):
        """Best-effort credit row from the MOE routing_log (named authorship)."""
        if get_routing_log is None:
            return
        try:
            decisions = get_routing_log().to_dict().get("decisions", [])
        except Exception:
            return
        if not decisions:
            return
        last = decisions[-1]
        pair = last.get("primary", "?")
        adv = last.get("advisory", "none")
        if adv and adv != "none":
            pair += " + " + adv
        self.set_credit([("ROUTED", pair, last.get("method", ""))])

    # -- helpers ---------------------------------------------------------
    def _clear(self, box):
        while box.count():
            item = box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
