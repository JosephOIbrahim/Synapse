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


def test_a_new_node_inside_the_named_one_is_a_change_to_it(named_scene, turn, monkeypatch):
    make = ("houdini_create_node", {"parent": FOUR, "type": "null"})
    said = _calls(turn, monkeypatch, [make, WRONG, WRONG], {"path": FOUR + "/null1", "status": "ok"})
    assert "I changed /stage/four, and then stopped" in said


def test_a_render_of_the_named_node_is_not_a_change(named_scene, turn, monkeypatch):
    look = ("houdini_render", {"node": FOUR})
    said = _calls(turn, monkeypatch, [look, WRONG, WRONG])
    assert "I stopped: you named /stage/four" in said and "I changed" not in said


def test_the_stop_says_no_more_than_it_knows_after_a_call_that_could_change_anything():
    from synapse.panel.named_node import stopped
    found = {"named": "/obj/crate", "node": "/obj/chair", "holds": []}
    assert "change /obj/chair instead." in stopped(found, ["/obj/key"])
    assert "I kept trying to change /obj/chair. That" in stopped(found, ["/obj/key", ""])
    assert "I changed /obj/crate" in stopped(found, ["", "/obj/crate/box1"])
    assert "I changed" not in stopped(found, ["/obj", "/obj/crate2"])


# -- the cache reply names only a cause it has seen ---------------------------------------------


def _finished(hou, cache, frames, name="shot.fall_cache_v1.%04d.bgeo.sc", version=1):
    C.start(PATH, hou_module=hou)
    assert C.start(PATH, confirmed=True, hou_module=hou)["state"] == "running"
    folder = Path(hou.folder, "geo", "shot.fall_cache", "v%d" % version)
    folder.mkdir(parents=True, exist_ok=True)
    for f in frames:
        (folder / (name % f)).write_bytes(b"x" * 100)
    _finish(hou)
    return C.status(PATH, hou_module=hou)["says"]


def _saved_as(hou, name):
    old = hou.expand
    hou.expand = lambda raw: old(raw.replace("$HIPNAME", name))
    hou.text.expandString = hou.expand


def test_an_explicit_static_path_with_a_frame_in_it_asks_for_another_file(smart):
    hou, cache, _up = smart
    cache.parms["timedependent"].value = 0
    cache.parms["filemethod"].value = cache.parms["filemethod"].menu.index("explicit")
    C.start(PATH, hou_module=hou)
    C.start(PATH, confirmed=True, hou_module=hou)
    file = Path(cache.text("file", 7))
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"x")
    _finish(hou)
    C.status(PATH, hou_module=hou)
    assert "Up to date" in _said(hou)
    hou.now = 20
    assert "Up to date" not in _said(hou) and "Nothing at the path" in _said(hou)


def test_another_version_is_not_called_a_new_scene_name(smart):
    hou, cache, _up = smart
    _finished(hou, cache, range(1, 11))
    cache.parms["version"].value = 2
    said = _said(hou)
    assert "The node is set to version 2 now." in said and "set it back to version 1" in said
    assert "new name" not in said


def test_versions_turned_off_is_not_called_a_new_scene_name(smart):
    hou, cache, _up = smart
    _finished(hou, cache, range(1, 11))
    cache.parms["enableversion"].value = 0
    assert "The node now points at" in _said(hou) and "new name" not in _said(hou)


def test_a_static_cache_is_found_after_save_as(smart):
    hou, cache, _up = smart
    _cached_once(hou, cache)
    _saved_as(hou, "second")
    said = _said(hou)
    assert "saved under a new name" in said and "1 file)" in said and "not on disk" not in said


def test_files_under_another_name_in_the_same_folder(smart):
    hou, cache, _up = smart
    _cached_once(hou, cache)
    cache.parms["timedependent"].value = 1
    assert "looks for other file names in that folder" in _said(hou)


def test_scrubbing_while_a_current_frame_cache_cooks_is_no_mismatch(smart):
    hou, cache, _up = smart
    cache.parms["trange"].value = cache.parms["trange"].menu.index("off")
    C.start(PATH, hou_module=hou)
    C.start(PATH, confirmed=True, hou_module=hou)
    folder = Path(hou.folder, "geo", "shot.fall_cache", "v1")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "shot.fall_cache_v1.0007.bgeo.sc").write_bytes(b"x")
    hou.now = 20
    _finish(hou)
    out = C.status(PATH, hou_module=hou)
    assert "is cached: 1 of 1 frames" in out["says"] and "no longer matches" not in out["says"]
    assert "matches_scene" not in out


def test_without_versions_the_cache_of_the_asked_frame_is_the_one_judged(smart):
    hou, cache, up = smart
    cache.parms["trange"].value = cache.parms["trange"].menu.index("off")
    cache.parms["enableversion"].value = 0
    folder = Path(hou.folder, "geo", "shot.fall_cache")
    folder.mkdir(parents=True, exist_ok=True)
    for frame in (7, 20):
        hou.now = frame
        C.start(PATH, hou_module=hou)
        C.start(PATH, confirmed=True, hou_module=hou)
        (folder / ("shot.fall_cache.%04d.bgeo.sc" % frame)).write_bytes(b"x" * frame)
        _finish(hou)
        C.status(PATH, hou_module=hou)
    hou.now = 7
    assert "Up to date" in _said(hou)
    (folder / "shot.fall_cache.0007.bgeo.sc").write_bytes(b"other")
    assert "Out of date: 1 cache file was replaced after SYNAPSE wrote it (frame 7)" in _said(hou)


def test_one_missing_frame_is_said_as_one(smart):
    hou, cache, _up = smart
    assert "1 of 10 frames was not written by it" in _finished(hou, cache, range(1, 10)) + _said(hou)
