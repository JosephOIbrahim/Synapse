"""The conversation and the journal never save under Houdini's install folder.

Red on v5.105.0: on a never-saved scene ``hou.hipFile.path()`` is
``<install>/bin/untitled.hip``; the store joined ``claude`` onto that folder and
every save failed with "[WinError 5] Access is denied" (synapse.log,
2026-12-06 14:44:49), so the conversation was lost when the panel closed.
"""

import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "python"))

from synapse.memory import scene_memory  # noqa: E402
from synapse.panel import session_journal  # noqa: E402
from synapse.server import session_store  # noqa: E402


def _hou(path, new):
    return types.SimpleNamespace(hipFile=types.SimpleNamespace(
        path=lambda: path, isNewFile=lambda: new))


def _arm(monkeypatch, tmp_path, path, new):
    fake = _hou(path, new)
    base = tmp_path / "per-user" / "untitled" / "sessions" / "abc"
    monkeypatch.setattr(scene_memory, "unsaved_memory_base", lambda: str(base))
    monkeypatch.setattr(session_store, "hou", fake, raising=False)
    monkeypatch.setattr(session_store, "_HOU_AVAILABLE", True)
    monkeypatch.setattr(session_journal, "hou", fake, raising=False)
    monkeypatch.setattr(session_journal, "_HOU_AVAILABLE", True)
    from synapse.server import main_thread
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **kw: fn())
    return base


def test_unsaved_scene_saves_in_the_per_user_session_folder(monkeypatch, tmp_path):
    install_bin = tmp_path / "Houdini 22.0.400" / "bin"
    install_bin.mkdir(parents=True)
    base = _arm(monkeypatch, tmp_path, str(install_bin / "untitled.hip"), True)
    store = session_store._resolve_store_dir()
    assert store == os.path.join(str(base), "claude")
    assert str(install_bin) not in store
    assert session_journal._resolve_log_dir() == store
    # and a save there round-trips
    assert session_store.save_conversation([{"role": "user", "content": "hi"}])
    assert session_store.load_conversation() == [{"role": "user", "content": "hi"}]
    assert not (install_bin / "claude").exists()


def test_saved_scene_still_saves_beside_the_hip(monkeypatch, tmp_path):
    shot = tmp_path / "shot"
    shot.mkdir()
    hip = shot / "lighting_v003.hip"
    hip.write_bytes(b"")
    _arm(monkeypatch, tmp_path, str(hip), False)
    assert session_store._resolve_store_dir() == os.path.join(str(shot), "claude")
    assert session_journal._resolve_log_dir() == os.path.join(str(shot), "claude")
