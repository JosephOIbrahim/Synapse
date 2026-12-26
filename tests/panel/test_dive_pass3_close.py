"""Closing the panel ends a measurement and takes its temporary files away."""
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_action, dive_card, prompt_drive  # noqa: E402,F401
from synapse.prompts import dive  # noqa: E402,F401
from tests.panel import dive_scenes as S  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401
import subprocess  # noqa: E402

from synapse.dive.learn import job as learn_job  # noqa: E402


class Process:
    def __init__(self, ends=True):
        self.ends, self.killed = ends, False

    def wait(self, timeout=None):
        if not self.ends and not self.killed:
            raise subprocess.TimeoutExpired("hython", timeout)

    def poll(self):
        return 0

    def kill(self):
        self.killed = True


def running(tmp_path, ends=True, result=None):
    folder = tmp_path / "ml" / "synapse" / "learn_dim_1"
    (folder / "samples").mkdir(parents=True)
    if result:
        (folder / "result.json").write_text(result)
    copy = tmp_path / "a.synapse_1.hip"
    copy.write_text("x")
    return learn_job.Job(str(folder), Process(ends), str(copy))


@pytest.mark.parametrize("ends", [True, False])
def test_closing_stops_it_and_leaves_no_folder(panel, tmp_path, ends):
    from synapse.panel.dive_card import QtCore, QtGui
    job = running(tmp_path, ends)
    timer = panel._dive_timer = QtCore.QTimer(panel)
    timer.start(1000)
    panel._dive_job = job
    panel.closeEvent(QtGui.QCloseEvent())
    assert panel._dive_job is None and not timer.isActive()
    assert job.process.killed is (not ends)
    assert list(tmp_path.iterdir()) == []


def test_a_finished_run_is_kept(tmp_path):
    job = running(tmp_path, result='{"state": "done"}')
    job.discard()
    assert (tmp_path / "ml" / "synapse" / "learn_dim_1" / "result.json").exists()
    assert not (tmp_path / "a.synapse_1.hip").exists()

