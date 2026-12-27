"""Chat display widget for rendering message history.

A read-only QTextBrowser subclass that renders user and SYNAPSE messages
with styled HTML, clickable node paths, code block formatting, message
grouping with timestamps, and animated typing indicator.
"""

import logging
import time

try:
    from PySide6 import QtWidgets, QtCore, QtGui
    from PySide6.QtCore import Signal, Slot, QUrl, QTimer
except ImportError:
    from PySide2 import QtWidgets, QtCore, QtGui
    from PySide2.QtCore import Signal, Slot, QUrl, QTimer

from synapse.panel.message_formatter import (
    format_user_message,
    format_synapse_message,
    format_system_message,
    format_timestamp_divider,
    format_typing_indicator,
    COPY_SCHEME,
    KEEP_SCHEME,
    decode_copy_href,
    format_save_link,
    drop_dead_links,
)
# W2-S2 (F4): the off-main formatting pipeline. Qt-free / hou-free by construction,
# so importing it never pulls Qt and the ordering/off-main proof is unit-testable
# headless (see async_format.py's module docstring).
from synapse.panel.async_format import OrderedAsyncFormatter, FormatJob
# FRZ attribution: times the formatter + insertHtml re-layout that this widget does
# on Houdini's main thread. Measurement only; degrades to a no-op context manager.
try:
    from synapse.panel.result_telemetry import timed_phase as _timed_phase
except Exception:  # pragma: no cover
    from contextlib import nullcontext as _nullctx

    def _timed_phase(*_a, **_k):
        return _nullctx()
from synapse.panel.designsystem import tokens as t
from synapse.panel.designsystem import rhythm, fontload, components
from synapse.panel.activity import elapsed
from synapse.panel.dnd import leads_to_a_node
from synapse.panel.welcome_motion import WelcomeMotion

# W5-PANEL item 5: the absolute-leading enum, resolved once across PySide6/2.
# LineDistanceHeight ADDS a fixed distance to each line (Qt: effective height =
# natural + value) — the one line-spacing mechanism the QTextDocument HTML subset
# honours. CSS line-height and ProportionalHeight were both measured inert here
# (message_formatter.py:43); this is the untried, working lever.
# Resolve the enum robustly across bindings. On this PySide6 (verified Houdini
# 22.0.400) the nested `LineHeightType` name is shadowed by a Qt Property, so
# `QTextBlockFormat.LineHeightType.LineDistanceHeight` raises AttributeError and
# the FLATTENED member is the live path here; PySide2 also exposes the flattened
# member. Both resolve to the same value (4).
try:
    _LINE_DISTANCE_HEIGHT = QtGui.QTextBlockFormat.LineHeightType.LineDistanceHeight
except AttributeError:
    _LINE_DISTANCE_HEIGHT = QtGui.QTextBlockFormat.LineDistanceHeight
# setLineHeight(height: float, heightType: int) wants a PLAIN int for the type —
# the enum object does NOT coerce and raises TypeError, which _apply_leading's
# try/except would silently swallow (the leading would then never render — the
# exact silent no-op the Qt tests exist to catch). So pass the int explicitly:
# .value on the enum, else int() for a binding that already flattened it.
try:
    _LINE_DISTANCE_HEIGHT_INT = int(_LINE_DISTANCE_HEIGHT.value)
except AttributeError:
    _LINE_DISTANCE_HEIGHT_INT = int(_LINE_DISTANCE_HEIGHT)

# Grouping window: messages from the same sender within this many seconds
# are grouped together (no repeated label, tight margin).
_GROUP_WINDOW_S = 60

# Chat-local layout (was tokens.CHAT_BUBBLE_MARGIN_Y; inlined so chat_display
# sources nothing from the ~/.synapse/design bridge — see designsystem.tokens).
_BUBBLE_MARGIN_Y = t.SPACE_XS // 2  # grouped messages share a turn

_log = logging.getLogger(__name__)

# How long a code block's Copy control reads "Copied" after a click: long
# enough to read at a glance, short enough that the next look finds "Copy".
_COPIED_HOLD_MS = 1500


def _format_time(epoch):
    """Format an epoch timestamp as a short time string."""
    lt = time.localtime(epoch)
    hour = lt.tm_hour % 12 or 12
    ampm = "AM" if lt.tm_hour < 12 else "PM"
    return "{h}:{m:02d} {ap}".format(h=hour, m=lt.tm_min, ap=ampm)


class ChatDisplay(QtWidgets.QTextBrowser):
    """Read-only rich text display for chat messages.

    Features:
    - User messages identified by a sea-green rule
    - SYNAPSE messages in an open reading column with a coral identity mark
    - Code blocks with monospace font and dark background
    - Node paths as clickable links
    - Message grouping with timestamp dividers
    - Animated typing indicator (cycling dots)
    - Font scaling support
    """

    node_clicked = Signal(str)
    keep_clicked = Signal(str)

    # W2-S2 (F4): emitted from the off-main formatter's WORKER thread when a job
    # finishes rendering. Connected with a QueuedConnection so the drain (insertHtml)
    # runs on the Qt main thread -- Qt objects are only ever touched there.
    _fmt_ready = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._typing_indicator_active = False
        self._font_scale = t.FONT_SCALE_DEFAULT

        # Grouping state
        self._last_sender = None    # "user" / "synapse" / "system"
        self._last_message_time = 0  # epoch seconds

        # Typing animation
        self._typing_timer = QTimer(self)
        self._typing_timer.setInterval(500)
        self._typing_timer.timeout.connect(self._cycle_typing_dots)
        self._typing_phase = 0

        # The waiting line: one timer, once a second, only while a wait is on.
        self._waiting_timer = QTimer(self)
        self._waiting_timer.setInterval(1000)
        self._waiting_timer.timeout.connect(self._draw_waiting)
        self._waiting_anchor = None         # where the line starts, while it is drawn

        self.setReadOnly(True)
        self.setAcceptRichText(True)
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)  # transcript must never navigate to a link
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setObjectName("DsChatTranscript")
        self.setProperty("rhythm_role", "group")
        # Qt's QTextDocument ships a 4px margin nobody in this design system
        # authored, on all four sides. Setting it to 0 returns 8px of vertical
        # space (4 top + 4 bottom) to the surface the panel exists to show, and
        # takes the left content edge off an anonymous constant and onto the
        # design system's own GUTTER. Nothing else moves: the margin lives
        # inside the document, not the widget, so no layout, gutter or rhythm
        # role is touched.
        #
        # VERIFIED HERE: Qt's default is 4 and tokens.GUTTER is 30. NOT verified
        # here: READABILITY.md 2026-09-15 reports the resulting edge as 50 -> 46
        # via a 16px speaker indent, and no such indent could be found in
        # message_formatter.py when this landed. The vertical 8px does not
        # depend on that figure; the exact horizontal edge does. Cite the 46
        # only after an offscreen re-measure confirms it.
        self.document().setDocumentMargin(0)
        self.document().setIndentWidth(t.SPACE_MD)   # lists hang near the text column
        self._document_density = None
        self._set_document_font(self._font_scale)
        self._empty_state = components.ConversationInvitation(
            self.viewport(), scale=self._font_scale)
        self._invitation_enabled = False
        self._invitation_had_content = False
        self._invitation_motion = WelcomeMotion(self._empty_state, self)
        self._empty_state.hide()
        self.document().contentsChanged.connect(self._sync_empty_state)

        # Connect anchor clicks
        self.anchorClicked.connect(self._on_anchor_clicked)
        self.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextBrowserInteraction | QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )

        # W2-S2 (F4): off-main formatting pipeline. format_synapse_message (pure, zero
        # Qt / zero hou) runs on a worker thread; only insertHtml stays on this Qt
        # thread. Ordering across a burst of results is guaranteed by the pipeline's
        # single-consumer FIFO. OFF BY DEFAULT so append_synapse_message keeps its
        # historical synchronous contract (the panel's result path flips this on — a
        # one-line opt-in that lives in synapse_panel.py; see the W2-S2 receipt). The
        # worker thread is daemon and started lazily: a ChatDisplay that never runs the
        # off-main path spawns no thread.
        self._async_format_enabled = False
        self._fmt = OrderedAsyncFormatter(on_ready=self._on_fmt_ready)
        self._fmt_ready.connect(
            self._drain_fmt, QtCore.Qt.ConnectionType.QueuedConnection
        )

    # -- Font scaling --------------------------------------------------------

    @property
    def font_scale(self):
        return self._font_scale

    @font_scale.setter
    def font_scale(self, value):
        self._font_scale = value
        self._set_document_font(value)

    def _set_document_font(self, scale):
        """Scale the document independently of the root chrome stylesheet."""
        font = QtGui.QFont(self.font())
        fontload.apply_family(font)
        font.setPixelSize(max(t.FONT_FLOOR_PX, t.scaled(t.SIZE_BODY, scale)))
        self.document().setDefaultFont(font)
        self.setCurrentFont(font)
        self._register_identity_ring(scale)
        self._fit_measure()          # the measure is in characters, so it follows the size
        invitation = getattr(self, "_empty_state", None)
        if invitation is not None:
            invitation.set_scale(scale)
            self._sync_empty_state()

    def _register_identity_ring(self, scale):
        """Draw the mark on the UI thread, without depending on a font glyph."""
        diameter = max(6, round(8 * scale))
        image = QtGui.QImage(diameter * 2, diameter * 2,
                             QtGui.QImage.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(2.0)
        image.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(image)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        stroke = diameter / 4.0
        painter.setPen(QtGui.QPen(QtGui.QColor(t.CHAT_ASSISTANT), stroke))
        painter.setBrush(QtCore.Qt.NoBrush)
        painter.drawEllipse(QtCore.QRectF(stroke / 2, stroke / 2,
                                          diameter - stroke, diameter - stroke))
        painter.end()
        self._identity_ring_image = image
        self.document().addResource(QtGui.QTextDocument.ImageResource,
                                    QUrl("synapse:assistant-ring"), image)

    def loadResource(self, resource_type, name):
        # QTextDocument.clear() also drops its resource cache. Keep the local
        # identity available on the second conversation without any file/URL IO.
        if name.toString() == "synapse:assistant-ring":
            return self._identity_ring_image
        return super().loadResource(resource_type, name)

    def show_invitation(self):
        """Enable the empty-state surface without inserting a fake chat turn."""
        self._invitation_enabled = True
        self._sync_empty_state()

    def welcome_shown(self):
        """Whether the welcome is on, so that somebody could use what it offers."""
        return self._invitation_enabled and self._empty_state.isVisible()

    def dismiss_invitation(self):
        """Roll the welcome away once; typing/controls may call this repeatedly."""
        self._invitation_motion.dismiss()

    def _sync_empty_state(self):
        invitation = getattr(self, "_empty_state", None)
        if invitation is None:
            return
        if not self.document().isEmpty():
            self._invitation_had_content = True
            self._invitation_motion.cancel()
            return
        if self._invitation_had_content:
            self._invitation_had_content = False
            self._invitation_motion.reset()
        if self._invitation_enabled:
            rect = invitation.fit_content(self.viewport().width(), self.viewport().height())
            self._invitation_motion.show_at(
                rect, t.scaled(t.SPACE_LG, self._font_scale), ready=self.isVisible())

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_empty_state()

    def hideEvent(self, event):
        self._invitation_motion.suspend(hold=True)
        super().hideEvent(event)

    def closeEvent(self, event):
        self._invitation_motion.suspend()
        super().closeEvent(event)

    def mousePressEvent(self, event):
        self.dismiss_invitation()
        super().mousePressEvent(event)

    def _rhythm_density(self):
        parent = self
        while parent is not None:
            density = parent.property("density")
            if density in t.DENSITY_GAP_SCALE:
                return density
            parent = parent.parentWidget()
        return "standard"

    def _apply_turn_rhythm(self, start_pos=None, grouped=False, speaker=None):
        density = self._rhythm_density()
        doc = self.document()
        block = doc.begin() if start_pos is None else doc.findBlock(start_pos)
        first = start_pos is not None
        while block.isValid():
            cursor = QtGui.QTextCursor(block)
            bf = block.blockFormat()
            if first and block.text():
                bf.setProperty(QtGui.QTextFormat.UserProperty, "row" if grouped else "group")
                # Metadata comes from the caller, never from body text that
                # happens to start with YOU or SYNAPSE.
                bf.setProperty(QtGui.QTextFormat.UserProperty + 1,
                               speaker if not grouped else None)
                first = False
            role = bf.property(QtGui.QTextFormat.UserProperty)
            if role in ("group", "row"):
                # PNL-L5 (R3-E): the transcript reads its OWN rhythm names.
                # "group"/"row" are shared with six other surfaces (cards,
                # parameter rows, the rail); a transcript tune must not move
                # them. Same pixels as before - turn = 24, turn_same = 8.
                bf.setTopMargin(t.gap(
                    rhythm.ROLE_GAPS["turn_same"] if role == "row"
                    else rhythm.ROLE_GAPS["turn"], density))
                cursor.setBlockFormat(bf)
            # The formatter already produces speaker labels. Only their block
            # receives label typography; off-main rendering stays Qt-free.
            # J3 (RULING_JOE_FIVE): typography ONLY. This pass used to merge a
            # TEXT_SECONDARY foreground over the whole block, flattening the
            # formatter's coloured dot + name to one grey ("grey for both").
            # The formatter is the one colour owner (message_formatter._SPEAKER:
            # YOU = SIGNAL, SYNAPSE = CONIFEROUS, timestamp TEXT_TERTIARY) and
            # its HTML colours survive insertHtml into each fragment's
            # charFormat, so there is nothing for this pass to paint.
            if bf.property(QtGui.QTextFormat.UserProperty + 1) in ("SYNAPSE", "YOU"):
                # PNL-L5 (R3-D) gave the speaker label sans 500 on LABEL_SM
                # tracking. It asked MONO for weight 500 -- Space Mono ships
                # Regular and Bold only, so Qt had to synthesise or ignore the
                # Medium and the row never drew the weight it declared. The
                # bundled sans has a real 500. Tracking lives here, in the ONE
                # tracked font, so the formatter's inline tracking could go.
                #
                # READABILITY FIX (Joe, 2026-09-21). Two things were wrong.
                #
                # 1. SCOPE. select(BlockUnderCursor) selected the WHOLE BLOCK
                #    and merged this font across it. The speaker label, the
                #    timestamp and the MESSAGE BODY share one block, so every
                #    word of every message rendered ALL CAPS at weight 500.
                #    Measured on the shipped v5.79.0: six of six fragments came
                #    back AllUppercase. The format now reaches the label
                #    fragment only, which is all it was ever for.
                # 2. CASE. Joe: "use sentence-case". The caps came from R3-B's
                #    "quiet = caps + tracking", written for tiny chips; applied
                #    to a transcript it is the opposite of readable, and this
                #    is the ruling that settles the question L4 escalated. The
                #    label keeps its tracking and its 500 -- it is a label --
                #    and loses the uppercase.
                font = fontload.tracked_font("LABEL_SM", t.SIZE_SMALL,
                                             scale=self._font_scale, mono=False,
                                             weight=t.WEIGHT_MEDIUM)
                fmt = QtGui.QTextCharFormat()
                fmt.setFont(font)
                self._format_speaker_label_only(block, fmt)
            block = block.next()
        self._document_density = density

    def _format_speaker_label_only(self, block, fmt):
        """Apply *fmt* to the speaker-label run of *block*, never to the body.

        The label, the timestamp and the message body live in ONE block, so a
        BlockUnderCursor selection reaches all three. The label is the leading
        run: the formatter emits the coloured dot and the speaker word first.
        We walk fragments from the start and stop at the first one that is not
        part of that run, so a body that happens to begin with the speaker's
        name cannot pull the label format over itself either.
        """
        doc = self.document()
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            it += 1
            if not frag.isValid():
                continue
            if frag.charFormat().isImageFormat():
                continue
            text = frag.text().strip()
            if not text:
                continue
            # the label run is the dot and the speaker word, nothing after it
            bare = text.lstrip("●•○ ").strip()
            if bare.upper() not in ("SYNAPSE", "YOU"):
                return
            c = QtGui.QTextCursor(doc)
            c.setPosition(frag.position())
            c.setPosition(frag.position() + frag.length(),
                          QtGui.QTextCursor.MoveMode.KeepAnchor)
            c.mergeCharFormat(fmt)
            return

    def event(self, event):
        result = super().event(event)
        # Only a density change revisits history; ordinary inserts stay local.
        if event.type() == QtCore.QEvent.StyleChange and hasattr(self, "_document_density"):
            if self._document_density != self._rhythm_density():
                self._apply_turn_rhythm()
        return result

    def _plan_frames(self, frame=None):
        """Yield the padded, single-cell ordered-list frames we author.

        Other rich-text tables and code stay under Qt's normal rendering.
        Looking only at direct list blocks avoids mistaking the outer turn
        table for its nested response plan.
        """
        frame = frame or self.document().rootFrame()
        for child in frame.childFrames():
            if (isinstance(child, QtGui.QTextTable) and child.rows() == 1
                    and child.columns() == 1
                    and child.format().background().color() == QtGui.QColor(t.RAISED)):
                blocks = []
                it = child.begin()
                while not it.atEnd():
                    block = it.currentBlock()
                    if block.isValid() and block.textList() is not None:
                        if block.textList().format().style() == QtGui.QTextListFormat.ListDecimal:
                            blocks.append(block)
                    it += 1
                if blocks:
                    yield child, blocks
            yield from self._plan_frames(child)

    def paintEvent(self, event):
        super().paintEvent(event)
        # Qt paints the actual list, links and selection. Only empty corners
        # and the space between rows are decorated here, so text remains live.
        painter = QtGui.QPainter(self.viewport())
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        painter.setClipRect(event.rect())
        offset = QtCore.QPointF(-self.horizontalScrollBar().value(),
                               -self.verticalScrollBar().value())
        layout = self.document().documentLayout()
        for frame, blocks in self._plan_frames():
            padding = frame.format().cellPadding()
            # For an imported HTML table Qt reports the first cell's padded
            # origin while the size includes its padding (verified Qt 6.8).
            rect = layout.frameBoundingRect(frame).translated(
                offset - QtCore.QPointF(padding, padding))
            rect.setHeight(rect.height() - frame.format().topMargin()
                           - frame.format().bottomMargin())
            if not rect.intersects(QtCore.QRectF(event.rect())):
                continue
            radius = min(20 * self._font_scale, rect.width() / 2, rect.height() / 2)
            small = min(6 * self._font_scale, radius)
            x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
            rounded = QtGui.QPainterPath()
            rounded.moveTo(x + radius, y)
            rounded.lineTo(x + w - radius, y)
            rounded.quadTo(x + w, y, x + w, y + radius)
            rounded.lineTo(x + w, y + h - radius)
            rounded.quadTo(x + w, y + h, x + w - radius, y + h)
            rounded.lineTo(x + small, y + h)
            rounded.quadTo(x, y + h, x, y + h - small)
            rounded.lineTo(x, y + radius)
            rounded.quadTo(x, y, x + radius, y)
            square = QtGui.QPainterPath()
            square.addRect(rect)
            painter.fillPath(square.subtracted(rounded), QtGui.QColor(t.PANEL))
            painter.setPen(QtGui.QPen(QtGui.QColor(t.BORDER), 1))
            for previous, current in zip(blocks, blocks[1:]):
                a = layout.blockBoundingRect(previous).translated(offset)
                b = layout.blockBoundingRect(current).translated(offset)
                split_y = round((a.bottom() + b.top()) / 2) + 0.5
                painter.drawLine(QtCore.QPointF(rect.left() + padding, split_y),
                                 QtCore.QPointF(rect.right() - padding, split_y))
        painter.end()

    # -- Grouping helpers ----------------------------------------------------

    def _should_group(self, sender):
        """Check if the new message should be grouped with the previous one."""
        now = time.time()
        if (
            sender == self._last_sender
            and (now - self._last_message_time) < _GROUP_WINDOW_S
        ):
            return True
        return False

    def _maybe_insert_timestamp_divider(self, sender):
        """Insert a timestamp divider if switching sender groups."""
        now = time.time()
        if self._last_sender is not None and self._last_sender != sender:
            ts_text = _format_time(now)
            cursor = self.textCursor()
            cursor.movePosition(QtGui.QTextCursor.End)
            cursor.insertHtml(
                format_timestamp_divider(ts_text, self._font_scale)
            )
            cursor.insertBlock()
            self.setTextCursor(cursor)

    def _update_sender(self, sender):
        """Record the current sender and timestamp."""
        self._last_sender = sender
        self._last_message_time = time.time()

    def show_reply(self):
        """Scroll to the start of the newest reply, or to the end when all of it fits."""
        at, bar = getattr(self, "_reply_at", None), self.verticalScrollBar()
        if at is None or at.isNull():
            bar.setValue(bar.maximum())
            return
        top = self.document().documentLayout().blockBoundingRect(at.block()).top()
        bar.setValue(min(bar.maximum(), round(top) - t.SPACE_SM))

    def show_last(self, begins):
        """Scroll to the last line that begins so, or to the first of several in a row."""
        block, found = self.document().lastBlock(), None
        while block.isValid() and (found is None or not block.text().strip()
                                   or block.text().lstrip().startswith(begins)):
            if block.text().lstrip().startswith(begins):
                found = block
            block = block.previous()
        if found is not None:
            top = self.document().documentLayout().blockBoundingRect(found).top()
            self.verticalScrollBar().setValue(round(top) - t.SPACE_LG)

    # -- Anchor clicks -------------------------------------------------------

    def _on_anchor_clicked(self, url):
        """Handle clicks on anchors in the chat display."""
        url_str = url.toString() if hasattr(url, "toString") else str(url)
        if url_str.startswith("node:"):
            node_path = url_str[5:]
            self.node_clicked.emit(node_path)
        elif url_str.startswith(KEEP_SCHEME):
            line = decode_copy_href(COPY_SCHEME + url_str[len(KEEP_SCHEME):])
            if line:
                self.keep_clicked.emit(line)
        elif url_str.startswith(COPY_SCHEME):
            self._copy_code(url_str)
        else:
            target = QtCore.QUrl(url_str)
            if target.isValid() and target.scheme() in ("http", "https") and target.host() and not target.userInfo():
                from synapse.model_access import local_only_refusal
                refusal = local_only_refusal(target.host())
                if refusal:
                    self.append_system_message(refusal)
                    return
                QtGui.QDesktopServices.openUrl(target)

    def _copy_code(self, href):
        """A code block's Copy control: its own code onto the clipboard, as
        plain text, exactly as written. Never navigates. A payload that does
        not decode is ignored (debug log only) -- the clipboard is untouched."""
        code = decode_copy_href(href)
        if code is None:
            _log.debug("ignored a malformed copy payload (%d chars)", len(href))
            return
        QtWidgets.QApplication.clipboard().setText(code)
        # Quiet acknowledgement, in place: the control itself reads "Copied"
        # for a moment, the way Claude Desktop's does. No toast exists in this
        # panel to borrow, and a tooltip would vanish the moment the pointer
        # moves.
        self._swap_copy_label(href, "Copy", "Copied")
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(
            lambda: (self._swap_copy_label(href, "Copied", "Copy"), timer.deleteLater()))
        timer.start(_COPIED_HOLD_MS)

    def _swap_copy_label(self, href, old, new):
        """Rewrite the text of the Copy anchor(s) carrying *href*, nothing else.

        Fragment-scoped on purpose: a block-wide selection here would merge
        into the whole message (the v5.79.0 all-caps class). The fragment's
        own char format goes back on, so the anchor and its colour survive.
        Identical code in two blocks shares one href, and both read "Copied"
        -- they copied the same text."""
        doc = self.document()
        hits = []
        block = doc.begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if (frag.isValid() and frag.text() == old
                        and frag.charFormat().anchorHref() == href):
                    hits.append((frag.position(), frag.length(), frag.charFormat()))
                it += 1
            block = block.next()
        for pos, length, fmt in reversed(hits):
            cursor = QtGui.QTextCursor(doc)
            cursor.setPosition(pos)
            cursor.setPosition(pos + length, QtGui.QTextCursor.KeepAnchor)
            cursor.insertText(new, fmt)

    def _scroll_to_bottom(self):
        """Scroll the display to the bottom after appending content."""
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    # Reading measure, in CHARACTERS rather than pixels.
    #
    # The v9 rule capped the document at a fixed 492px (a ~440px measure plus
    # 26px padding either side). The principle is right - a line of prose gets
    # harder to track past roughly 90 characters, so a wide dock should not
    # stretch text to its full width. The expression was wrong in two ways:
    #
    #   * pixels do not scale with the Aa control, so raising the font size
    #     shrank the measure in characters - exactly backwards
    #   * 440px is ~55 characters at the default size, the LOW end of the
    #     comfortable band, and in an 1830px pane it left 73% of the width
    #     empty and read as a bug rather than a decision
    #
    # Measured from the live font, clamped, so it holds at every Aa step.
    # PNL-L5 (R3-D): 66, the middle of the 45-75 band typography has measured
    # for prose, not 90 — 90 was the band's upper EDGE and it read as a wall in
    # a wide dock. The clamp either side is unchanged. Verified by rendering,
    # not by this arithmetic: panel/scripts/probe_measure.py lays out a real
    # paragraph at 340 and 1100 px, at Aa 1.0 and 1.6, and fails outside 45-75.
    # The prose the advance is measured against. English letter frequency matters: a
    # sample of capitals or symbols measures a font nobody reads. This is ordinary
    # lowercase prose with its spaces, which is what the transcript mostly is.
    _MEASURE_SAMPLE = ("the artist asked for a wider dock and the transcript held its "
                       "measure so the line did not run on past where the eye returns")

    # READABILITY (Joe, 2026-09-21): the centre column widened 10%, 66 -> 73
    # characters. Still inside the 45-75 band the probe checks, with 2 to spare.
    _MEASURE_CHARS = 73          # 66 + 10%, still mid-band
    _MEASURE_MIN_PX = 500        # stays under 85 cpl at the smallest text
    _MEASURE_MAX_PX = 1100       # never a full-bleed wall of text

    def _reading_measure(self):
        """The document width that keeps ~66 characters per line at the CURRENT
        text size (PNL-L5; it was 90, the band's upper edge).

        The size is NOT on ``self.font()``. It is applied through the stylesheet
        built from ``self._font_scale`` (line 78), and a Qt stylesheet overrides
        setFont — so asking the widget's font returns a constant and the measure
        never moves. My first version did exactly that and its control caught
        it: 630px at every Aa step, which is the fallback constant times 90.

        So the scaled pixel size is computed the same way the formatter computes
        it, and the metrics are measured from a font built at that size.
        """
        try:
            from synapse.panel.message_formatter import _BODY_PX, _scale
            px = _scale(_BODY_PX, getattr(self, "_font_scale", 1.0))
        except Exception:
            px = t.SIZE_BODY
        adv = 0.0
        try:
            from PySide6.QtGui import QFont, QFontMetricsF
            f = QFont(self.font())
            f.setPixelSize(int(px))
            fm = QFontMetricsF(f)
            # NOT averageCharWidth(). That averages the WHOLE glyph set, capitals and
            # symbols prose barely uses included, so it overstates the advance of real
            # text and the column ends up holding far more than _MEASURE_CHARS. Caught
            # on the integrated tree, where PNL-L6's type scale moved the metrics:
            # averageCharWidth produced a 630px column that rendered 75.2 characters per
            # line -- outside the very band this constant exists to hold. Measuring a
            # prose sample and dividing gives the advance a reader actually gets, so the
            # ruled 66 stays ruled instead of being quietly retuned.
            adv = fm.horizontalAdvance(self._MEASURE_SAMPLE) / len(self._MEASURE_SAMPLE)
            if not adv or adv <= 0:
                adv = fm.averageCharWidth()
        except Exception:
            pass
        if not adv or adv <= 0:
            adv = float(px) * 0.55      # proportional-sans rule of thumb
        target = adv * self._MEASURE_CHARS
        return max(self._MEASURE_MIN_PX, min(target, self._MEASURE_MAX_PX))

    def resizeEvent(self, event):
        """Fill the pane; hold only the length of a line of text."""
        if getattr(self, "_measuring_resize", False):
            super().resizeEvent(event)
            return
        self._measuring_resize = True
        try:
            super().resizeEvent(event)
            self._fit_measure()
        finally:
            self._measuring_resize = False
            self._sync_empty_state()

    def _fit_measure(self):
        """Wrap at the reading measure when the pane is wider than it.

        The transcript itself always spans the pane, so it shares both edges
        with the header, prompt and navigation and its scrollbar sits on the
        right one. Text starts at the left edge. The limit is Qt's own fixed
        wrap width, not viewport margins: margins squeeze the widget into a
        column and leave strips that ignore the wheel.
        """
        measure = round(self._reading_measure())
        edit = QtWidgets.QTextEdit
        if self.viewport().width() > measure:
            self.setLineWrapColumnOrWidth(measure)
            self.setLineWrapMode(edit.LineWrapMode.FixedPixelWidth)
        else:
            self.setLineWrapMode(edit.LineWrapMode.WidgetWidth)

    # -- Message append methods ----------------------------------------------

    def append_user_message(self, text):
        """Append a user message to the chat history.

        Parameters
        ----------
        text : str
            The user's message text.
        """
        # W2-S2 (F4): land any in-flight off-main synapse format first, so this
        # synchronous insert never jumps ahead of a still-formatting reply.
        self._flush_pending_formats()
        grouped = self._should_group("user")
        self._maybe_insert_timestamp_divider("user")

        ts = _format_time(time.time())
        cursor = self.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        start = cursor.position()
        cursor.insertHtml(
            format_user_message(
                text, grouped=grouped, timestamp=ts,
                font_scale=self._font_scale,
            )
        )
        cursor.insertBlock()
        self.setTextCursor(cursor)
        self._apply_leading(start, grouped=grouped, speaker="YOU")
        self._update_sender("user")
        self._scroll_to_bottom()

    def append_synapse_message(self, content, signed=None):
        """Append a SYNAPSE response message to the chat history.

        Automatically hides the typing indicator if visible.

        W2-S2 (F4): the convergence seat of BOTH result paths (the streaming finalize
        via ``end_stream`` and the non-streaming direct append). The grouping decision
        and the sender-state advance always happen HERE, on the Qt thread (cheap).

        When the off-main path is ENABLED (``_async_format_enabled``), the pure formatter
        (``format_synapse_message`` — zero Qt, zero ``hou``) runs OFF the Qt thread on the
        pipeline's worker and only the prerendered HTML string crosses back for
        ``insertHtml`` on main; sender state advances at enqueue time so a rapid follow-up
        groups correctly while this one is still formatting, and a burst inserts in submit
        order (single-consumer FIFO).

        The off-main path is **OFF BY DEFAULT**, so this method keeps its historical
        SYNCHRONOUS contract (format + insert inline, on main, in a single ``append``
        telemetry phase). That is deliberate: many callers and tests read the document
        right after appending, and the panel's own result path (``synapse_panel._on_done``)
        is where the F4 design flips the switch — a one-line opt-in that this leg cannot
        land while ``synapse_panel.py`` is claimed by a peer. Enabling here without that
        wiring would change a synchronous contract the panel still depends on. See the
        W2-S2 receipt: mechanism shipped + proven, panel activation is the blocked
        remainder.

        Parameters
        ----------
        content : dict or str
            Response payload from the server.
        signed : str, optional
            Display-only authorship note (the model that produced the result),
            shown once at the head of a SYNAPSE group.
        """
        self.hide_typing_indicator()

        grouped = self._should_group("synapse")
        self._maybe_insert_timestamp_divider("synapse")
        ts = _format_time(time.time())
        fs = self._font_scale

        if not getattr(self, "_async_format_enabled", False) or self._fmt is None:
            # DEFAULT: synchronous — format + insert inline on this (main) thread, in a
            # SINGLE 'append' phase, exactly as the result path did before this leg.
            self._update_sender("synapse")
            with _timed_phase("append") as _ph:
                html_str = self._render_synapse_html(content, grouped, ts, signed, fs)
                try:
                    _ph.set_sizes(doc_chars=self.document().characterCount(),
                                  payload_chars=len(html_str))
                except Exception:
                    pass
                self._do_insert(html_str, grouped=grouped)
            return

        # OFF-MAIN: advance grouping state now (on main) so a rapid follow-up groups
        # correctly even though this message's HTML is still being formatted off-main.
        self._update_sender("synapse")
        job = FormatJob(
            render=lambda: self._render_offmain(content, grouped, ts, signed, fs),
            apply=lambda j: self._insert_prerendered(j.html, grouped=grouped),
        )
        self._fmt.submit(job)

    # -- Off-main format / on-main insert (W2-S2, F4) ------------------------

    def _render_synapse_html(self, content, grouped, ts, signed, font_scale):
        """PURE, off-main-safe render: ``format_synapse_message`` only. Touches NO Qt and
        NO ``hou`` — ``font_scale`` is passed in, never read off the widget off-main. No
        telemetry here; the caller owns the phase timing, so the sync path records ONE
        'append' sample (like base) while the async path times format and insert apart."""
        return format_synapse_message(
            content, grouped=grouped, timestamp=ts,
            font_scale=font_scale, signed=signed,
        )

    def _render_offmain(self, content, grouped, ts, signed, font_scale):
        """The worker-thread render: the pure formatter timed under the ``append`` phase.
        Run off the Qt thread it lands in that phase's OFF-MAIN counters
        (``record_result_phase`` derives the thread identity itself) — exactly how the F4
        win (the four-regex pass leaving the Qt thread) becomes visible in the ledger,
        never confused for a main-thread stall."""
        with _timed_phase("append") as _ph:
            html_str = self._render_synapse_html(content, grouped, ts, signed, font_scale)
            try:
                _ph.set_sizes(payload_chars=len(html_str))
            except Exception:
                pass
        return html_str

    def _apply_leading(self, start_pos, grouped=False, speaker=None):
        """Add ``CHAT_LEADING_PT`` of absolute leading to every block just inserted
        (from ``start_pos`` to End) — W5-PANEL item 5, the chat read "tight".

        ABSOLUTE (LineDistanceHeight), because this QTextDocument drops CSS
        line-height and ProportionalHeight (both measured inert —
        message_formatter.py:43). Applied to the NEW range only, never the whole
        document, so it stays O(inserted) on the latency-critical main thread.
        Best-effort: a leading failure must never break the insert."""
        try:
            cur = self.textCursor()
            cur.setPosition(max(0, int(start_pos)))
            cur.movePosition(QtGui.QTextCursor.End, QtGui.QTextCursor.KeepAnchor)
            bf = QtGui.QTextBlockFormat()
            # Code wraps. The formatter declares white-space:pre-wrap on <pre>,
            # and Qt ignores it: the importer marks every <pre> block
            # non-breakable, so one long VEX line widened the whole document
            # (866px against a 400px text width, measured offscreen
            # 2026-10-07). With the horizontal scrollbar off, the line's end
            # was simply unreadable -- and so was the code block's Copy
            # control, which sits at the right of that widened row. Clearing
            # the flag on the inserted range is what pre-wrap promised.
            bf.setNonBreakableLines(False)
            lead = t.chat_leading_px()
            if lead > 0:
                bf.setLineHeight(lead, _LINE_DISTANCE_HEIGHT_INT)
            cur.mergeBlockFormat(bf)
            if lead <= 0:
                return
            self._apply_turn_rhythm(start_pos, grouped=grouped, speaker=speaker)
        except Exception:
            pass

    def _do_insert(self, html_str, grouped=False):
        """Raw cursor insert at End (no telemetry). The only Qt work in the result path —
        ``insertHtml``'s O(document) re-layout — and it only ever runs on the Qt main
        thread (the sync path is on main; the async path routes here via ``_drain_fmt``)."""
        self._erase_waiting()
        cursor = self.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        start = cursor.position()
        self._reply_at = QtGui.QTextCursor(cursor)
        self._reply_at.setKeepPositionOnInsert(True)
        cursor.insertHtml(drop_dead_links(html_str or "", leads_to_a_node))
        cursor.insertBlock()
        self.setTextCursor(cursor)
        self._apply_leading(start, grouped=grouped, speaker="SYNAPSE")
        self._scroll_to_bottom()

    def _insert_prerendered(self, html_str, grouped=False):
        """Insert a PRERENDERED HTML string on the Qt main thread, timed as an on-main
        ``append`` sample. Ordering across a burst is guaranteed upstream by the
        pipeline's single-consumer FIFO, so this simply appends at End in drain order.
        ``doc_chars`` is captured BEFORE the insert, recording the document size the
        layout had to walk."""
        with _timed_phase("append") as _ph:
            try:
                _ph.set_sizes(doc_chars=self.document().characterCount(),
                              payload_chars=len(html_str or ""))
            except Exception:
                pass
            self._do_insert(html_str, grouped=grouped)

    def _on_fmt_ready(self):
        """Called FROM the formatter's worker thread when a job finishes. Marshal the
        drain onto the Qt main thread via the queued signal — no Qt object is touched
        here; the actual insert happens in ``_drain_fmt`` / ``_insert_prerendered``."""
        try:
            self._fmt_ready.emit()
        except Exception:
            pass

    @Slot()
    def _drain_fmt(self):
        """Main-thread slot: insert every ready prerendered result, in submit order."""
        fmt = getattr(self, "_fmt", None)
        if fmt is None:
            return
        try:
            fmt.drain()
        except Exception:
            pass

    def _flush_pending_formats(self, timeout=2.0):
        """Drain any in-flight off-main synapse formats to the document BEFORE a
        synchronous same-thread insert (user / system message, stream open), so the
        GLOBAL insert order equals the call order across senders. Bounded: it waits only
        for already-submitted formats — pure millisecond string work — and is a no-op in
        the common case (nothing pending). Call on the main thread."""
        self._erase_waiting()
        fmt = getattr(self, "_fmt", None)
        if fmt is None:
            return
        try:
            fmt.wait_idle(timeout)
            fmt.drain()
        except Exception:
            pass

    def enable_off_main_format(self, enabled=True):
        """Turn the off-main formatting path on (or off). This is the panel's F4 opt-in:
        ``synapse_panel`` calls it once (in the result path / at panel construction) so
        ``format_synapse_message`` runs on the worker thread for panel results. Off by
        default because it changes ``append_synapse_message`` from synchronous to
        deferred — safe only where the caller does not read the document synchronously
        after appending (the live panel, driven by a running Qt event loop, does not)."""
        self._async_format_enabled = bool(enabled)

    def shutdown(self):
        """Stop welcome motion and the off-main formatter for a clean teardown."""
        self.end_waiting()
        self._invitation_motion.cancel()
        fmt = getattr(self, "_fmt", None)
        if fmt is not None:
            try:
                fmt.stop()
            except Exception:
                pass

    def append_save_offer(self, text, line, link="Save it"):
        """A line of the panel's own with one link, which hands ``line`` back when pressed."""
        self.append_system_message(text)
        cursor = self.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        cursor.insertHtml(format_save_link(line, link, self._font_scale))
        cursor.insertBlock()
        self.setTextCursor(cursor)

    def append_system_message(self, text):
        """Append a system/status message to the chat history.

        Parameters
        ----------
        text : str
            The system message text.
        """
        # W2-S2 (F4): land any in-flight off-main synapse format first (call order).
        self._flush_pending_formats()
        # System messages don't participate in grouping — they break groups
        self._last_sender = "system"
        self._last_message_time = time.time()

        cursor = self.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        start = cursor.position()
        cursor.insertHtml(
            format_system_message(text, font_scale=self._font_scale)
        )
        cursor.insertBlock()
        self.setTextCursor(cursor)
        self._apply_leading(start)
        self._scroll_to_bottom()

    # -- Result-path cost bound (W1-MTFIX) -----------------------------------

    def set_max_result_blocks(self, n):
        """Bound the QTextDocument to at most ``n`` blocks (oldest trimmed first).

        The append/finalize main-thread cost is dominated by ``insertHtml``'s Qt
        rich-text re-layout, which is O(document): it grows with conversation length
        because the document is unbounded. This is the O(1) Qt-native lever that
        caps it — ``QTextDocument.setMaximumBlockCount`` — so the worst-case
        re-layout stays flat no matter how long the session runs, which is the
        architectural fix FRZ_REPRO names for the result path.

        OPT-IN, default unlimited: not called at construction, because trimming is a
        content decision (a message spans several blocks, so a block cap can clip the
        oldest message mid-body — whole-message trimming is the follow-up). Enabling
        it, and picking the cap, is a UX call this leg does not make unilaterally
        against the 'no result-content regression' bar. ``n <= 0`` restores unlimited.

        Verified present on this build's PySide6 (QTextDocument.setMaximumBlockCount,
        H22.0.400). Best-effort: never raises."""
        try:
            self.document().setMaximumBlockCount(int(n) if n and n > 0 else 0)
        except Exception:
            pass

    # -- Streaming (token-by-token) ------------------------------------------

    def begin_stream(self):
        """Open a streaming SYNAPSE reply. Tokens append as plain text; a single
        end_stream() replaces them with the fully-formatted message. One removal
        at the end (not per-tick) — no typing-indicator-style accumulation."""
        # W2-S2 (F4): land any in-flight off-main synapse format before opening a new
        # stream, so streamed tokens never interleave ahead of a prior reply.
        self.end_waiting()
        self._flush_pending_formats()
        self.hide_typing_indicator()
        cursor = self.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        fmt = QtGui.QTextCharFormat()
        fmt.setFont(self.document().defaultFont())
        fmt.setForeground(QtGui.QColor(t.TEXT_PRIMARY))
        cursor.setCharFormat(fmt)
        self.setTextCursor(cursor)
        # A cursor, not an int: an edit BEFORE the stream (a Copy label
        # swapping to "Copied" and back, +/-2 chars) moves it with the text,
        # so end_stream never deletes from a stale offset. Keep-on-insert so
        # the streamed tokens appended AT it do not carry it forward.
        anchor = QtGui.QTextCursor(cursor)
        anchor.setKeepPositionOnInsert(True)
        self._stream_anchor = anchor
        self._streaming = True

    def stream_chunk(self, text):
        """Append a streamed token as plain text (fast, no reformat)."""
        self.end_waiting()
        if not getattr(self, "_streaming", False):
            return
        cursor = self.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        fmt = QtGui.QTextCharFormat()
        fmt.setFont(self.document().defaultFont())
        fmt.setForeground(QtGui.QColor(t.TEXT_PRIMARY))
        cursor.insertText(text, fmt)
        self.setTextCursor(cursor)
        self._scroll_to_bottom()

    def end_stream(self, final_content=None, signed=None):
        """Close the stream: drop the streamed plain text and re-append the
        message fully formatted (markdown, code blocks, clickable node links).
        ``signed`` adds the display-only authorship note to the finalized reply."""
        self.end_waiting()
        if not getattr(self, "_streaming", False):
            return
        self._streaming = False
        cursor = self.textCursor()
        anchor = getattr(self, "_stream_anchor", None)
        self._stream_anchor = None
        if anchor is not None and not anchor.isNull():
            cursor.setPosition(anchor.position())
        cursor.movePosition(QtGui.QTextCursor.End, QtGui.QTextCursor.KeepAnchor)
        cursor.removeSelectedText()
        self.setTextCursor(cursor)
        if final_content:
            self.append_synapse_message(final_content, signed=signed)
        else:
            self._update_sender("synapse")
            self._scroll_to_bottom()

    # -- Waiting line ---------------------------------------------------------

    def begin_waiting(self, text):
        """Show ``text`` and the seconds since now as the last line, from the
        first second on. It lives in the view alone: the conversation that is
        saved and sent is kept elsewhere and never holds it."""
        self.end_waiting()
        self._waiting_text = text
        self._waiting_since = time.monotonic()
        self._waiting_timer.start()

    def end_waiting(self):
        """The wait is over. Safe to call for every token."""
        if self._waiting_timer.isActive():
            self._waiting_timer.stop()
        self._erase_waiting()

    def _draw_waiting(self):
        bar = self.verticalScrollBar()
        follow = bar.value() >= bar.maximum()       # an artist reading further up stays there
        self._erase_waiting()
        cursor = QtGui.QTextCursor(self.document())     # its own cursor, so a selection survives
        cursor.movePosition(QtGui.QTextCursor.End)
        anchor = QtGui.QTextCursor(cursor)
        anchor.setKeepPositionOnInsert(True)
        fmt = QtGui.QTextCharFormat()
        fmt.setFont(self.document().defaultFont())
        fmt.setForeground(QtGui.QColor(t.TEXT_SECONDARY))
        if cursor.block().text():       # after words that already arrived: a line of its own
            cursor.insertBlock()
        cursor.insertText("%s %s" % (self._waiting_text, elapsed(time.monotonic() - self._waiting_since)), fmt)
        self._waiting_anchor = anchor
        if follow:
            self._scroll_to_bottom()

    def _erase_waiting(self):
        """Take the line out before anything else is added, so it is always the
        last one and never ends up between two messages."""
        anchor, self._waiting_anchor = self._waiting_anchor, None
        if anchor is None:
            return
        cursor = QtGui.QTextCursor(self.document())
        cursor.setPosition(min(anchor.position(), self.document().characterCount() - 1))
        cursor.movePosition(QtGui.QTextCursor.End, QtGui.QTextCursor.KeepAnchor)
        cursor.removeSelectedText()

    # -- Typing indicator (animated dots) ------------------------------------

    def show_typing_indicator(self):
        """Show an animated 'SYNAPSE is thinking...' indicator."""
        if self._typing_indicator_active:
            return
        self._typing_indicator_active = True
        self._typing_phase = 0
        self._insert_typing_html()
        self._typing_timer.start()

    def hide_typing_indicator(self):
        """Remove the typing indicator and stop animation."""
        if not self._typing_indicator_active:
            return
        self._typing_indicator_active = False
        self._typing_timer.stop()
        # Remove the last block (typing indicator)
        cursor = self.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        cursor.movePosition(
            QtGui.QTextCursor.StartOfBlock, QtGui.QTextCursor.KeepAnchor
        )
        cursor.removeSelectedText()
        cursor.deletePreviousChar()
        self.setTextCursor(cursor)

    def _insert_typing_html(self):
        """Insert or replace typing indicator HTML (built Qt-free by
        message_formatter.format_typing_indicator)."""
        html_str = format_typing_indicator(
            self._typing_phase, self._font_scale, _BUBBLE_MARGIN_Y)
        cursor = self.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        cursor.insertHtml(html_str)
        cursor.insertBlock()
        self.setTextCursor(cursor)
        self._scroll_to_bottom()

    def _cycle_typing_dots(self):
        """Timer callback: cycle through ., .., ... phases."""
        if not self._typing_indicator_active:
            return
        # Remove current indicator
        cursor = self.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        cursor.movePosition(
            QtGui.QTextCursor.StartOfBlock, QtGui.QTextCursor.KeepAnchor
        )
        cursor.removeSelectedText()
        cursor.deletePreviousChar()
        self.setTextCursor(cursor)
        # Advance phase and re-insert
        self._typing_phase = (self._typing_phase + 1) % 3
        self._insert_typing_html()
