"""Real Qt camera probes in isolated processes (never substitutes a mock Qt)."""

import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


if __name__ != "__main__":
    import pytest

    @pytest.mark.parametrize("density", ["airy", "standard", "tight"])
    def test_camera_rows_card_and_document_in_real_qt(density):
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", SYNAPSE_REDUCED_MOTION="1",
                   PYTHONDONTWRITEBYTECODE="1")
        bound = os.environ.get("SYNAPSE_HYTHON")
        # -I drops hython's stdlib bootstrap ('No module named encodings'), so
        # the isolation flag is passed only to a plain CPython runner.
        isolate = [] if "hython" in Path(sys.executable).name.lower() else ["-I"]
        command = [bound] if bound else [sys.executable, *isolate]
        run = subprocess.run([*command, str(Path(__file__).resolve()), density],
                             cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        if run.returncode == 77:
            pytest.skip(run.stdout.strip())
        assert run.returncode == 0, run.stdout + run.stderr
        assert '"verified": true' in run.stdout


def probe(density):
    import logging
    logging.disable(logging.CRITICAL)  # avoid the product's external log sink
    sys.path.insert(0, str(ROOT / "python"))
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
    except ImportError:
        try:
            from PySide2 import QtCore, QtGui, QtWidgets
        except ImportError:
            print("NOT_RUN: no PySide6/PySide2 in this interpreter")
            raise SystemExit(77)
    from synapse.panel import compositor
    from synapse.panel.designsystem import rhythm, tokens as t
    from synapse.panel.synapse_panel import SynapsePanel
    from synapse.panel.face_token import FaceToken, UNKNOWN
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    panel = SynapsePanel()
    profile = {"airy": "curious", "standard": "expert", "tight": "ml"}[density]
    panel._recompose(profile)
    panel.resize(380, 760)
    panel.show()
    app.processEvents()
    composed_initial = {name: list(widget.minimumSizeHint().toTuple())
                        for name, widget in panel._region_cache.items()}
    composed_initial["panel"] = list(panel.minimumSizeHint().toTuple())
    try:
        # Existing layout owners, including nested anonymous rows, all inherit
        # their owner's spacing. These are geometry checks, not source guesses.
        # TOKEN is no longer built by the panel (artist request, 2026-09-22).
        # Exercise the retained compatibility component explicitly so its
        # measured row geometry and UNKNOWN semantics keep their coverage.
        assert panel._token_face is None and panel._face_pills == {}
        token_face = FaceToken(scale=panel._chrome_scale)
        token_face.setParent(panel)
        rhythm.apply(token_face, density)
        token_face.hide()
        regions = [panel._region_cache["_build_context_ribbon"], token_face]
        for region in regions:
            assert region.minimumSizeHint().width() <= 380, (region.objectName(), region.minimumSizeHint())
            layout = region.layout()
            assert layout.spacing() == t.gap(rhythm.ROLE_GAPS[region.property("rhythm_role")], density)
        header = panel._region_cache["_build_rail"]
        # Landing r3: the header row is a stack-owned toolbar (gap 4/6/3) inside
        # the shell rail; twelve chrome items each pay one gap, so this owner
        # is what keeps the rail inside the docking bound with the gutter back.
        row_owner = header.layout().itemAt(0).widget()
        assert row_owner.property("rhythm_role") == "stack"
        row = row_owner.layout()
        assert row.spacing() == t.gap(rhythm.ROLE_GAPS["stack"], density)
        assert header.layout().spacing() == t.gap(rhythm.ROLE_GAPS["shell"], density)
        assert sum(header.layout().itemAt(i).layout() is not None
                   for i in range(header.layout().count())) == 0
        # Stop is state-gated to working only; a compose must not un-hide it.
        assert panel._stop_btn.isHidden()
        assert panel._help_btn.text() == "?"
        # RULING-3: the four shell regions carry the GUTTER inset; the root
        # band pays no gap and no inset (the B4 composer cap holds).
        ribbon = panel._region_cache["_build_context_ribbon"]
        direct_face = panel._recall_card.parentWidget()
        # bc-wave BC-5: no tab row - the pills ride the ribbon shell.
        assert not panel.findChildren(QtWidgets.QWidget, "DsTabRow")
        # RULING_JOE_FIVE J5 (2026-09-05): the header meets the pane's top
        # edge and carries the shell role's top-edge condition
        # (rhythm_edge="top") - SPACE_32 air after the user's 2026-09-24
        # spacing refinement, density-scaled through
        # tokens.gap - so the wordmark is not choked by the edge. The role's
        # default is unchanged: only the direct face's outer bottom edge
        # mirrors the header's air; the ribbon keeps SPACE_SM.
        for shell in (header, ribbon, direct_face):
            assert shell.property("rhythm_role") == "shell", shell.objectName()
            m = shell.layout().contentsMargins()
            top = t.gap(t.SPACE_32, density) if shell is header else t.SPACE_SM
            bottom = t.gap(t.SPACE_32, density) if shell is direct_face else t.SPACE_SM
            assert (m.left(), m.top(), m.right(), m.bottom()) == (
                t.GUTTER, top, t.GUTTER, bottom), shell.objectName()
        assert panel.layout().spacing() == 0
        rm = panel.layout().contentsMargins()
        assert (rm.left(), rm.top(), rm.right(), rm.bottom()) == (0, 0, 0, 0)
        # Repair round (CRUX r3): the WORK and REVIEW faces are the same
        # structural whitespace as the direct face (REDESIGN section 3 'Space -
        # load-bearing') - shells with the GUTTER inset, not margin-less groups.
        for face in (panel._work_face, panel._review_face):
            assert face is not None
            assert face.property("rhythm_role") == "shell", type(face).__name__
            m = face.layout().contentsMargins()
            assert (m.left(), m.top(), m.right(), m.bottom()) == (
                t.GUTTER, t.SPACE_SM, t.GUTTER, t.SPACE_SM), type(face).__name__
        # Repair round (CRUX r3): the brand never elides. At PANEL_PREF_WIDTH
        # the composed layout can be below its minimum (airy: 393); Qt then
        # takes from the biggest items first, and the wordmark was the biggest.
        # The Ignored chrome labels give way; the wordmark holds its own hint.
        panel.resize(t.PANEL_PREF_WIDTH, 760)
        app.processEvents()
        word = panel._wordmark
        assert word.minimumWidth() >= word.sizeHint().width(), (word.minimumWidth(), word.sizeHint().width())
        assert word.width() >= word.sizeHint().width(), (word.width(), word.sizeHint().width())
        panel.resize(380, 760)
        app.processEvents()
        # bc-wave BC-1 (direction B): the act band and its divider are gone;
        # the composer sits directly in the direct-face shell, whose own gap
        # is the transcript->composer beat.
        composer = panel._input.parentWidget()
        assert composer.parentWidget() is direct_face
        assert not direct_face.findChildren(QtWidgets.QWidget, "DsDivider")
        assert not hasattr(panel, "_font_btn")
        # RULING-4c: one type applier per widget - every rail
        # control (DsVerb) share pixel size and tracking byte-for-byte.
        # (FaceReview / RecallCard verbs keep their own ratified L5 type.)
        verbs = header.findChildren(QtWidgets.QPushButton, "DsVerb")
        assert len(verbs) >= 2, [v.text() for v in verbs]
        reference = (QtGui.QFontInfo(panel._ctx_label.font()).pixelSize(), panel._ctx_label.font().letterSpacing())
        for widget in verbs:
            assert (QtGui.QFontInfo(widget.font()).pixelSize(),
                    widget.font().letterSpacing()) == reference, widget.text()
        # RULING-4d: the context label is UI label text (sans); the recall
        # header is the section eyebrow (mono). Two things, two treatments.
        from synapse.panel.designsystem import fontload
        sans = QtGui.QFontInfo(fontload.apply_family(QtGui.QFont())).family()
        mono = QtGui.QFontInfo(fontload.apply_family(QtGui.QFont(), mono=True)).family()
        assert sans != mono
        assert QtGui.QFontInfo(panel._ctx_label.font()).family() == sans
        assert QtGui.QFontInfo(panel._recall_card.header.font()).family() == mono
        compositor._repolish_tree(panel)
        # The inherited active underline is SIGNAL. The sheet is the owner.
        assert t.SIGNAL in panel.styleSheet()
        for value in token_face._rows.values():
            assert value.objectName() == "DsParmValue"
            assert value.parentWidget().property("rhythm_role") == "parm_row"
            assert value.width() == 64
        token_face.set_row("cost", None)
        assert token_face._rows["cost"].text() == UNKNOWN == "UNKNOWN"
        token_face.set_row("cost", 0)
        assert token_face._rows["cost"].text() == "0"

        card = panel._recall_card
        for status, hit, expected in (("SUCCESS", True, "Saved"), ("BLOCKED", True, "Not allowed"),
                                      ("UNAVAILABLE", True, "Couldn't look"), ("SUCCESS", False, None)):
            panel._display_recall_result({"STATUS": status, "payload": {"hit": hit, "deposit": "line\n" * 100}})
            app.processEvents()
            assert card.isHidden() is (expected is None)        # nothing found: nothing to show
            if expected is None:
                continue
            assert card.status.text() == expected
            assert card.minimumSizeHint().width() <= 380
            assert card.layout().spacing() == 0
            assert card.header.height() == 40
            footer = card.findChild(QtWidgets.QWidget, "DsCardFooter")
            assert footer.height() == 40
            ink = card.status.palette().color(QtGui.QPalette.WindowText)
            # Pin carried for CRIT.md 2026-09-15 ranked change 5: BLOCKED is the
            # top of the grey ladder (TEXT_BRIGHT), not a hue (qss.py, the
            # [rhythm_role="tag"][status="BLOCKED"] rule). Still asserts an exact
            # colour per status -- the assertion is not loosened.
            assert ink == QtGui.QColor(t.TEXT_BRIGHT if status == "BLOCKED" else t.TEXT_SECONDARY)
        deposit = "<b>literal deposit</b>\n" * 50
        card.set_result({"found": True, "matches": [{"content": deposit}]})
        assert card.body.toPlainText() == deposit
        card._copy_deposit()
        assert app.clipboard().text() == deposit
        card.set_result({"found": True})
        assert card.body.toPlainText() == "UNKNOWN" and not card.action.isEnabled()

        chat = panel._chat
        chat.clear()
        chat.append_synapse_message("First reply.\n\nSecond paragraph.")
        chat._flush_pending_formats()
        first = chat.document().begin()
        # Switching from the greeting leaves an empty timestamp separator.
        # Measure the inserted reply, not that preceding placeholder block.
        while first.isValid() and not first.text():
            first = first.next()
        assert first.isValid()
        assert first.blockFormat().lineHeight() == t.chat_leading_px()
        # Amended by declaration, PNL-L5 (2026-09-21). The transcript now reads its OWN
        # rhythm names instead of borrowing the shared "group" key: chat_display sets
        # ROLE_GAPS["turn_same"] between messages from one speaker and ROLE_GAPS["turn"]
        # between turns. The shared keys were deliberately left untouched so cards,
        # parameter rows and the rail did not move with the transcript. The first block
        # starts a turn, so "turn" is the key this assertion belongs to. Caught by the
        # composed gate, not by the leg: a leg runs only the tests its acceptance names,
        # and this pin lives in a file the leg never touched.
        assert first.blockFormat().topMargin() == t.gap(rhythm.ROLE_GAPS["turn"], density)
        label_cursor = QtGui.QTextCursor(first)
        label_cursor.movePosition(QtGui.QTextCursor.NextCharacter, QtGui.QTextCursor.KeepAnchor)
        # Soft Editorial (2026-09-23) gives the assistant coral identity;
        # the label must still survive the rhythm pass without becoming grey.
        assert label_cursor.charFormat().foreground().color() == QtGui.QColor(t.CHAT_ASSISTANT)
        chat.append_synapse_message("YOUR shader stays body text.")
        chat._flush_pending_formats()
        grouped = chat.document().find("YOUR shader")
        assert not grouped.isNull()
        assert not grouped.blockFormat().property(QtGui.QTextFormat.UserProperty + 1)
        # Amended by declaration, PNL-L5 (2026-09-21), same change as the block above:
        # a grouped message continues one speaker's turn, so it takes the transcript's
        # own "turn_same" key rather than the shared "row" key it used to borrow.
        assert grouped.blockFormat().topMargin() == t.gap(rhythm.ROLE_GAPS["turn_same"], density)
        # The artist's label is sea-green; search from the end so the earlier
        # body words "YOUR shader" cannot be mistaken for the speaker label.
        you_start = chat.document().characterCount() - 1
        chat.append_user_message("you speak")
        chat._flush_pending_formats()
        you_cursor = chat.document().find("YOU", you_start)
        assert not you_cursor.isNull()
        assert you_cursor.block().blockFormat().property(QtGui.QTextFormat.UserProperty + 1) == "YOU"
        you_label = QtGui.QTextCursor(you_cursor.block())
        you_label.movePosition(QtGui.QTextCursor.NextCharacter, QtGui.QTextCursor.KeepAnchor)
        assert you_label.charFormat().foreground().color() == QtGui.QColor(t.CHAT_USER)
        content = chat.toPlainText()
        for target in ("tight", "airy", density):
            panel._recompose({"airy": "curious", "standard": "expert", "tight": "ml"}[target])
            assert chat.toPlainText() == content
            # Amended by declaration, PNL-L5 (2026-09-21): the density re-apply path reads
        # the same transcript key as the first block above, "turn", not the shared
        # "group". Same one change, third site.
        assert first.blockFormat().topMargin() == t.gap(rhythm.ROLE_GAPS["turn"], target)
        chat.font_scale = 1.5
        chat.begin_stream()
        chat.stream_chunk("live words")
        assert chat.document().defaultFont().pixelSize() == t.scaled(t.SIZE_BODY, 1.5)
        live = chat.document().find("live words")
        assert live.charFormat().font().pixelSize() == t.scaled(t.SIZE_BODY, 1.5)
        panel._input.setPlainText("existing prompt")
        cursor = panel._input.textCursor()
        cursor.movePosition(QtGui.QTextCursor.End)
        panel._input.setTextCursor(cursor)
        panel._set_prompt_font(panel._input, 1.5)
        assert panel._input.currentFont().pixelSize() == t.scaled(t.SIZE_UI, 1.5)
        old_text = panel._input.document().find("existing prompt")
        assert old_text.charFormat().font().pixelSize() == t.scaled(t.SIZE_UI, 1.5)
        print(json.dumps({"density": density, "verified": True,
                          "scope": "owned component assertions; composed gate not certified",
                          "composed_initial": composed_initial}, sort_keys=True))
    finally:
        panel.close()


if __name__ == "__main__":
    assert os.environ.get("QT_QPA_PLATFORM") == "offscreen"
    assert os.environ.get("SYNAPSE_REDUCED_MOTION") == "1"
    probe(sys.argv[1])
