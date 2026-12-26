"""A File node whose file is gone is broken, also before it has cooked (server/lost_files.py)."""
import pytest

from synapse.server import deep_look, introspection, level_view, lost_files, scene_report


@pytest.fixture
def hou(scene, monkeypatch):
    monkeypatch.setattr(introspection, "hou", scene.hou)
    return scene


def cache(hou, path="/no/such/moss.bgeo.sc", net=None, **values):
    return hou.node(net or hou.geo(), "file", "moss_cache", file=path, **values)


def test_the_scene_read_names_the_missing_file_and_nothing_cooks(hou):
    net = hou.node(hou.geo(), "subnet", "wet_side")
    node = cache(hou, net=net)
    before = hou.fingerprint()
    reply = level_view.level(hou.hou, root=net.path(), find=None)
    assert hou.fingerprint() == before
    said = [i for i in reply["issues"] if i["path"] == node.path()]
    assert said and "Broken" in said[0]["warning"] and "/no/such/moss.bgeo.sc" in said[0]["warning"]
    assert "1 problem found" in reply["search_note"] and "No problem" not in reply["search_note"]


def test_one_node_says_it_too_and_so_does_the_report(hou):
    node = cache(hou)
    assert "Broken" in introspection.inspect_node_detail(node.path())["issues"]["warnings"][0]
    report = scene_report.gather(hou.hou.node("/"), introspection._node_issues, {"name": "a.hip"})
    assert [r["path"] for r in report["checks"]] == [node.path()] and "own checks found 1 problem" in scene_report.headline(report)


def test_a_node_houdini_reports_already_counts_once(hou):
    node = cache(hou)
    hou.set_error(node, "Unable to read file")
    look = deep_look.Look(hou.hou.node("/"), introspection._node_issues, lambda *_a: None, hou=hou.hou)
    look.read(node)
    assert (look.houdini, look.checked) == (1, 0)


@pytest.mark.parametrize("path, values", [
    ("relative.bgeo", {}), ("", {}), ("op:/obj/geo1/OUT", {}), ("/no/such/$F4.bgeo", {}), ("/no/such/`$SF`.bgeo", {}),
    ("/no/such/moss.bgeo.sc", {"filemode": "write"}), ("/no/such/moss.bgeo.sc", {"filemode": "none"})])
def test_nothing_is_said_where_it_cannot_be_told(hou, path, values):
    from synapse.server import shader_read
    assert lost_files.fact(cache(hou, path, **values), shader_read.Disk(), hou.hou) is None


def test_a_file_that_is_there_and_a_bypassed_node_are_fine(hou, tmp_path):
    from synapse.server import shader_read
    there = tmp_path / "moss.bgeo.sc"
    there.write_bytes(b"x")
    assert lost_files.fact(cache(hou, str(there)), shader_read.Disk(), hou.hou) is None
    gone = cache(hou, net=hou.geo("geo2"))
    assert lost_files.fact(gone, shader_read.Disk(), hou.hou)
    with hou.building():
        gone.bypass(True)
    assert lost_files.fact(gone, shader_read.Disk(), hou.hou) is None


def test_a_file_that_may_be_missing_is_not_called_broken():
    from types import SimpleNamespace as NS
    from synapse.server import shader_read

    def node(says):
        parms = {n: NS(rawValue=lambda v=v: v) for n, v in {"file": "/no/such/moss.bgeo", "filemode": "read", "missingframe": says}.items()}
        kind = NS(name=lambda: "file", category=lambda: NS(name=lambda: "Sop"))
        return NS(type=lambda: kind, parm=parms.get, inputs=lambda: ())
    assert lost_files.fact(node("error"), shader_read.Disk()) and lost_files.fact(node("empty"), shader_read.Disk()) is None
