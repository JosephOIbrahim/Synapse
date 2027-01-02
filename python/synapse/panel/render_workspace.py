"""Modeless artist Render workspace. The farm service owns all execution.

transport_factory(tool_name, arguments) may inject a worker with succeeded,
failed, finished signals and start(). Workers have no dialog parent and remain
retained until finished, including after the artist closes or deletes the view.
"""
from __future__ import annotations

from copy import deepcopy
import json
import ntpath
import os
import posixpath
import re
import weakref

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:  # pragma: no cover
    from PySide2 import QtCore, QtGui, QtWidgets

from .designsystem import components as c, qss, rhythm, tokens as t
from .render_presenter import (
    ACTIVE_STATES, POLL_STATES, SHOW_THE_SETTINGS, FarmResponseError, RenderWorkspaceModel,
    decode_response, expected_frames, failure_text, forward_slashes, inspection_frame_text, job_presentation,
    perform_farm_call, prepared_summary, progress_text, read_failure, start_values, too_many_frames, verified_output_paths,
)


_ACTIVE_FARM_CALLS = set()
_FROM_SCENE = ("width", "height", "samples")


class _RenderButton(c.Button):
    """Keep full action labels readable in a narrow window at large host fonts."""

    def __init__(self, text, variant):
        self._action_text = text
        super().__init__(text, variant=variant)
        self.setMinimumWidth(0)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)

    def setText(self, text):
        self._action_text = str(text)
        self.setAccessibleName(self._action_text)
        self.fit_label()

    def fit_label(self):
        available = max(1, self.width() - 2 * t.SPACE_MD - 2 * t.STROKE_PX)
        metrics = QtGui.QFontMetrics(self.font())
        lines = [""]
        for word in self._action_text.split():
            candidate = (lines[-1] + " " + word).strip()
            if lines[-1] and metrics.horizontalAdvance(candidate) > available:
                lines.append(word)
            else:
                lines[-1] = candidate
        rendered = "\n".join(lines)
        if rendered != super().text():
            super().setText(rendered)
            self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_label()


def _breakable(text):
    """The same words, with invisible places where a long path may go on to the next line."""
    text = re.sub(r"([/\\_])", "\\1\u200b", str(text))
    return re.sub(r"[^\s\u200b]{25,}", lambda run: "\u200b".join(re.findall(".{1,8}", run.group())), text)


class _WrapLabel(QtWidgets.QLabel):
    """A label that a long path can't make wider than the window. Qt breaks lines only at spaces,
    so one long folder set the page's width, and the buttons were cut with it."""

    def __init__(self, text):
        super().__init__()
        self.setText(text)

    def setText(self, text):
        self._words = str(text)
        super().setText(_breakable(self._words))

    def text(self):
        return self._words


class FarmToolCall(QtCore.QThread):
    """One model-free request off the GUI thread, with neutral failure wording."""

    succeeded = QtCore.Signal(object)
    failed = QtCore.Signal(str)

    def __init__(self, tool_name, arguments, *, transport=None):
        super().__init__(None)
        self.tool_name = tool_name
        self.arguments = deepcopy(arguments)
        self._transport = transport

    def run(self):
        try:
            transport = self._transport
            if transport is None:
                from .tool_executor import try_mcp_tool_call
                transport = try_mcp_tool_call
            result = perform_farm_call(self.tool_name, self.arguments, transport)
        except Exception as exc:
            self.failed.emit(failure_text(exc))
        else:
            self.succeeded.emit(result)


def _retain_until_finished(worker):
    # A parent-owned QThread is unsafe when a panel can be destroyed mid-call.
    worker.setParent(None)
    keepers = _ACTIVE_FARM_CALLS
    keepers.add(worker)

    def release():
        keepers.discard(worker)
        worker.deleteLater()

    worker.finished.connect(release)


def _deliver(reference, envelope):
    dialog = reference()
    if dialog is not None:
        try:
            dialog._received.emit(envelope)
        except RuntimeError:
            pass  # The Qt dialog may already have been destroyed.


def _open_scene():
    """The scene file that is open in Houdini now, or "" where that can't be read."""
    from . import prompt_drive
    return prompt_drive._hip()


def _same_scene(one, other):
    one, other = forward_slashes(one), forward_slashes(other)
    if os.path.normcase(one) == os.path.normcase(other):
        return True
    try:
        return os.path.samefile(one, other)
    except (OSError, ValueError):
        return False


def _destination_for_scene(path):
    folder = posixpath.dirname(forward_slashes(path))
    return posixpath.join(folder, "renders", "synapse") if path else ""


class RenderWorkspaceDialog(QtWidgets.QDialog):
    _received = QtCore.Signal(object)
    job_changed = QtCore.Signal(dict)
    responded = QtCore.Signal(str)      # a request of this kind was answered, or failed

    def __init__(self, parent=None, *, transport_factory=None):
        super().__init__(parent)
        self.setWindowTitle("SYNAPSE · Render")
        self.setObjectName("DsRoot")
        self.setProperty("panel_popup", "render")
        self.setAttribute(QtCore.Qt.WA_StyledBackground, True)
        self.setModal(False)
        self.setMinimumSize(320, 320)
        self._host_scale = max(1.0, float(getattr(parent, "_chrome_scale", 1.0)))
        self._scale = self._host_scale
        self._model = RenderWorkspaceModel()
        self._transport_factory = transport_factory or FarmToolCall
        self._inflight = set()
        self._history_note = ""         # why the list of renders was not read, or ""
        self._profiles = {}
        self._capability_note = "Checking available render profiles…"
        self._inspection_note = "Checking the saved scene…"
        self._unsaved = True
        self._inspected_hip = None      # the scene file the last inspection read: "" for a scene never saved, None when it failed
        self._inspected_frames = ""     # and its frame range
        self._inspected_range = ()      # the same as first, last, step
        self._playhead = None           # and the frame it stands on
        self._starts = {}               # source node -> the scene's own size and samples there
        self._unknown = ()              # what the scene doesn't tell and nobody set: a final isn't prepared with it
        self._by_hand = set()           # of width, height and samples: what the artist set in this window
        self._start_note = ""
        self._scene_seen = None         # the open scene file this window last followed
        self._reading_scene = False     # another scene was opened and has not been read yet
        self._refused = None            # (title, why, render on screen) of a press that started nothing, until the artist acts
        self._opened_as = {}            # a plan's resolved scene path -> the path Houdini had open
        self._inspected_once = False
        self._updating_form = False
        self._opener = QtWidgets.QApplication.focusWidget()
        self._received.connect(self._on_response)
        self._build_ui()
        self._poll_timer = QtCore.QTimer(self)
        self._poll_timer.setInterval(1500)
        self._poll_timer.timeout.connect(self._poll)
        self._apply_scale()
        self.resize(round(520 * min(self._scale, 1.5)), round(680 * min(self._scale, 1.3)))
        self._refresh_state()

    def _label(self, text, role="body"):
        label = _WrapLabel(text)
        label.setProperty("role", role)
        c.apply_font_role(label, role, self._scale)
        label.setWordWrap(True)
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setMinimumWidth(0)
        return label

    def _button(self, text, name, callback, variant="secondary"):
        button = _RenderButton(text, variant=variant)
        button.setProperty("render_action", name)
        button.setAccessibleName(text)
        button.setAutoDefault(False)
        button.setDefault(False)
        button.clicked.connect(callback)
        return button

    def _field(self, label, widget, name, layout):
        widget.setObjectName("DsField")
        widget.setProperty("render_field", name)
        widget.setAccessibleName(label)
        widget.setMinimumWidth(0)
        widget.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        caption = self._label(label, "label")
        caption.setBuddy(widget)
        # Spanning rows constrain wrapped captions as well as their fields.
        # QFormLayout's LabelRole can keep an over-wide label at large fonts.
        layout.addRow(caption)
        layout.addRow(widget)
        return widget

    def _form_layout(self):
        layout = QtWidgets.QFormLayout()
        layout.setRowWrapPolicy(QtWidgets.QFormLayout.WrapAllRows)
        layout.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        return layout

    def _build_ui(self):
        outer = QtWidgets.QVBoxLayout(self)
        self._scroll = QtWidgets.QScrollArea()
        self._scroll.setObjectName("DsRenderScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self._scroll.setMinimumWidth(0)
        self._page = QtWidgets.QWidget()
        self._page.setObjectName("DsRenderPage")
        self._page.setProperty("rhythm_role", "stack")
        self._page.setMinimumWidth(0)
        self._scroll.setWidget(self._page)
        outer.addWidget(self._scroll, 1)
        body = QtWidgets.QVBoxLayout(self._page)
        body.addWidget(self._label("Render", "title"))
        self.scene_label = self._label("Save a scene to prepare a render.")
        self.scene_label.setAccessibleName("Saved scene")
        body.addWidget(self.scene_label)
        form = self._form_layout()
        self.source = self._field("Source", QtWidgets.QComboBox(), "RenderSource", form)
        self.source.setEditable(True)
        self.source.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.source.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.frames = self._field("Frames", QtWidgets.QLineEdit("1"), "RenderFrames", form)
        self.frames.setPlaceholderText("1001-1012 or 1001, 1005, 1010")
        self.destination = self._field("Destination", QtWidgets.QLineEdit(), "RenderDestination", form)
        self.profile = self._field("Render profile", QtWidgets.QComboBox(), "RenderProfile", form)
        self.profile.addItem("Checking available profiles…", "")
        self.profile.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        body.addLayout(form)
        self.profile_note = self._label("")
        body.addWidget(self.profile_note)
        self.recheck = self._button("Check scene again", "RenderInspect", self._check_again, "ghost")
        body.addWidget(self.recheck)

        self.settings_toggle = self._button("Settings", "RenderSettingsToggle", self._toggle_settings, "ghost")
        self.settings_toggle.setCheckable(True)
        body.addWidget(self.settings_toggle)
        self.settings_page = QtWidgets.QWidget()
        self.settings_page.setObjectName("DsRenderSettings")
        self.settings_page.setProperty("rhythm_role", "stack")
        settings = self._form_layout()
        self.purpose = self._field("Render for", QtWidgets.QComboBox(), "RenderPurpose", settings)
        self.purpose.addItem("Final · no stand-ins", "final")
        self.purpose.addItem("Preview · stand-ins allowed", "preview")
        self.time_limit = self._field("Stop after (minutes)", QtWidgets.QSpinBox(), "RenderTimeLimit", settings)
        self.time_limit.setRange(1, 24 * 60)
        self.time_limit.setValue(480)
        self.disk_limit = self._field("Stop at (GB on disk)", QtWidgets.QSpinBox(), "RenderDiskLimit", settings)
        self.disk_limit.setRange(1, 10_000)
        self.disk_limit.setValue(50)
        self.image_width = self._field("Width", QtWidgets.QSpinBox(), "RenderWidth", settings)
        self.image_height = self._field("Height", QtWidgets.QSpinBox(), "RenderHeight", settings)
        self.samples = self._field("Samples", QtWidgets.QSpinBox(), "RenderSamples", settings)
        for field in (self.image_width, self.image_height):
            field.setRange(1, 16384)
            field.setValue(256)
        self.samples.setRange(1, 4096)
        self.samples.setValue(8)
        self.zoom = self._field("Text size", QtWidgets.QComboBox(), "RenderTextSize", settings)
        for label, factor in (("Standard", 1.0), ("Larger", 1.25), ("Largest", 1.5)):
            self.zoom.addItem(label, factor)
        self.settings_page.setLayout(settings)
        self.settings_page.hide()
        body.addWidget(self.settings_page)
        self.setup_note = self._label(
            "This computer prepares the saved scene and renders through TOPs. HQueue needs a configured "
            "controller, shared storage and worker licenses before it becomes available.", "caption")
        settings.addRow(self.setup_note)

        self.status = self._label("")
        self.status.setObjectName("RenderStatus")
        self.status.setAccessibleName("Render status")
        body.addWidget(self.status)
        self.note = self._label("")
        body.addWidget(self.note)
        self.progress = c.ProgressBar()
        self.progress.setAccessibleName("Verified render frames")
        self.progress.setTextVisible(False)
        body.addWidget(self.progress)
        self.progress_label = self._label("")
        body.addWidget(self.progress_label)
        self.summary = self._label("")
        self.summary.setObjectName("RenderSummary")
        self.summary.setAccessibleName("Exact prepared render")
        body.addWidget(self.summary)
        self.primary = self._button("Prepare render", "RenderPrepare", self._primary_pressed, "primary")
        body.addWidget(self.primary)
        self.open_output = self._button("Open output", "RenderOpen", self._open_output, "primary")
        body.addWidget(self.open_output)
        actions = QtWidgets.QVBoxLayout()
        self.cancel = self._button("Cancel render", "RenderCancel", self._cancel, "secondary")
        self.new_render = self._button("New render", "RenderNew", self._new_render, "ghost")
        actions.addWidget(self.cancel)
        actions.addWidget(self.new_render)
        body.addLayout(actions)
        recent = self._form_layout()
        self.recent = self._field("Recent renders", QtWidgets.QComboBox(), "RenderRecent", recent)
        self.recent.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.recent.addItem("Choose a saved render…", "")
        body.addLayout(recent)
        self.details_toggle = self._button("Details", "RenderDetailsToggle", self._toggle_details, "ghost")
        self.details_toggle.setCheckable(True)
        body.addWidget(self.details_toggle)
        self.details = QtWidgets.QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setLineWrapMode(QtWidgets.QPlainTextEdit.WidgetWidth)
        self.details.setAccessibleName("Render record details")
        self.details.setMinimumWidth(0)
        self.details.hide()
        body.addWidget(self.details)
        self.copy_details = self._button("Copy details", "RenderCopyDetails", self._copy_details, "ghost")
        self.copy_details.hide()
        body.addWidget(self.copy_details)
        body.addStretch(1)
        footer = QtWidgets.QVBoxLayout()
        self.refresh_button = self._button("Refresh status", "RenderRefresh", self._refresh)
        self.close_button = self._button("Close", "RenderClose", self.close, "ghost")
        footer.addWidget(self.refresh_button)
        footer.addWidget(self.close_button)
        outer.addLayout(footer)

        for field in (self.frames, self.destination):
            field.textChanged.connect(self._form_changed)
        self.source.currentTextChanged.connect(self._form_changed)
        self.profile.currentIndexChanged.connect(self._form_changed)
        self.purpose.currentIndexChanged.connect(self._form_changed)
        for field in (self.image_width, self.image_height, self.samples, self.time_limit, self.disk_limit):
            field.valueChanged.connect(self._form_changed)
        self.zoom.currentIndexChanged.connect(self._zoom_changed)
        self.recent.currentIndexChanged.connect(self._select_recent)
        # Enter in an editable field never activates the preparation button.
        for field in (self.frames, self.destination, self.source.lineEdit()):
            field.returnPressed.connect(self._form_changed)
        rhythm.apply(self._page)

    def _apply_scale(self):
        qss.prepare_render_dialog(self, self._scale)
        for label in self.findChildren(QtWidgets.QLabel):
            c.apply_font_role(label, label.property("role") or "body", self._scale)
        for button in self.findChildren(_RenderButton):
            button.fit_label()
        self.details.setMaximumHeight(t.scaled(t.SIZE_BODY * 12, self._scale))

    def _zoom_changed(self):
        self._scale = self._host_scale * float(self.zoom.currentData() or 1.0)
        self._apply_scale()

    def _toggle_settings(self):
        self.settings_page.setVisible(self.settings_toggle.isChecked())

    def _toggle_details(self):
        visible = self.details_toggle.isChecked()
        self.details.setVisible(visible)
        self.copy_details.setVisible(visible)

    def _form_values(self):
        text = self.source.currentText().strip()
        selected = self.source.currentIndex()
        source = (self.source.currentData() if selected >= 0 and text == self.source.itemText(selected)
                  else text)
        return {"source_node": source or text,
                "frames": self.frames.text().strip(), "output_root": forward_slashes(self.destination.text().strip().strip('"')),
                "profile_id": self.profile.currentData() or "", "width": self.image_width.value(),
                "height": self.image_height.value(), "samples": self.samples.value(),
                "purpose": self.purpose.currentData(), "time_limit_minutes": self.time_limit.value(),
                "disk_limit_gb": self.disk_limit.value()}

    def _form_changed(self, *_):
        if self._updating_form:
            return
        self._refused = None
        before, now = self._model.form, self._form_values()
        self._by_hand |= {key for key in _FROM_SCENE if now[key] != before[key]}
        self._model.edit(now)
        self._start_from_scene()
        self._refresh_state()

    def _start_from_scene(self):
        """What nobody set by hand follows the scene: its own size and samples for a final, small for a preview."""
        if self._model.job:
            return
        form = self._model.form
        values, notes, missing = start_values(self._starts.get(form["source_node"]), form)
        values = {key: value for key, value in values.items() if key not in self._by_hand}
        self._unknown = tuple(what for what, fields in (("size", {"width", "height"}), ("number of samples", {"samples"}))
                              if what in missing and not fields <= self._by_hand)
        if self._unknown:
            notes.append("The scene's own %s can't be read, so set %s here." % (
                " and ".join(self._unknown), "them" if len(self._unknown) > 1 else "it"))
        self._start_note = " ".join(notes)
        if values:
            self._model.edit(values)
            self._write_form()

    def _write_form(self):
        self._updating_form = True
        try:
            form = self._model.form
            source_index = self.source.findData(form["source_node"])
            if source_index < 0 and form["source_node"]:
                self.source.addItem(form["source_node"], form["source_node"])
                source_index = self.source.count() - 1
            self.source.setCurrentIndex(source_index)
            self.frames.setText(str(form["frames"]))
            self.destination.setText(str(form["output_root"]))
            self.profile.setCurrentIndex(self.profile.findData(form["profile_id"]))
            self.purpose.setCurrentIndex(max(0, self.purpose.findData(form["purpose"])))
            for field, key in ((self.image_width, "width"), (self.image_height, "height"), (self.samples, "samples"),
                               (self.time_limit, "time_limit_minutes"), (self.disk_limit, "disk_limit_gb")):
                value = form.get(key)
                if isinstance(value, int) and not isinstance(value, bool):
                    field.setValue(value)
        finally:
            self._updating_form = False

    def _call(self, kind, tool, arguments, *, open_after=False):
        if kind in self._inflight:
            return False
        self._inflight.add(kind)
        context = {"kind": kind, "request_id": arguments.get("request_id"), "open_after": open_after,
                   "form_revision": self._model.form_revision, "scene": _open_scene()}
        reference = weakref.ref(self)
        try:
            worker = self._transport_factory(tool, deepcopy(arguments))
            worker.succeeded.connect(lambda data, ctx=context: _deliver(reference, (ctx, True, data)))
            worker.failed.connect(lambda error, ctx=context: _deliver(reference, (ctx, False, error)))
            _retain_until_finished(worker)
            worker.start()
        except Exception as exc:
            if "worker" in locals() and worker in _ACTIVE_FARM_CALLS:
                try:
                    if not worker.isRunning():
                        _ACTIVE_FARM_CALLS.discard(worker)
                        worker.deleteLater()
                except (AttributeError, RuntimeError):
                    pass
            self._on_response((context, False, str(exc)))
            return False
        return True

    def _inspect(self, *, force=False):
        if force and self._model.pending:
            return
        self._call("inspect", "synapse_farm_inspect", {})

    def _follow_scene(self):
        """After File > Open the form is about the scene that is open now. True when that changed what a
        button would do. A render that is under way stays on screen; one that is prepared or has ended
        stays in the list of saved renders."""
        hip = _open_scene()
        if not hip or hip == self._scene_seen:
            return False
        first, self._scene_seen = self._scene_seen is None, hip
        model = self._model
        shown = (model.job.get("plan") or {}).get("source_hip") if model.job else model.form["source_hip"]
        if shown and self._is_open(shown, hip) or first and not shown:
            return False
        if model.pending or model.job and model.job.get("state") in POLL_STATES:
            self._refresh_state()
            return False
        if model.job:
            model.new_render()
            self._update_recent()
        model.observation_note = ""
        self._refused = None
        self._reading_scene = self._unsaved = True
        self._by_hand = set()
        self._inspect(force=True)
        self._refresh_state()
        return True

    def _is_open(self, source, hip=None):
        """Whether ``source`` is the scene open in Houdini. True when that can't be read."""
        hip = _open_scene() if hip is None else hip
        return not hip or not source or self._opened_as.get(source) == hip or _same_scene(source, hip)

    def _check_again(self):
        self._refused = None
        self._inspect(force=True)
        self._refresh_state()

    def _refuse(self, title, why):
        """Say why a press started nothing. It stays until the artist acts, the scene changes or another
        render is on screen; the service's answers don't take it away."""
        self._refused = (title, why, (self._model.job or {}).get("request_id"))
        self._refresh_state()

    def _refresh(self):
        self._follow_scene()
        self._call("capabilities", "synapse_farm_capabilities", {})
        self._call("jobs", "synapse_farm_jobs", {"limit": 20})
        if self._model.job and not self._model.pending:
            if self._model.job.get("state") in ("prepared", "complete"):
                self._model.observation_note = "Checking the saved render status…"
                self._refresh_state()
            self._call("job", "synapse_farm_job", {"request_id": self._model.job["request_id"]})
        elif not self._model.job:
            self._inspect()

    def _poll(self):
        if self.isVisible():
            self._follow_scene()
        if self.isVisible() and self._model.job and not self._model.pending:
            presentation = job_presentation(self._model.job, observation_note=self._model.observation_note)
            if presentation["poll"]:
                self._call("job", "synapse_farm_job", {"request_id": self._model.job["request_id"]})

    def refresh(self):
        """Read capabilities, history and the current source/job; never execute."""
        self._refresh()

    @QtCore.Slot(object)
    def _on_response(self, envelope):
        self._take_response(envelope)
        self.responded.emit(envelope[0]["kind"])

    def _take_response(self, envelope):
        context, succeeded, response = envelope
        kind = context["kind"]
        self._inflight.discard(kind)
        if kind == "job" and self._model.pending:
            # A read begun before Prepare/Submit/Cancel cannot acknowledge it.
            # Wait for that exact mutation reply (or its uncertainty record).
            return
        if not succeeded:
            self._handle_failure(kind, response, context)
            return
        try:
            data = decode_response(response)
            if kind == "inspect":
                self._apply_inspection(data, context)
            elif kind == "capabilities":
                self._apply_capabilities(data)
            elif kind == "jobs":
                jobs = data.get("jobs")
                if not isinstance(jobs, list):
                    raise FarmResponseError("The service did not return readable render history.")
                for job in jobs:
                    if isinstance(job, dict) and isinstance(job.get("request_id"), str):
                        previous = self._model.jobs.get(job["request_id"], {})
                        if (not isinstance(previous.get("revision"), int) or
                                isinstance(job.get("revision"), int) and job["revision"] >= previous["revision"]):
                            self._model.jobs[job["request_id"]] = deepcopy(job)
                self._history_note = ""
                self._update_recent()
            else:
                sent = self._model.form["source_hip"] if kind == "prepare" else ""
                accepted = self._model.receive_job(data, request_id=context.get("request_id"))
                if sent and context["form_revision"] == self._model.form_revision:
                    self._opened_as[str((data.get("plan") or {}).get("source_hip") or "")] = sent
                if accepted:
                    self._write_form()
                    self.job_changed.emit(deepcopy(data))
                    if context.get("open_after"):
                        self._open_verified_record(data)
                self._update_recent()
        except Exception as exc:
            self._handle_failure(kind, str(exc), context)
            return
        self._refresh_state()

    def _handle_failure(self, kind, error, context):
        message, refused = read_failure(error)
        if kind == "capabilities":
            self._profiles = {}
            self._capability_note = message
        elif kind == "inspect":
            self._inspection_note, self._inspected_hip = message, None
            if not self._inspected_once:
                self._unsaved = True
        elif kind == "jobs":
            self._history_note = message
            self.recent.setToolTip("Saved history is unavailable: " + message)
        elif kind == "job" and not self._model.job:
            pass                                    # a late check of a render that is no longer shown
        elif not context.get("request_id") or not self._model.job or context["request_id"] == self._model.job.get("request_id"):
            if kind == "prepare" and refused:
                self._model.prepare_refused(message)
            else:
                self._model.transport_failed(kind, message)
        self._update_recent()
        self._refresh_state()

    def _apply_inspection(self, data, context):
        if data.get("status") not in ("ready", "needs_attention") or "source_hip" not in data:
            raise FarmResponseError("The service did not return a readable scene inspection.")
        self._inspection_note = str(data.get("note") or "")
        self._unsaved = data.get("unsaved") is not False
        self._inspected_hip = str(data.get("source_hip") or "")
        self._inspected_frames = inspection_frame_text(data.get("frames"))
        ends = data.get("frames")
        self._inspected_range = tuple(ends) if isinstance(ends, list) and len(ends) == 3 and all(type(n) is int for n in ends) else ()
        self._playhead = data.get("frame") if type(data.get("frame")) is int else None
        nodes = data.get("source_nodes") or []
        if not isinstance(nodes, list):
            raise FarmResponseError("The service did not return readable render sources.")
        self._starts = {node["path"]: node.get("settings") for node in nodes if isinstance(node, dict) and isinstance(node.get("path"), str)}
        selected_source = self._model.form["source_node"]
        self._updating_form = True
        try:
            self.source.clear()
            for node in nodes:
                if isinstance(node, dict) and isinstance(node.get("path"), str):
                    self.source.addItem(str(node.get("label") or node["path"]), node["path"])
        finally:
            self._updating_form = False
        if context["scene"] != _open_scene():
            # Another scene was opened while this answer was on its way: it may be about the one before.
            self._reading_scene = self._unsaved = True
            self._inspect(force=True)
            return
        if not self._model.job and (self._reading_scene or context["form_revision"] == self._model.form_revision):
            previous_hip = self._model.form["source_hip"]
            hip = str(data.get("source_hip") or "")
            values = {"source_hip": hip, "source_node": str(data.get("source_node") or "")}
            if not self._inspected_once or self._reading_scene:
                values["frames"] = inspection_frame_text(data.get("frames")) or "1"
            if not self._model.form["output_root"] or self._model.form["output_root"] == _destination_for_scene(previous_hip):
                values["output_root"] = forward_slashes(data.get("output_root") or _destination_for_scene(hip))
            self._model.edit(values)
        elif selected_source and self.source.findData(selected_source) < 0:
            self.source.addItem(selected_source, selected_source)
        self._reading_scene = False
        self._inspected_once = True
        self._start_from_scene()
        self._write_form()

    def _apply_capabilities(self, data):
        profiles = data.get("profiles")
        if not isinstance(profiles, list):
            raise FarmResponseError("The service did not return readable render profiles.")
        self._profiles = {profile["id"]: deepcopy(profile) for profile in profiles
                          if isinstance(profile, dict) and isinstance(profile.get("id"), str)}
        self._capability_note = ""
        if "hqueue" not in self._profiles:
            self._profiles["hqueue"] = {"id": "hqueue", "label": "HQueue", "available": False,
                                        "reason": "HQueue is not configured by this service."}
        selected = self._model.form["profile_id"]
        self._updating_form = True
        try:
            self.profile.clear()
            for key in sorted(self._profiles, key=lambda value: (value != "local", value)):
                profile = self._profiles[key]
                label = "This computer" if key == "local" else str(profile.get("label") or key)
                if profile.get("available") is not True:
                    label += " · unavailable"
                self.profile.addItem(label, key)
            self.profile.setCurrentIndex(self.profile.findData(selected))
        finally:
            self._updating_form = False

    def _primary_pressed(self):
        """The button: another scene opened since it was drawn means a look first, not a render."""
        if self._follow_scene():
            self._refuse("Another scene was opened",
                         "Nothing was started. Check the scene and the settings, then press the button again.")
        elif self._unknown and not self._model.job:
            self._refuse("Not prepared", "The scene's own %s can't be read, and a final isn't started with a guess. "
                         "Set it under Settings, or %s, then press Check scene again." % (" and ".join(self._unknown), SHOW_THE_SETTINGS))
        elif not self._model.job and too_many_frames(self._model.form["frames"]):
            self._refuse("Not prepared", too_many_frames(self._model.form["frames"]))
        else:
            self._primary_action()

    def _primary_action(self):
        self._refused = None
        try:
            profile = self._profiles.get(self._model.form["profile_id"], {})
            if profile.get("available") is not True:
                raise ValueError(str(profile.get("reason") or "An available render profile is required."))
            if self._model.can_submit or self._model.can_continue:
                payload = self._model.begin_submit()
                self._call("submit", "synapse_farm_submit", payload)
            else:
                if self._unsaved:
                    raise ValueError("A saved scene and an available render profile are required.")
                if not self._is_open(self._model.form["source_hip"]):
                    self._refuse("Not prepared", "%s is not the scene that is open now. Press %s to read the open scene." % (
                        posixpath.basename(forward_slashes(self._model.form["source_hip"])),
                        "New render" if self._model.job else "Check scene again"))
                    return
                payload = self._model.begin_prepare()
                self._call("prepare", "synapse_farm_prepare", payload)
        except (ValueError, FarmResponseError) as exc:
            self._model.observation_note = str(exc)
        self._refresh_state()

    def _cancel(self):
        try:
            self._call("cancel", "synapse_farm_cancel", self._model.begin_cancel())
        except ValueError as exc:
            self._model.observation_note = str(exc)
        self._refresh_state()

    def _new_render(self):
        try:
            self._model.new_render()
        except ValueError:
            return
        self._refused = None
        self._by_hand = set()                       # the next render doesn't take over this one's
        self._start_from_scene()
        self._write_form()
        self._update_recent()
        self._inspect(force=True)
        self._refresh_state()

    def _update_recent(self):
        selected = self._model.job.get("request_id") if self._model.job else ""
        self.recent.blockSignals(True)
        try:
            self.recent.clear()
            self.recent.addItem("Choose a saved render…", "")
            records = list(self._model.jobs.values())
            records.sort(key=lambda job: str(job.get("updated_at") or ""), reverse=True)
            for job in records[:20]:
                plan = job.get("plan") or {}
                if not isinstance(plan, dict):
                    plan = {}
                name = ntpath.basename(str(plan.get("source_hip") or "Render"))
                self.recent.addItem("%s · %s" % (name, str(job.get("state") or "unknown").replace("_", " ")), job["request_id"])
            self.recent.setCurrentIndex(max(0, self.recent.findData(selected)))
        finally:
            self.recent.blockSignals(False)

    def _select_recent(self):
        request_id = self.recent.currentData()
        if not request_id or self._model.pending:
            return
        try:
            self._model.select_job(request_id)
        except (ValueError, KeyError):
            return
        self._refused = None
        self._model.observation_note = "Checking the saved render status…"
        self._write_form()
        self._refresh_state()
        self._call("job", "synapse_farm_job", {"request_id": request_id})

    def _refresh_state(self):
        model = self._model
        job = model.job
        presentation = job_presentation(job, observation_note=model.observation_note)
        state = job.get("state") if job else None
        profile = self._profiles.get(model.form["profile_id"], {})
        limits = profile.get("limits") or {}
        limit_keys = ("max_frames", "max_width", "max_height", "max_samples")
        setup = "HQueue needs a configured controller, shared storage and worker licenses before it becomes available."
        if isinstance(limits, dict) and all(type(limits.get(key)) is int and limits[key] > 0 for key in limit_keys):
            setup = ("This profile allows up to %s frames, %s × %s pixels and %s samples. " %
                     tuple(limits[key] for key in limit_keys)) + setup
        elif profile.get("reason"):
            setup = str(profile["reason"]) + "\n" + setup
        self.setup_note.setText(setup)
        self.scene_label.setText("Reading the scene that is open now…" if self._reading_scene and not job else "Saved scene: " + str(model.form["source_hip"]) if model.form["source_hip"] else "Save a scene to prepare a render.")
        self.profile_note.setText(str(profile.get("reason") or self._capability_note or "This profile is unavailable.")
                                  if profile.get("available") is not True else "")
        self.status.setText(presentation["title"])
        self.note.setText(presentation["note"] or (" ".join(p for p in (self._inspection_note, self._start_note) if p) if not job else ""))
        can_prepare = not model.pending and (not job or state == "prepared" and not model.can_submit and not model.observation_note)
        can_prepare = (can_prepare and not self._unsaved and profile.get("available") is True and
                       all(str(model.form.get(key) or "").strip() for key in ("source_hip", "source_node", "frames", "output_root")))
        if model.can_submit:
            total = len(expected_frames(job))
            source = (job.get("plan") or {}).get("source_hip")
            self.primary.setText("Render %d frame%s%s" % (
                total, "" if total == 1 else "s",
                "" if self._is_open(source) else " of " + ntpath.basename(str(source))))
        elif model.can_continue:
            left = len(expected_frames(job)) - len(job.get("verified_frames") or [])
            self.primary.setText("Render the %s" % ("missing frame" if left == 1 else "%d missing frames" % left))
        else:
            self.primary.setText("Prepare render")
            if job and state == "prepared" and not model.pending and not model.observation_note:
                self.status.setText("Settings changed. Prepare this render again.")
        if self._refused and self._refused[2] == (job or {}).get("request_id"):
            self.status.setText(self._refused[0])
            self.note.setText(self._refused[1])
        self.primary.setEnabled(bool((model.can_submit or model.can_continue) and profile.get("available") is True or can_prepare))
        self.primary.setVisible(state != "complete")
        self.open_output.setVisible(state == "complete")
        self.open_output.setEnabled(presentation["can_open"] and not model.pending)
        self.cancel.setVisible(bool(job) and state not in ("complete", "incomplete", "failed", "cancelled"))
        self.cancel.setEnabled(presentation["can_cancel"] and not model.pending)
        self.new_render.setVisible(bool(job))
        self.new_render.setEnabled(not model.pending)
        self.recent.setEnabled(not model.pending)
        self.refresh_button.setEnabled(not model.pending)
        self.recheck.setEnabled(not model.pending and not job)
        locked = bool(model.pending or job and state != "prepared")
        for field in (self.source, self.frames, self.destination, self.profile, self.purpose, self.time_limit, self.disk_limit,
                      self.image_width, self.image_height, self.samples):
            field.setEnabled(not locked)
        count, total = presentation["verified"], presentation["total"]
        show_progress = bool(job) and state != "prepared"
        self.progress.setVisible(show_progress)
        self.progress_label.setVisible(show_progress)
        under_way = progress_text(job)
        if under_way:
            count = job["metadata"]["progress"]["written"]
        if count is not None and total and (under_way or state not in POLL_STATES):
            self.progress.setRange(0, total)
            self.progress.setValue(count)
            self.progress_label.setText(under_way or "%d of %d frames verified" % (count, total))
            self.progress.setAccessibleDescription(self.progress_label.text())
        else:
            self.progress.setRange(0, 1 if t.reduced_motion() or state not in ACTIVE_STATES else 0)
            self.progress.setValue(0)
            self.progress_label.setText("The frame count is not available yet.")
        # Right beside the button: which scene it is about, also while nothing is prepared.
        source = (job.get("plan") or {}).get("source_hip") if job else "" if self._reading_scene else model.form["source_hip"]
        lines = []
        if source:
            lines.append("Scene: %s%s" % (ntpath.basename(str(source)),
                                          "" if self._is_open(source) else " (another scene is open now)"))
        if job and expected_frames(job):
            lines.append(prepared_summary(job))
        self.summary.setText("\n".join(lines))
        self.summary.setVisible(bool(lines))
        self.details.setPlainText(json.dumps(job or {"form": model.form, "profiles": self._profiles}, indent=2, ensure_ascii=False, sort_keys=True))

    def _open_output(self):
        if verified_output_paths(self._model.job):
            self._call("job", "synapse_farm_job", {"request_id": self._model.job["request_id"]}, open_after=True)

    def _open_verified_record(self, job):
        paths = verified_output_paths(job)
        if not paths:
            self._model.observation_note = "Verified output is unavailable for this record."
            return
        if not QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(paths[0])):
            self._model.observation_note = "No application accepted this image. Copy its verified path from Details."

    def _copy_details(self):
        QtWidgets.QApplication.clipboard().setText(self.details.toPlainText())

    def showEvent(self, event):
        super().showEvent(event)
        self._poll_timer.start()
        self._refresh()

    def hideEvent(self, event):
        self._poll_timer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._poll_timer.stop()
        # Keep the model and outstanding requests. Closing never cancels work.
        super().closeEvent(event)
        try:
            if self._opener is not None:
                self._opener.setFocus()
        except RuntimeError:
            pass
