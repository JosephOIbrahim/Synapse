"""5.110 refinement pass 1: where the newly merged pieces meet. Plain stand-ins, no Houdini."""
from pathlib import Path

from synapse.sims import cache_control as C

from test_sim_cache import PATH, _finish, scene, smart  # noqa: F401 -- fixtures


def _said(hou):
    return C.check_each((PATH,), hou_module=hou)["says"]


def _cached_once(hou, cache):
    """A cache that doesn't depend on time: one file, no frame number in its name."""
    cache.parms["timedependent"].value = 0
    C.start(PATH, hou_module=hou)
    assert C.start(PATH, confirmed=True, hou_module=hou)["state"] == "running"
    folder = Path(hou.folder, "geo", "shot.fall_cache", "v1")
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "shot.fall_cache_v1.bgeo.sc"
    file.write_bytes(b"x" * 100)
    _finish(hou)
    C.status(PATH, hou_module=hou)
    return file


def test_a_static_cache_stays_up_to_date_on_another_frame(smart):
    hou, cache, _up = smart
    _cached_once(hou, cache)
    hou.now = 20
    assert "Up to date" in _said(hou)


def test_a_deleted_static_cache_is_not_up_to_date_on_another_frame(smart):
    hou, cache, _up = smart
    file = _cached_once(hou, cache)
    hou.now = 20
    file.unlink()
    said = _said(hou)
    assert "Up to date" not in said and "1 of 1 frame is not on disk any more" in said


def test_a_replaced_static_cache_is_not_up_to_date_on_another_frame(smart):
    hou, cache, _up = smart
    file = _cached_once(hou, cache)
    hou.now = 20
    file.write_bytes(b"y" * 333)
    said = _said(hou)
    assert "Up to date" not in said and "1 cache file was replaced" in said


def test_a_frame_synapse_did_not_write_is_not_up_to_date(smart):
    """Time dependent, "current frame" only: frame 7 was cached, the node now asks for 20."""
    hou, cache, _up = smart
    cache.parms["trange"].value = cache.parms["trange"].menu.index("off")
    C.start(PATH, hou_module=hou)
    C.start(PATH, confirmed=True, hou_module=hou)
    folder = Path(hou.folder, "geo", "shot.fall_cache", "v1")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "shot.fall_cache_v1.0007.bgeo.sc").write_bytes(b"x")
    _finish(hou)
    C.status(PATH, hou_module=hou)
    assert "Up to date" in _said(hou)
    hou.now = 20
    (folder / "shot.fall_cache_v1.0020.bgeo.sc").write_bytes(b"left by another run")
    said = _said(hou)
    assert "Up to date" not in said and "wrote frame 7, and the node asks for frame 20" in said


def test_one_file_with_no_record_is_said_as_one(smart):
    hou, cache, _up = smart
    _cached_once(hou, cache)
    cache.setUserData(C.S.USER_DATA_KEY, "")
    assert "1 cache file is there" in _said(hou) and "how it was made" in _said(hou)


# -- the wrong-node stop says what this request did to the named node ---------------------------

from test_named_node import DRESS, FOUR, TWELVE, scene as named_scene, turn  # noqa: E402,F401 -- fixtures


def _calls(turn_, monkeypatch, steps, result=None):
    """The scripted turn, with each step's tool name kept."""
    from synapse.panel import claude_worker
    from test_task_history import provider
    ran = turn_(TWELVE[4][0], ["Nothing yet."])            # sets the stand-ins up
    ran.sent.clear()
    monkeypatch.setattr(claude_worker, "try_mcp_tool_call",
                        lambda name, given: result or {"node": given.get("node"), "status": "ok"})
    steps = iter(steps)

    def script(kwargs):
        name, given = next(steps)
        return "tool_use", [{"type": "tool_use", "id": "t%d" % len(fake.requests), "name": name, "input": given}]
    fake = provider(script)
    fake.context_window = lambda *a, **k: None
    shown = []
    worker = claude_worker.ClaudeWorker([{"role": "user", "content": TWELVE[4][0]}], tools=[], provider=fake,
                                        system_prompt="")
    worker.token_received.connect(shown.append)
    worker.run()
    return "".join(shown)


WRONG = ("houdini_set_parm", TWELVE[4][1])


def test_a_keyframe_on_the_named_node_is_a_change_the_stop_tells(named_scene, turn, monkeypatch):
    key = ("houdini_set_keyframe", {"node": FOUR, "parm": "matspecpath3", "value": 1, "frame": 1})
    said = _calls(turn, monkeypatch, [key, WRONG, WRONG])
    assert "I changed /stage/four, and then stopped" in said


def test_a_look_at_the_named_node_is_not_a_change(named_scene, turn, monkeypatch):
    look = ("houdini_get_parm", {"node": FOUR, "parm": "matspecpath3"})
    said = _calls(turn, monkeypatch, [look, WRONG, WRONG])
    assert "I stopped: you named /stage/four" in said and "I changed" not in said


def test_wiring_another_node_of_the_network_is_not_a_change_to_the_named_one(named_scene, turn, monkeypatch):
    wire = ("houdini_connect_nodes", {"source": "/stage/key", "target": "/stage/fill"})
    said = _calls(turn, monkeypatch, [wire, WRONG, WRONG])
    assert "I changed /stage/four" not in said
