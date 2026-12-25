"""Sight on and off, and the Python the artist names."""
from __future__ import annotations

import contextlib
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from synapse.core.file_lock import locked  # noqa: E402
from synapse.host import retina_worker  # noqa: E402
from synapse.sight import settings  # noqa: E402


@pytest.fixture
def file(tmp_path, monkeypatch):
    for name in (retina_worker.ENV_VAR, settings.ON_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(settings.PATH_ENV, str(tmp_path / "state" / "sight.json"))
    monkeypatch.setattr(settings, "_paused", False)
    return tmp_path / "state" / "sight.json"


@pytest.fixture
def hello(monkeypatch):
    calls, answer = [], {"ok": True, "why": "", "opencv": "5.1.0", "gpu": True, "gpu_name": "Card 16 GB"}
    monkeypatch.setattr(retina_worker, "run_hello", lambda python, **_: calls.append(python) or dict(answer),
                        raising=False)
    return calls, answer


def test_off_until_turned_on(file):
    assert (settings.is_on(), settings.saved_python(), settings.python_path()) == (False, "", "")
    assert settings.status()["says"] == "Sight is off. It needs a Python with OpenCV first."


def test_without_a_python_it_says_what_to_paste(file, hello):
    said = settings.turn_on()
    assert said["ok"] is False and "Paste the full path to a python.exe" in said["says"]
    assert not file.exists() and hello[0] == []


def test_a_checked_python_is_saved_and_turns_it_on(file, hello):
    said = settings.turn_on('  "C:/tools/python.exe" ')
    assert said["ok"] and settings.is_on() and settings.saved_python() == "C:/tools/python.exe"
    assert said["says"] == ("Sight is on. When last checked, it could use the graphics card "
                            "(Card 16 GB) for large renders.")
    assert sorted(p.name for p in file.parent.iterdir()) == ["sight.json", "sight.json.lock"]    # no temp file left
    assert settings.turn_off()["ok"] and not settings.is_on()
    assert settings.saved_python() == "C:/tools/python.exe"
    assert settings.turn_on()["ok"] and hello[0] == ["C:/tools/python.exe"]    # not started again


@pytest.mark.parametrize("fails", ["says no", "raises"])
def test_a_bad_path_leaves_the_old_setting(file, hello, monkeypatch, fails):
    settings.turn_on("C:/tools/python.exe")
    before = file.read_bytes()

    def bad(_python, **_):
        if fails == "raises":
            raise RuntimeError("main thread")
        return {"ok": False, "why": "NumPy did not load."}

    monkeypatch.setattr(retina_worker, "run_hello", bad, raising=False)
    said = settings.turn_on("C:/other/python.exe")
    assert said["ok"] is False and said["says"].startswith("Sight was not changed.") and ".." not in said["says"]
    assert file.read_bytes() == before


def test_the_environment_variable_wins_for_the_path(file, hello, monkeypatch):
    settings.turn_on("C:/tools/python.exe")
    monkeypatch.setenv(retina_worker.ENV_VAR, "C:/env/python.exe")
    assert settings.python_path() == "C:/env/python.exe" and settings.saved_python() == "C:/tools/python.exe"
    assert settings.status()["gpu"] is None         # the saved check was another Python's
    assert "is saved but not in use" in settings.turn_on("C:/new/python.exe")["says"]


def test_on_and_off_can_be_forced(file, hello, monkeypatch):
    monkeypatch.setenv(settings.ON_ENV, "1")
    assert settings.is_on()
    settings.turn_on("C:/tools/python.exe")
    assert settings.turn_off()["ok"] is False
    monkeypatch.setenv(settings.ON_ENV, "0")
    said = settings.turn_on()
    assert not settings.is_on() and said["ok"] is False and "keeps sight off" in said["says"]


@pytest.mark.parametrize("raw", [b"", b"[1]", b"{\"on\": \"yes\", \"python\": 3, \"checked\": []}", b"\xff\x00"])
def test_a_damaged_file_reads_as_off(file, raw):
    file.parent.mkdir()
    file.write_bytes(raw)
    assert not settings.is_on() and settings.saved_python() == "" and settings.status()["gpu"] is None


def test_a_setting_that_cannot_be_saved_says_so(file, hello):
    file.parent.write_text("a file where the folder should be")
    said = settings.turn_on("C:/tools/python.exe")
    assert said["ok"] is False and "could not be saved" in said["says"] and not settings.is_on()


def test_turning_it_on_again_ends_a_pause(file, hello):
    settings.turn_on("C:/tools/python.exe")
    settings.pause_for_session()
    assert "stopped looking" in settings.status()["says"] and json.loads(file.read_text())["on"] is True
    assert settings.turn_on()["paused"] is False


def test_two_houdinis_changing_it_at_once_keep_both_changes(file, monkeypatch):
    """The other program is a thread; SYNAPSE's own thread lock is taken out of its way."""
    assert settings._update(on=False, python="C:/old/python.exe")
    monkeypatch.setattr(settings, "_lock", contextlib.nullcontext())
    real, runs, saved = settings._read, [], []

    def read():
        data = real()
        if not runs:        # the other one starts between this one's read and its write
            runs.append(threading.Thread(target=lambda: saved.append(settings._update(python="C:/new/python.exe"))))
            runs[0].start()
            runs[0].join(0.3)
        return data
    monkeypatch.setattr(settings, "_read", read)
    assert settings._update(on=True)
    runs[0].join(10)
    assert saved == [True] and (real()["on"], real()["python"]) == (True, "C:/new/python.exe")


def test_a_houdini_that_keeps_its_turn_costs_no_setting(file):
    assert settings._update(on=True, python="C:/tools/python.exe")
    before = file.read_bytes()
    with locked(file):
        said = settings.turn_off()
    assert said["ok"] is False and "could not be saved" in said["says"]
    assert file.read_bytes() == before and not list(file.parent.glob("*.tmp"))


def test_a_settings_file_that_is_held_is_not_saved_over(file, monkeypatch):
    assert settings._update(on=True, python="C:/tools/python.exe")
    before, real = file.read_bytes(), Path.open

    def held(self, *args, **kwargs):
        if self == file:
            raise PermissionError(13, "in use")
        return real(self, *args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", held)
        assert settings._update(on=False) is False
    assert file.read_bytes() == before
