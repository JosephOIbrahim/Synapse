"""The list of Solaris setups SYNAPSE builds itself, with each one's fields.

It takes the chat's place, as the Build HDA form does. It reads the stage to
offer prims, and writes nothing: ``build_requested`` hands the pick to the panel.
"""
from __future__ import annotations

import logging

try:
    from PySide6 import QtCore, QtWidgets
except ImportError:  # pragma: no cover
    from PySide2 import QtCore, QtWidgets

from synapse.panel import recipe_action
from synapse.panel.designsystem import components as c, rhythm, setup_list, tokens as t
from synapse.scene_recipes import library
from synapse.scene_recipes.contract import Refusal

logger = logging.getLogger(__name__)
PARENT = "/stage"


class RecipePicker(QtWidgets.QWidget):
    build_requested = QtCore.Signal(str, dict, str)
    closed = QtCore.Signal()

    def __init__(self, scale=t.FONT_SCALE_DEFAULT, density="standard", parent=None):
        super().__init__(parent)
        self._scale = scale
        self._density = density
        self._fields: dict = {}
        self._prims = None
        self.setObjectName("DsSetupList")
        setup_list.apply(self, scale)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setProperty("rhythm_role", "group")
        # The fields scroll in a short pane. The message and the buttons stay in view.
        outer = QtWidgets.QVBoxLayout(self)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setMinimumHeight(0)
        outer.addWidget(self.scroll, 1)
        page = QtWidgets.QWidget()
        page.setObjectName("DsSetupPage")
        page.setProperty("rhythm_role", "group")
        self.scroll.setWidget(page)
        page.installEventFilter(self)
        lay = QtWidgets.QVBoxLayout(page)
        lay.addWidget(c.label("Build a Solaris setup", role="title", scale=scale))
        self.choice = QtWidgets.QComboBox()
        self.choice.setAccessibleName("Setup")
        for recipe in library.RECIPES.values():
            self.choice.addItem(recipe.title, recipe.id)
        self._shrinks(self.choice)
        lay.addWidget(self.choice)
        self.summary = self._text("body")
        lay.addWidget(self.summary)
        self._form = QtWidgets.QWidget()
        self._form.setProperty("rhythm_role", "group")
        self._rows = QtWidgets.QVBoxLayout(self._form)
        lay.addWidget(self._form)
        lay.addWidget(self._text("caption", "Builds in %s, after the displayed node. One undo step. "
                                            "No model request." % PARENT))
        self.message = self._text("body")
        self.message.hide()
        outer.addWidget(self.message)
        buttons = QtWidgets.QHBoxLayout()
        self.build = c.Button("Build", variant="primary")
        self.build.clicked.connect(self._submit)
        self.back = c.Button("Back to chat", variant="secondary")
        self.back.clicked.connect(self.closed)
        buttons.addWidget(self.build)
        buttons.addWidget(self.back)
        buttons.addStretch(1)
        outer.addLayout(buttons)
        outer.addStretch(0)
        self.choice.currentIndexChanged.connect(self._show_recipe)
        self._show_recipe()

    def _fit(self):
        """No taller than the fields, so the buttons follow them in a tall pane."""
        layout = self.scroll.widget().layout()
        needed = max(layout.sizeHint().height(), layout.totalHeightForWidth(self.scroll.viewport().width()))
        if needed != self.scroll.maximumHeight():
            self.scroll.setMaximumHeight(needed)

    def eventFilter(self, watched, event):  # noqa: N802
        if event.type() in (QtCore.QEvent.Type.LayoutRequest, QtCore.QEvent.Type.Resize):
            QtCore.QTimer.singleShot(0, self, self._fit)
        return super().eventFilter(watched, event)

    # -- pieces -----------------------------------------------------------
    @staticmethod
    def _shrinks(widget):
        """A long prim path must not make the panel wider."""
        widget.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        widget.setMinimumWidth(0)
        if isinstance(widget, QtWidgets.QComboBox):
            widget.setSizeAdjustPolicy(
                QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            widget.setMinimumContentsLength(8)

    def _text(self, role, words=""):
        label = c.label(words, role=role, scale=self._scale)
        label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        return label

    @property
    def recipe_id(self) -> str:
        return self.choice.currentData()

    def _show_recipe(self, *_):
        while self._rows.count():
            old = self._rows.takeAt(0).widget()
            if old is not None:
                old.hide()
                old.deleteLater()
        self._fields = {}
        self.say("")
        self.summary.setText(recipe_action.SUMMARIES[self.recipe_id])
        for slot in library.RECIPES[self.recipe_id].slots:
            self._rows.addWidget(self._row(slot))
        rhythm.apply(self, self._density)

    def _row(self, slot):
        label, hint = recipe_action.FIELDS[self.recipe_id][slot.name]
        if slot.kind == "flag":
            box = QtWidgets.QCheckBox(label)
            box.setObjectName("DsHdaOption")
            box.setChecked(bool(slot.default))
            self._fields[slot.name] = box
            return box
        row = QtWidgets.QWidget()
        row.setProperty("rhythm_role", "stack")
        lay = QtWidgets.QVBoxLayout(row)
        name = self._text("caption", label)
        lay.addWidget(name)
        if slot.kind == "choice":
            field = QtWidgets.QComboBox()
            if hint:
                field.addItem(hint, "")
            for choice in slot.choices:
                field.addItem("Karma " + choice.upper() if slot.name == "engine" else choice.capitalize(), choice)
        else:
            field = QtWidgets.QLineEdit()
            field.setPlaceholderText(hint)
        if isinstance(field, QtWidgets.QLineEdit):
            field.returnPressed.connect(self._submit)
        field.setAccessibleName(label)
        self._shrinks(field)
        name.setBuddy(field)
        self._fields[slot.name] = field
        on_stage = slot.kind == "prim_path" and slot.name != "prim_path"
        if slot.kind != "node_path" and not on_stage:
            lay.addWidget(field)
            return row
        line = QtWidgets.QHBoxLayout()
        line.addWidget(field, 1)
        if on_stage:
            # Not an editable combo box: in Houdini its first click does not take the keyboard.
            pick = c.Button("Pick", variant="secondary")
            pick.setAccessibleName("Pick from the stage: " + label)
            pick.clicked.connect(lambda: self._pick_prim(slot.name, field, pick))
        else:
            pick = c.Button("Use selected", variant="secondary")
            pick.clicked.connect(lambda: self._use_selected(field))
        line.addWidget(pick)
        lay.addLayout(line)
        return row

    # -- the scene, read only ----------------------------------------------
    def refresh(self):
        """Start clean. Called each time the list opens."""
        self._read_stage()
        self.say("")

    def _read_stage(self):
        self._prims = None
        try:
            import hou

            from synapse.scene_recipes import reader
            self._prims = reader.stage_prims(hou, PARENT)
        except Exception:  # noqa: BLE001 -- the fields can still be typed
            logger.debug("the stage was not read for the list", exc_info=True)

    def prim_menu(self, name, field):
        """The stage's prims for one field; choosing one fills it in."""
        menu = c.ModelMenu(self, title="On the stage", scale=self._scale)
        paths = recipe_action.prims_for(name, self._prims)
        for path in paths:
            menu.addAction(path, lambda path=path: field.setText(path))
        if not paths:
            menu.addAction("The stage could not be read" if self._prims is None else
                           "Nothing on the stage to pick").setEnabled(False)
        return menu

    def _pick_prim(self, name, field, button):
        self._read_stage()
        menu = self.prim_menu(name, field)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(button.mapToGlobal(QtCore.QPoint(0, button.height())))

    def _use_selected(self, field):
        try:
            import hou
            picked = [node.path() for node in hou.selectedNodes()]
        except Exception:  # noqa: BLE001
            logger.debug("the selection was not read", exc_info=True)
            picked = []
        if len(picked) == 1:
            field.setText(picked[0])
            self.say("")
        else:
            self.say("Select one node first." if not picked else "Select only one node.")

    # -- the pick -----------------------------------------------------------
    def values(self) -> dict:
        out = {}
        for name, field in self._fields.items():
            if isinstance(field, QtWidgets.QCheckBox):
                out[name] = field.isChecked()
            elif isinstance(field, QtWidgets.QComboBox):
                out[name] = field.currentData()
            else:
                out[name] = field.text()
        return out

    def _submit(self):
        if not self.build.isEnabled():
            return
        given = recipe_action.typed(self.recipe_id, self.values())
        if isinstance(given, Refusal):
            self.say(" ".join(part for part in (given.why, given.next_step) if part))
            return
        self.say("")
        self.build_requested.emit(self.recipe_id, given, PARENT)

    def say(self, words: str):
        self.message.setText(words)
        self.message.setVisible(bool(words))

    def say_refusal(self, receipt):
        self.say(" ".join(part for part in ("Not built.", receipt.get("why"), receipt.get("next_step")) if part))

    def set_building(self, on: bool):
        self.build.setEnabled(not on)
        self.build.setText("Building…" if on else "Build")
        self.choice.setEnabled(not on)
        self._form.setEnabled(not on)
