"""The 5.108 tool fixes in real Houdini. No window, no model, no graphics card:

    hython harness/release-5.108/tool_fixes_probe.py tool_fixes.json
"""
import sys

from probe import ask, call, did, finish, hou, out_path


def geo(name="prop"):
    return hou.node("/obj").createNode("geo", name)


def shown(net):
    return net.displayNode().path(), net.renderNode().path()


def display_follows():
    net = geo()
    box = net.createNode("box", "base")
    box.setDisplayFlag(True)
    box.setRenderFlag(True)
    lift = did("create_node", parent=net.path(), type="xform", name="lift")
    wired = did("connect_nodes", source=box.path(), target=lift["path"])
    after = shown(net)
    hou.undos.performUndo()      # this scratch session only
    undone = shown(net), hou.node(lift["path"]).inputs()
    return {"pass": after == (lift["path"],) * 2 and undone == ((box.path(),) * 2, ()),
            "created": lift, "wired": wired, "shown": after, "after_one_undo": undone}


def artist_view_stays():
    net = geo()
    box, lift = net.createNode("box", "base"), net.createNode("xform", "lift")
    box.setDisplayFlag(True)
    did("connect_nodes", source=box.path(), target=lift.path())
    return {"pass": net.displayNode() == box, "shown": shown(net)}


def input_by_name():
    net = geo()
    points = net.createNode("grid", "points")
    copy = net.createNode("copytopoints::2.0", "copy")
    label = copy.inputLabels()[1]
    done = did("connect_nodes", source=points.path(), target=copy.path(), target_input=label)
    return {"pass": copy.inputs()[1:] == (points,), "asked_for": label, "receipt": done}


def stage_info():
    lamp = hou.node("/stage").createNode("light", "key")
    lamp.setDisplayFlag(True)
    hou.clearAllSelected()
    plain, network = call("get_stage_info"), call("get_stage_info", node="/stage")
    return {"pass": all(error is None and "key" in str(data) for data, error in (plain, network)),
            "with_no_node": plain, "with_the_network": network}


def render_size(**asked):
    def run():
        node = hou.node("/stage").createNode("karmarendersettings", "karma")
        before = node.parm("res_mode").evalAsString(), node.parmTuple("resolution").eval()
        locked = [p.name() for p in node.parmTuple("resolution") if p.isLocked()]
        done, error = call("set_parm", node=node.path(), **asked)
        # only the height starts locked, so a width alone needs no change of mode
        wanted = ("manual", (1000, 500)) if asked["parm"] == "resolution" else (before[0], (1000, before[1][1]))
        got = node.parm("res_mode").evalAsString(), node.parmTuple("resolution").eval()
        product = [tuple(p.GetAttribute("resolution").Get() or ()) for p in node.stage().Traverse()
                   if p.GetTypeName() in ("RenderSettings", "RenderProduct") and p.GetAttribute("resolution")]
        hou.undos.performUndo()
        undone = node.parm("res_mode").evalAsString(), node.parmTuple("resolution").eval()
        return {"pass": error is None and got == wanted and wanted[1] in product and undone == before,
                "locked_at_first": locked, "before": before, "after": got, "on_stage": product,
                "after_one_undo": undone, "receipt": done, "error": error}
    return run


def other_locks_hold():
    box = geo().createNode("box", "base")
    box.parm("sizex").lock(True)
    _data, error = call("set_parm", node=box.path(), parm="sizex", value=4)
    return {"pass": bool(error) and "sizex" in error and "locked" in error and box.evalParm("sizex") == 1.0,
            "error": error}


def menu_is_named():
    grid = geo().createNode("grid", "backdrop")
    done = did("set_parm", node=grid.path(), parm="orient", value="yz")
    read = did("get_parm", node=grid.path(), parm="orient")
    from synapse.panel.menu_claims import read as menus, wrong
    said = wrong("The backdrop is a grid in the XY plane.", menus(hou, [grid.path()]))
    true = wrong("The backdrop is a grid in the YZ plane.", menus(hou, [grid.path()]))
    return {"pass": "yz" in str(done.get("choice")) and "xy" in str(read.get("choices")).lower()
            and len(said) == 1 and not true, "write": done, "read": read, "check_line": said}


def material_name():
    ground = hou.node("/stage").createNode("cube", "prop")
    done = did("create_material", node=ground.path(), name="brushed_steel", roughness=0.4)
    library = hou.node(done["matlib_path"])
    found = [str(p.GetPath()) for p in library.stage().Traverse() if p.GetTypeName() == "Material"]
    return {"pass": [f.rsplit("/", 1)[-1] for f in found] == ["brushed_steel"], "on_stage": found, "receipt": done}


def empty_library():
    done = did("create_node", parent="/stage", type="materiallibrary", name="looks")
    shader = did("create_node", parent=done["path"], type="mtlxstandard_surface", name="clay")
    found = [p.GetName() for p in hou.node(done["path"]).stage().Traverse() if p.GetTypeName() == "Material"]
    return {"pass": found == ["clay"], "receipt": done, "shader": shader, "on_stage": found}


def graph_refusals():
    rows = [call("solaris_build_graph", parent="/stage", nodes=nodes, connections=wires)[1] for nodes, wires in (
        ([{"type": "cube", "name": "a"}], []),
        ([{"id": "a", "type": "cube"}, {"id": "b", "type": "null"}], [{"from": "a"}]),
        ([{"id": "a", "type": "null"}, {"id": "b", "type": "null"}],
         [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}]))]
    return {"pass": all(rows) and not hou.node("/stage").children() and "Node 1" in rows[0]
            and '"to"' in rows[1] and "'a'" in rows[2] and "'b'" in rows[2], "errors": rows}


def failure_names_the_node():
    """The rest is built, and the warning says which parameter of which node was not set."""
    done, error = call("solaris_build_graph", parent="/stage", connections=[],
                       nodes=[{"id": "a", "type": "cube", "parms": {"no_such_parameter": 3}}])
    warned = " ".join((done or {}).get("warnings") or [])
    return {"pass": error is None and "no_such_parameter on /stage/" in warned
            and (done or {}).get("verification", {}).get("parameters") == "partial",
            "error": error, "warned": warned}


def a_read_is_no_step():
    net = geo()
    net.createNode("box", "base").setDisplayFlag(True)
    hou.node("/stage").createNode("cube", "prop").setDisplayFlag(True)
    before = hou.undos.undoLabels()
    did("inspect_scene", root="/")
    after = hou.undos.undoLabels()
    hou.undos.performUndo()
    return {"pass": before == after, "before": before[:4], "after": after[:4]}


def following_parameter():
    net = geo()
    box, other = net.createNode("box", "base"), net.createNode("box", "other")
    box.parm("sizex").setExpression('ch("../other/sizex")')
    _data, error = call("set_parm", node=box.path(), parm="sizex", value=4)
    return {"pass": bool(error) and other.path() in error and "only if the artist" in error
            and other.evalParm("sizex") == 1.0, "error": error}


def wrong_menu_word():
    code = geo().createNode("attribwrangle", "split")
    _data, error = call("set_parm", node=code.path(), parm="class", value="primitives")
    fixed, second = call("set_parm", node=code.path(), parm="class", value="primitive")
    return {"pass": bool(error) and "primitive (" in error and second is None
            and code.parm("class").evalAsString() == "primitive", "error": error, "then": fixed or second}


def run_over_is_read():
    code = geo().createNode("attribwrangle", "split")
    read = did("inspect_node", node=code.path(), compact=True)
    return {"pass": "point (" in str(read), "read": read}


def a_loose_assignment():
    ground = hou.node("/stage").createNode("cube", "prop")
    ground.setDisplayFlag(True)
    looks = did("create_material", node=ground.path(), name="clay", roughness=0.4)
    lib = hou.node(looks["matlib_path"])
    lib.setDisplayFlag(True)
    done = did("assign_material", node=lib.path(), prim_pattern="/not/there", material_path=looks["material_usd_path"])
    return {"pass": hou.node("/stage").displayNode() == lib and "next_step" in done, "receipt": done}


if __name__ == "__main__":
    for title, fn in (
        ("a new node wired after the display is shown, one undo puts both back", display_follows),
        ("a wire between the artist's nodes leaves the view", artist_view_stays),
        ("an input is found by its label", input_by_name),
        ("the stage is read with nothing selected", stage_info),
        ("a locked Karma size, both numbers", render_size(parm="resolution", value=[1000, 500])),
        ("a locked Karma size, width alone", render_size(parm="resolutionx", value=1000)),
        ("another locked parameter is refused by name", other_locks_hold),
        ("a menu is read by name, and a wrong claim about it is caught", menu_is_named),
        ("a material has the name asked for", material_name),
        ("a new library is empty and takes one material", empty_library),
        ("a refused graph names the entry", graph_refusals),
        ("a parameter that doesn't exist names the node", failure_names_the_node),
        ("a scene read adds no undo step", a_read_is_no_step),
        ("a parameter that follows another is refused", following_parameter),
        ("a wrong menu word is told the entries", wrong_menu_word),
        ("a wrangle's Run Over is read at its default", run_over_is_read),
        ("an assignment that binds nothing leaves the view", a_loose_assignment),
    ):
        ask(title, fn)
    sys.exit(finish(out_path()))
