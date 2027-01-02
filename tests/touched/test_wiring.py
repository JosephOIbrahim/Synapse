"""What SYNAPSE made, wired and switched goes back, and nothing that the artist touched or uses does."""
import pytest

from synapse.touched import wiring
from tests.touched.living import Living


@pytest.fixture
def live(scene, monkeypatch):
    live = Living(scene, monkeypatch)
    live.geo = scene.geo()
    with scene.building():
        live.a = scene.node(live.geo, "box", "a")
        live.b = scene.node(live.geo, "xform", "b", live.a)
        live.b.setDisplayFlag(True)
    yield live
    wiring.forget()


def put_between(live, name="x", kind="xform"):
    with live.synapse():
        new = live.geo.createNode(kind, name)
        new.setInput(0, live.a)
        live.b.setInput(0, new)
    return new


def test_untouched_work_goes_back_whole_and_in_one_step(live):
    was = live.look()
    new = put_between(live)
    with live.synapse():
        new.setDisplayFlag(True)
        live.a.bypass(True)
    with live.artist("Move"):                       # the step that keeps Houdini's own Undo away
        live.a.parm("sizex").set(4.0)
    there, mine = live.look(), live.look()[live.a.sessionId()][5]
    plan = live.take()
    assert [path for path, _ in plan.nodes] == [new_path(live, "x")] and not plan.left and not plan.missed
    after = live.look()
    assert after[live.a.sessionId()][5] == mine
    assert {k: v[:5] for k, v in after.items()} == {k: v[:5] for k, v in was.items()}
    assert not live.take().backs and not live.take().nodes
    live.undo()
    assert live.look() == there
    assert len(wiring.plan(live.hou).nodes) == 1       # undone by hand, so it can be taken back again


def new_path(live, name):
    return live.geo.path() + "/" + name


def test_a_node_the_artist_edited_keeps_its_wires(live):
    new = put_between(live)
    with live.artist():
        new.parm("tx").set(3.0)
    there = live.look()
    plan = live.take()
    assert live.look() == there
    assert live.why(plan)[new.path()] == wiring.TOUCHED and live.why(plan)[live.b.path() + ", its wires"] == wiring.KEEPS


def test_going_back_to_what_synapse_left_is_no_touch(live):
    new = put_between(live)
    with live.artist():
        new.parm("tx").set(3.0)
    live.undo()
    assert wiring.plan(live.hou).nodes


def test_an_edit_between_two_of_synapses_stays_the_artists(live):
    new = put_between(live)
    with live.artist():
        new.parm("tx").set(3.0)
    with live.synapse():
        new.parm("ty").set(1.0)
    assert live.why()[new.path()] == wiring.TOUCHED


def test_a_node_that_work_hangs_on_stays_and_the_wire_goes_back(live):
    new = put_between(live)
    with live.artist():
        other = live.geo.createNode("xform", "mine")
        other.setInput(0, new)
    plan = live.take()
    assert live.b.input(0) is live.a and other.input(0) is new and "mine is wired to it" in live.why(plan)[new.path()]


@pytest.mark.parametrize("how", ["text", "expression", "dot", "displayed", "renamed", "inside"])
def test_what_the_artist_uses_stays(live, how):
    kind = "subnet" if how == "inside" else "xform"
    new = put_between(live, kind=kind)
    with live.artist():
        if how == "text":
            w = live.geo.createNode("attribwrangle", "w")
            w.parm("snippet").set('f@a = point("op:../x", "P", 0).x;')
        elif how == "expression":
            live.a.parm("sizex").setExpression('ch("../x/tx")', live.hou.exprLanguage.Hscript)
        elif how == "dot":
            live.geo.createNetworkDot().setInput(new)
        elif how == "displayed":
            new.setDisplayFlag(True)
            live.a.destroy()
        elif how == "renamed":
            new.setName("mine")
        else:
            new.createNode("box", "mine")
    there = live.look()
    plan = live.take()
    assert not plan.nodes
    assert how in ("dot", "displayed") or live.look() == there


def test_collapsed_nodes_of_the_artist_are_not_lost(live):
    with live.synapse():
        net = live.geo.createNode("subnet", "net")
        inner = net.createNode("box", "a")
        live.a.destroy()
    plan = live.take()
    assert not plan.nodes and plan.deleted == 1 and inner.path() and live.why(plan)[net.path()] == wiring.REPLACED


def test_work_the_artist_did_meanwhile_is_never_taken_for_synapses(live):
    with live.scene.building(), wiring.around(live.hou):
        with live.group("SYNAPSE: first half"):
            live.geo.createNode("box", "s")
        with live.group("Create Node"):
            live.geo.createNode("box", "mine")
    plan = live.take()
    assert plan.missed == 1 and not plan.nodes and live.geo.node("mine") is not None


def test_undone_by_hand_and_wired_the_same_way_by_the_artist(live):
    c = live.scene.node(live.geo, "box", "c")
    with live.artist():
        live.a.parm("sizex").set(2.0)
    with live.synapse():
        live.b.setInput(0, c)
    live.undo()
    with live.artist("Connect"):
        live.b.setInput(0, c)
    live.take()
    assert live.b.input(0) is c


def test_a_merge_gives_up_the_last_wire_by_itself_and_no_other(live):
    with live.scene.building():
        m = live.scene.node(live.geo, "merge", "m", live.a, live.b)
    was = live.look()
    with live.synapse():
        m.setInput(2, live.geo.createNode("box", "x"))
    with live.artist():
        live.a.parm("sizex").set(2.0)
    live.take()
    assert live.look()[m.sessionId()] == was[m.sessionId()] and live.geo.node("x") is None
    with live.synapse():
        m.setInput(0, None)
    there = live.look()
    assert live.why(live.take())[m.path() + ", its wires"] == wiring.CLOSES and live.look() == there


def test_another_scene_forgets(live, monkeypatch):
    put_between(live)
    monkeypatch.setattr(wiring.capture, "RUN", "f" * 32)
    plan = wiring.plan(live.hou)
    assert not (plan.nodes or plan.backs or plan.left)


def test_too_many_nodes_are_counted_and_not_looked_at(live, monkeypatch):
    monkeypatch.setattr(wiring, "MOST_NODES", 2)
    put_between(live)
    assert wiring.plan(live.hou).missed == 1


def test_reading_changes_nothing(live):
    put_between(live)
    with live.scene.read_only():
        wiring.plan(live.hou)


def test_a_command_is_seen_and_a_read_is_not(live, run, monkeypatch):
    wiring.capture.watch(live.hou)
    with live.scene.building():
        assert run("create_node", parent=live.geo.path(), type="box", name="made").success
        run("get_scene_info")
    assert [p for p, _ in wiring.plan(live.hou).nodes] == [live.geo.path() + "/made"] and not wiring._seen.missed


def test_going_back_to_what_the_artist_had_set_does_not_make_it_synapses(live):
    with live.synapse():
        alone = live.geo.createNode("box", "alone")
        mine = live.geo.createNode("xform", "mine")
    with live.artist():
        live.scene.node(live.geo, "xform", "user", mine)
        mine.bypass(True)
    with live.synapse():
        mine.bypass(False)
    live.take()                                     # it is used, so it stays, bypassed by the artist again
    assert mine.isBypassed()
    live.undo()
    live.undo()
    with live.artist():
        live.geo.node("user").destroy()
    assert mine.isBypassed() and not [p for p, _ in wiring.plan(live.hou).nodes if p == mine.path()]


def test_a_name_that_synapse_gave_is_said(live):
    with live.synapse():
        live.a.setName("first")
    with live.synapse():
        live.a.setName("second")
    assert live.why() == {live.a.path(): wiring.RENAMED % "a"} and not wiring.plan(live.hou).backs
    with live.artist():
        live.b.setName("mine")
    assert list(live.why()) == [live.a.path()]
    with live.artist():
        live.a.setName("a")
    assert not live.why()


# -- how often a node is read --------------------------------------------------------------------------

@pytest.fixture
def reads(monkeypatch):
    found, real = [], wiring._code
    monkeypatch.setattr(wiring, "_code", lambda node: found.append(node.name()) or real(node))
    return found


def test_an_edit_reads_only_the_nodes_that_changed(live, reads):
    made = [put_between(live, "x%d" % i) for i in range(5)]
    del reads[:]
    with live.synapse():
        live.a.bypass(True)
    assert reads == []
    with live.synapse():
        made[2].parm("tx").set(2.0)
    assert reads == ["x2"]


def test_after_the_artist_every_node_is_read_again(live, reads):
    for i in range(3):
        put_between(live, "x%d" % i)
    del reads[:]
    with live.artist():
        live.a.parm("sizex").set(3.0)
    with live.synapse():
        live.a.bypass(True)
    assert sorted(reads) == ["x0", "x1", "x2"]


def test_an_edit_that_no_event_told_of_is_still_the_artists(live):
    new = put_between(live)
    live.deaf = True
    with live.artist():
        new.parm("tx").set(3.0)
    with live.synapse():
        new.parm("ty").set(1.0)
    assert live.why()[new.path()] == wiring.TOUCHED


def test_a_node_that_cant_say_when_it_changes_is_read_each_time(live, reads, monkeypatch):
    from stand_in import node as N
    monkeypatch.setattr(N.NodeBase, "addEventCallback", lambda *a: 1 / 0)
    new = put_between(live)
    del reads[:]
    with live.synapse():
        new.parm("ty").set(1.0)
    assert reads == ["x", "x"] and not live.why()


def test_code_that_an_artist_wrote_is_no_line_about_the_node():
    text = 'hou_node = x\n    hou_node.setPosition((1, 2))\nparm.set("hou_node.setPosition(3)")\nhou_node.setDisplayFlag(True)\n  hou_node.setDisplayFlag(False)'
    assert wiring._without(text, "hou_node.setPosition(") == text.replace("    hou_node.setPosition((1, 2))\n", "")
    assert wiring._without(text, "hou_node.setDisplayFlag(", once=True) == text.replace("\nhou_node.setDisplayFlag(True)", "")
    assert wiring._without(text, "hou_node.setDisplayFlag(") == text.split("\nhou_node.setDisplayFlag")[0] + "\n"


@pytest.mark.parametrize("how", ["wired", "expression", "inside", "its network"])
def test_a_name_that_synapse_changes_doesnt_make_its_other_nodes_the_artists(live, how):
    """22.0.508: the code of a node writes its input by name, and nothing is said of it when that name changes."""
    was = live.look()
    with live.synapse():
        net = live.geo.createNode("subnet", "net") if how in ("inside", "its network") else live.geo
        up = net.createNode("xform", "up")
    with live.synapse():
        down = net.createNode("xform", "down")
        if how == "expression":
            down.parm("tx").setExpression('ch("../up/tx")', live.hou.exprLanguage.Hscript)
        else:
            down.setInput(0, up)
    with live.synapse():
        (net if how == "its network" else up).setName("up2")
    plan = live.take()
    assert not plan.left and live.look() == was


def wired_in_steps(live, name="x"):
    """As the tools do it: the node, its input and the wire out of it are three edits."""
    with live.synapse():
        new = live.geo.createNode("xform", name)
    with live.synapse():
        new.setInput(0, live.a)
    with live.synapse():
        live.b.setInput(0, new)
    return new


def test_a_node_that_stays_keeps_what_feeds_it(live):
    """The input was SYNAPSE's own edit, and taking it back cut the artist's b off from a."""
    new = wired_in_steps(live)
    with live.artist():
        new.parm("tx").set(3.0)
    there = live.look()
    plan = live.take()
    assert live.look() == there and new.input(0) is live.a and live.b.input(0) is new
    assert new.path() + ", its wires" not in live.why(plan) and live.why(plan)[new.path()] == wiring.TOUCHED


@pytest.mark.parametrize("how", ["wired", "named", "tuned"])
def test_a_source_that_feeds_a_node_that_stays_stays_too(live, how):
    with live.synapse():
        src = live.geo.createNode("box", "src")
    with live.synapse():
        kept = live.geo.createNode("xform", "t")
    with live.synapse():
        kept.setInput(0, src)
    with live.artist():
        if how == "wired":
            live.geo.createNode("xform", "mine").setInput(0, kept)
        elif how == "named":
            live.geo.createNode("attribwrangle", "w").parm("snippet").set('f@a = point("op:../t", "P", 0).x;')
        else:
            kept.parm("tx").set(2.0)
    plan = live.take()
    assert not plan.nodes and kept.input(0) is src and "/t is wired to it" in live.why(plan)[src.path()]


def test_a_deletion_that_was_undone_isnt_counted(live):
    c = live.scene.node(live.geo, "box", "c")
    with live.synapse():
        live.geo.createNode("box", "z")
    with live.synapse():
        c.destroy()
    assert wiring.plan(live.hou).deleted == 1
    live.undo()
    assert live.geo.node("c") is not None and wiring.plan(live.hou).deleted == 0
