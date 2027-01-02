"""A render on Windows paths, through the public flow, on any OS.

Real: the panel chat, the Render window, FarmToolCall, the panel's MCP client, the MCP
server, the handlers, the expansion guard and FarmService. Stood in: the loopback socket,
the scene inspection, the render backend, and Windows paths (WinPath).

WinPath patches the ``Path`` name in farm.models and farm.service with a PureWindowsPath
whose files live under tmp_path. It may not fit a repair that keys on os.name or os.sep
(both stay POSIX here), or that reads a render's files through another module or name.
"""
import json
import re
from pathlib import Path, PureWindowsPath

import pytest

from test_panel_faces import _HAVE_QT
from test_prompt_panel import panel  # noqa: F401 -- the real panel fixture

if not _HAVE_QT:
    pytestmark = pytest.mark.skip(reason="PySide unavailable")

from synapse.server.expansion_guard import check_command  # noqa: E402

DRIVE, SHARE = "C:/shots/scene.hiplc", "//server/share/shots/scene.hiplc"


class Rig:
    """One PC: the open scene, what the panel sent, and what reached the render backend."""

    def __init__(self, root):
        self.root, self.drives, self.scene, self.lose = root, {}, "", False
        self.sent, self.prepared = [], []          # tool calls; plans the backend was given

    def local(self, path):
        """Where a Windows path's file really is."""
        drive = self.drives.get(path.drive, path.drive)
        return self.root.joinpath("disk", re.sub(r"\W+", "_", drive).strip("_"), *path.parts[1:])

    def open_scene(self, scene):
        self.scene = scene
        if scene:
            path = PureWindowsPath(scene)
            # A path with no drive is a real POSIX one.
            real = self.local(path) if path.drive else Path(scene)
            real.parent.mkdir(parents=True, exist_ok=True)
            real.write_bytes(b"saved scene")

    def inspection(self):
        return {"status": "ready" if self.scene else "needs_attention", "source_hip": self.scene,
                "unsaved": False, "source_node": "/stage/OUT", "source_nodes": [{"path": "/stage/OUT", "settings": {"width": 1280, "height": 720, "samples": {"local": 32}}}],
                "frames": [1001, 1003, 1], "note": "" if self.scene else "Save the scene before preparing this render."}

    # the render backend
    def capabilities(self):
        return {"available": True, "profiles": [{"id": "local", "available": True}]}

    def prepare(self, plan, job_dir):
        self.prepared.append(plan)
        return {"state": "prepared", "note": "Ready."}

    def submit(self, plan, job_dir, record):
        return {"state": "rendering"}

    def poll(self, plan, job_dir, record):
        return {"state": record["state"]}

    def calls(self, kind):
        return [a for t, a in self.sent if t == "synapse_farm_" + kind]


def win_path(rig):
    class WinPath(PureWindowsPath):
        def resolve(self, strict=False):
            # Windows resolves a mapped drive to its share.
            unc = rig.drives.get(self.drive)
            return type(self)(unc, *self.parts[1:]) if unc else self

        def is_symlink(self):
            return False

        def is_file(self):
            return rig.local(self).is_file()

        def open(self, *args, **kwargs):
            return rig.local(self).open(*args, **kwargs)

        def stat(self):
            return rig.local(self).stat()

        def mkdir(self, *args, **kwargs):
            rig.local(self).mkdir(*args, **kwargs)

    return lambda *parts: (WinPath if PureWindowsPath(*parts).drive else Path)(*parts)


@pytest.fixture
def rig(panel, monkeypatch, tmp_path):
    from synapse.farm import models, service
    from synapse.mcp.server import MCPServer
    from synapse.panel import prompt_drive, render_workspace, tool_executor
    from synapse.server import handlers_farm

    pc = Rig(tmp_path)
    for module in (models, service):
        monkeypatch.setattr(module, "Path", win_path(pc))
    monkeypatch.setattr(handlers_farm, "_inspect_saved_source", pc.inspection)
    monkeypatch.setattr(handlers_farm, "_backend", lambda: pc)
    monkeypatch.setattr(handlers_farm, "_services", {})
    monkeypatch.setenv("SYNAPSE_RENDER_HOME", str(tmp_path / "journal"))
    monkeypatch.setenv("SYNAPSE_RESILIENCE", "0")
    monkeypatch.delenv("SYNAPSE_DEPLOY_MODE", raising=False)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: pc.scene)

    server, client = MCPServer(), tool_executor._MCPLocalClient()

    def post(body, headers=None, timeout=35.0):
        params = body.get("params", {})
        if body["method"] == "tools/call":
            pc.sent.append((params["name"], params["arguments"]))
        reply, out = server.handle_request(json.dumps(body).encode(), (headers or {}).get("Mcp-Session-Id"))
        client._session_id = out.get("Mcp-Session-Id") or client._session_id
        if pc.lose and params.get("name") == "synapse_farm_prepare":
            raise tool_executor.MCPOutcomeUnknown("The tool reply was lost. It may STILL be running.")
        return json.loads(reply)

    client._post = post
    client._detect_port = lambda: 1
    monkeypatch.setattr(tool_executor, "_mcp_client", client)

    class Now(render_workspace.FarmToolCall):
        def start(self):            # the real call and error handling, on this thread
            self.run()
            self.finished.emit()

    pc.client = client
    pc.window = panel._render_workspace_dialog = render_workspace.RenderWorkspaceDialog(panel, transport_factory=Now)
    pc.panel = panel
    pc.open_scene(DRIVE)
    return pc


# -- the artist's two ways in -------------------------------------------------

def chat(rig):
    """"render this", "yes"; returns what the chat said from then on."""
    start = len(rig.panel.said)
    rig.panel._send("render this")
    rig.panel._send("yes")
    return rig.panel.said[start:]


def press(rig):
    """The Render window's Prepare button, after New render if one is showing."""
    window = rig.window
    if window._model.job:
        window.new_render.click()
    else:
        window.refresh()
    window.primary.click()


def passed(rig, count, folder=None):
    """The backend got ``count`` prepares, so every one passed the guard and the service."""
    assert len(rig.prepared) == count, (rig.panel.said[-2:], rig.window.note.text())
    assert rig.window._model.can_submit
    assert not any("\\" in a["output_root"] for a in rig.calls("prepare"))
    if folder:
        assert PureWindowsPath(rig.prepared[-1]["output_root"]) == PureWindowsPath(folder)


SCENES = {
    "drive": (DRIVE, {}, "C:/shots/renders/synapse"),
    "mapped": ("Z:/shots/scene.hiplc", {"Z:": r"\\nas\jobs"}, "//nas/jobs/shots/renders/synapse"),
    "unc": (SHARE, {}, "//server/share/shots/renders/synapse"),
    "spaces": ("D:/My Jobs/shot 010/the scene.hiplc", {}, "D:/My Jobs/shot 010/renders/synapse"),
}


@pytest.mark.parametrize("name", SCENES)
@pytest.mark.parametrize("way", [chat, press])
def test_three_renders_in_a_row_are_prepared(rig, name, way):
    scene, drives, folder = SCENES[name]
    rig.drives.update(drives)
    rig.open_scene(scene)
    for count in (1, 2, 3):
        way(rig)
        passed(rig, count, folder)
    if way is chat:
        assert "Start rendering?" in rig.panel.said[-1]
        rig.panel._send("yes")
        assert len(rig.calls("submit")) == 1


@pytest.mark.parametrize("second", [chat, press])
def test_new_render_after_a_typed_folder_still_prepares(rig, second):
    """The saved plan's folder comes back with backslashes and New render keeps it."""
    rig.window.refresh()
    rig.window.destination.setText("C:/out")
    rig.window.primary.click()
    passed(rig, 1, "C:/out")
    second(rig)
    passed(rig, 2, "C:/out")


def test_an_older_render_from_recent_can_be_prepared_again(rig):
    for count, folder in ((1, "C:/first"), (2, "C:/second")):
        if rig.window._model.job:
            rig.window.new_render.click()
        else:
            rig.window.refresh()
        rig.window.destination.setText(folder)
        rig.window.primary.click()
        passed(rig, count, folder)
    older = next(i for i, p in enumerate(rig.prepared) if p["output_root"].endswith("first"))
    rig.window.recent.setCurrentIndex(rig.window.recent.findData(rig.prepared[older]["request_id"]))
    assert rig.window._model.job["request_id"] == rig.prepared[older]["request_id"]
    rig.window.samples.setValue(16)          # an edited old plan is prepared, not started
    rig.window.primary.click()
    if len(rig.prepared) == 2:               # a repair may want New render first
        press(rig)
    passed(rig, 3, "C:/first")


# -- another scene is opened while the Render window is there -----------------

OTHER = "C:/other/shotB.hiplc"


def test_an_open_window_follows_file_open(rig):
    window = rig.window
    window.show()
    assert "scene.hiplc" in window.scene_label.text()
    rig.open_scene(OTHER)
    window._poll()
    assert "shotB.hiplc" in window.scene_label.text() and window.summary.text() == "Scene: shotB.hiplc"
    assert window.destination.text() == "C:/other/renders/synapse"
    window.primary.click()
    assert [p["source_hip"] for p in rig.prepared] == [OTHER]
    window.hide()


def test_a_press_before_the_window_noticed_prepares_nothing(rig):
    rig.window.refresh()
    rig.open_scene(OTHER)
    rig.window.primary.click()
    assert not rig.prepared and "shotB.hiplc" in rig.window.scene_label.text()
    assert rig.window.status.text() == "Another scene was opened" and "Nothing was started" in rig.window.note.text()
    rig.window.primary.click()
    assert [p["source_hip"] for p in rig.prepared] == [OTHER]


@pytest.mark.parametrize("reopened", [True, False])
def test_a_render_prepared_in_the_scene_before_is_not_started_by_the_button(rig, reopened):
    press(rig)
    assert rig.window._model.can_submit and rig.window.primary.text().split() == ["Render", "3", "frames"]
    before = rig.window._model.job["request_id"]
    rig.open_scene(OTHER)
    if reopened:
        rig.window.refresh()
        rig.window.show()
    else:
        rig.window.primary.click()
    assert not rig.calls("submit") and rig.window._model.job is None
    assert "shotB.hiplc" in rig.window.scene_label.text()
    # Picked on purpose, it can be started, and the window says which scene it is.
    rig.window.recent.setCurrentIndex(rig.window.recent.findData(before))
    assert "of scene.hiplc" in " ".join(rig.window.primary.text().split())
    assert rig.window.summary.text().startswith("Scene: scene.hiplc (another scene is open now)")
    rig.window.primary.click()
    assert [a["request_id"] for a in rig.calls("submit")] == [before]
    rig.window.hide()


def test_a_running_render_stays_on_screen_when_another_scene_is_opened(rig):
    press(rig)
    rig.window.primary.click()
    job = rig.window._model.job
    assert job["state"] == "rendering"
    rig.open_scene(OTHER)
    rig.window.refresh()
    assert rig.window._model.job["request_id"] == job["request_id"]
    assert "another scene is open" in rig.window.summary.text()


def test_an_old_render_is_not_prepared_again_from_another_scene(rig):
    press(rig)
    before = rig.window._model.job["request_id"]
    rig.open_scene(OTHER)
    rig.window.refresh()
    rig.window.recent.setCurrentIndex(rig.window.recent.findData(before))
    rig.window.samples.setValue(16)
    rig.window.primary.click()
    assert len(rig.prepared) == 1
    assert "scene.hiplc is not the scene that is open now. Press New render" in rig.window.note.text()
    window = rig.window
    window.show()
    for _ in range(3):                          # it stays through the timer and a status answer
        window._poll()
        window._call("job", "synapse_farm_job", {"request_id": before})
        assert window.status.text() == "Not prepared" and "scene.hiplc is not" in window.note.text()
    window.samples.setValue(17)
    assert "is not the scene" not in window.note.text()
    window.primary.click()
    window.new_render.click()
    assert "is not the scene" not in window.note.text() and window.status.text() != "Not prepared"
    window.hide()


def test_a_mapped_drive_is_the_same_scene(rig):
    rig.drives["Z:"] = r"\\nas\jobs"
    rig.open_scene("Z:/shots/scene.hiplc")
    press(rig)
    rig.window.refresh()
    assert rig.window._model.can_submit and "another scene" not in rig.window.summary.text()
    rig.window.samples.setValue(16)
    rig.window.primary.click()
    assert len(rig.prepared) == 2


def test_an_answer_about_the_scene_before_is_asked_again(rig):
    window = rig.window
    window.refresh()
    context = {"kind": "inspect", "request_id": None, "open_after": False,
               "form_revision": window._model.form_revision, "scene": DRIVE}
    late = rig.inspection()
    rig.open_scene(OTHER)
    window._on_response((context, True, late))
    assert window._model.form["source_hip"] == OTHER


# -- refusals -----------------------------------------------------------------

BAD = "C:/shots/a`b/scene.hiplc"            # a folder the guard must refuse
TECHNICAL = ("failed:", "{", "}", "Next:")
NOT_PREPARED = re.compile(r"(not|n't)\b[^.]*prepar|prepar\w*[^.]*(not\b|n't)|refused", re.I)


def plain(text):
    assert NOT_PREPARED.search(text), text
    assert not [mark for mark in TECHNICAL if mark in text], text


def no_render_left(rig):
    window = rig.window
    assert window._model.job is None or window._model.job.get("state") not in ("preparing", "status_unavailable")
    assert not window._model.jobs and window.recent.count() == 1
    window.show()
    window._poll()
    render = getattr(rig.panel, "_prompt_render", None)
    assert not rig.calls("job") and not (render and render._timer.isActive())
    window.hide()


def test_the_chat_says_why_a_prepare_was_refused_and_can_be_asked_again(rig):
    rig.open_scene(BAD)
    said = chat(rig)
    assert not rig.prepared and len(rig.calls("prepare")) == 1
    plain("\n".join(said[said.index("Checking the saved scene.") + 1:]))
    no_render_left(rig)
    rig.open_scene(DRIVE)
    rig.window.destination.setText("C:/out")
    chat(rig)
    passed(rig, 1, "C:/out")


def test_the_window_says_why_a_prepare_was_refused_and_can_be_pressed_again(rig):
    rig.open_scene(BAD)
    press(rig)
    assert not rig.prepared and len(rig.calls("prepare")) == 1
    plain(rig.window.status.text() + "\n" + rig.window.note.text())
    no_render_left(rig)
    assert rig.window.primary.isEnabled()
    rig.window.destination.setText("C:/out")
    rig.open_scene(DRIVE)
    rig.window.recheck.click()
    rig.window.primary.click()
    passed(rig, 1, "C:/out")


@pytest.mark.parametrize("way", [chat, press])
def test_a_lost_answer_is_not_called_a_refusal(rig, way):
    rig.window.refresh()
    rig.window.destination.setText("C:/out")
    rig.lose = True
    way(rig)
    assert len(rig.prepared) == 1
    words = "\n".join(rig.panel.said + [rig.window.status.text(), rig.window.note.text()])
    assert not re.search(r"not prepared|refused|No command was sent|No render was", words, re.I), words
    assert rig.window._model.job and rig.window._model.job["request_id"] == rig.prepared[0]["request_id"]


@pytest.mark.parametrize("way", [chat, press])
def test_an_unsaved_scene_is_refused_plainly_and_nothing_is_sent(rig, way):
    rig.open_scene("")
    way(rig)
    words = rig.panel.said[-1] if way is chat else rig.window.status.text() + "\n" + rig.window.note.text()
    assert "Save" in words and not [mark for mark in TECHNICAL if mark in words]
    assert not rig.calls("prepare") and not rig.calls("submit")


# -- the guard is as strict as before -----------------------------------------

@pytest.mark.parametrize("field,value", [
    ("output_root", "C:/a`b"), ("output_root", "C:/$(cmd)"), ("output_root", "C:\\a`b"), ("output_root", "C:\\$(cmd)"),
    ("output_root", "shots\\renders"), ("source_node", "\\stage\\OUT"), ("frames", "1\\2")])
def test_the_guard_still_refuses(rig, field, value):
    given = {"request_id": "abc", "source_hip": DRIVE, "source_node": "/stage/OUT",
             "frames": "1", "output_root": "C:/out", field: value}
    with pytest.raises(ValueError, match="No command was sent"):
        check_command("farm_prepare", given, frozenset())
    # and on the way in from a model's own tool call
    with pytest.raises(RuntimeError, match="No command was sent"):
        rig.client.call_tool("synapse_farm_prepare", given)
    assert not rig.prepared


@pytest.mark.parametrize("field,value", [
    ("output_root", "C:\\shots\\renders"), ("source_hip", DRIVE.replace("/", "\\"))])
def test_a_whole_path_as_explorer_copies_it_arrives_with_forward_slashes(rig, field, value):
    given = {"request_id": "abc", "source_hip": DRIVE, "source_node": "/stage/OUT",
             "frames": "1", "width": 1280, "height": 720, "samples": 64, "output_root": "C:/out", field: value}
    with pytest.raises(ValueError, match="No command was sent"):    # the guard itself takes no backslash
        check_command("farm_prepare", given, frozenset())
    rig.client.call_tool("synapse_farm_prepare", given)
    assert rig.prepared[-1][field] == value.replace("\\", "/")
    assert given[field] == value and not rig.calls("submit")


@pytest.mark.parametrize("field,value", [
    ("destination", "C:/a`b"), ("destination", "C:/$(cmd)"), ("source", "/stage\\OUT"), ("frames", "1001`")])
def test_what_the_artist_types_is_still_guarded(rig, field, value):
    rig.window.refresh()
    widget = getattr(rig.window, field)
    widget.setEditText(value) if field == "source" else widget.setText(value)
    for box, number in ((rig.window.image_width, 640), (rig.window.image_height, 360), (rig.window.samples, 16)):
        box.setValue(number)                        # a typed source has no size of its own to start from
    rig.window.primary.click()
    assert len(rig.calls("prepare")) == 1 and not rig.prepared


@pytest.mark.skipif(__import__("os").name == "nt", reason="needs a POSIX file name holding a backslash")
@pytest.mark.parametrize("way", [chat, press])
def test_a_posix_folder_with_a_real_backslash_is_still_refused(rig, way, tmp_path):
    rig.open_scene(str(tmp_path / "we\\ird" / "scene.hiplc"))
    way(rig)
    assert not rig.prepared
    # not rewritten into some other folder on the way out
    assert all("we\\ird" in a["output_root"] for a in rig.calls("prepare"))
