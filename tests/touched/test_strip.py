"""Taking the records out of a scene, and saying what couldn't be reached."""
from synapse.touched import capture, ledger, record, strip


def mark(node):
    record.add(node, {"id": record.new_id(), "scene": record.new_id(), "when": "w", "tool": "set_parm", "by": "",
                      "made": False, "set": {}})


def test_every_record_and_the_scene_stamp_go_and_the_log_stays(scene, run, home):
    key = scene.node("/stage", "light", "key")
    net = scene.node(scene.geo(), "subnet", "deep")
    inner = scene.node(net, "null", "inner")
    with scene.building():
        mark(key), mark(inner)
    stamp = record.stamp(scene.hou, capture.now())
    ledger.write(stamp["id"], "step", tool="x", paths=[])
    scene.loose.clear()  # the marks above were written by hand
    out = strip.strip(scene.hou)
    assert out == {"cleared": ["/", "/obj/geo1/deep/inner", "/stage/key"], "left": []}
    assert key.userData(record.KEY) is None and record.scene(scene.hou) is None
    assert len(ledger.lines(stamp["id"])) == 1 and not scene.loose


def test_inside_a_locked_asset_nothing_is_tried_and_it_is_not_called_cleared(scene, monkeypatch):
    """In 22.0.508 removing a record there raises nothing, reads as gone, and is back when the scene is opened again."""
    tool = scene.asset(scene.geo(), "tool", "studio::tool::1.0", lambda asset: mark(asset.createNode("null", "inner")))
    with scene.building():
        mark(scene.node("/stage", "null", "n")), mark(tool)
    tried = []
    monkeypatch.setattr(type(tool.node("inner")), "destroyUserData",
                        lambda self, key, real=type(tool.node("inner")).destroyUserData: (tried.append(self.path()), real(self, key)))
    out = strip.strip(scene.hou)
    assert out["cleared"] == ["/obj/geo1/tool", "/stage/n"] and "/obj/geo1/tool/inner" not in tried
    [(path, why)] = out["left"]
    assert path == "/obj/geo1/tool/inner" and "locked" in why and "stays" in why


def test_an_asset_open_for_editing_is_cleared_and_listed_as_left(scene):
    def inside(asset):
        mark(asset.createNode("null", "inner"))
    scene.asset(scene.geo(), "tool", "studio::tool::1.0", inside, matches=False)
    out = strip.strip(scene.hou)
    assert out["cleared"] == ["/obj/geo1/tool/inner"] and "until the asset is saved" in out["left"][0][1]


def test_a_network_that_cannot_be_opened_is_named(scene, monkeypatch):
    net = scene.node(scene.geo(), "subnet", "shut")

    def refuse():
        raise scene.hou.OperationFailed("no")
    monkeypatch.setattr(net, "children", refuse, raising=False)
    [(path, why)] = strip.strip(scene.hou)["left"]
    assert path == "/obj/geo1/shut" and "couldn't be read" in why


def test_an_asset_not_loaded_yet_is_loaded_and_its_records_are_named(scene):
    def inside(asset):
        mark(asset.createNode("null", "inner"))
    tool = scene.asset(scene.geo(), "tool", "studio::tool::1.0", inside, delayed=True)
    out = strip.strip(scene.hou)
    assert tool.path() in scene.syncs and tool.node("inner").userData(record.KEY)
    assert [path for path, _ in out["left"]] == ["/obj/geo1/tool/inner"]
