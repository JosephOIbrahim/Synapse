"""Tests for the houdini_render handler (18th MCP tool).

Mock-based — no Houdini required.
"""

import importlib.util
import itertools
import sys
import time
import types
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Bootstrap: load handlers without Houdini
# ---------------------------------------------------------------------------

# Minimal hou stub — use existing if already in sys.modules (from other test files)
if "hou" not in sys.modules:
    _hou = types.ModuleType("hou")
    _hou.node = MagicMock()
    _hou.frame = MagicMock(return_value=24.0)
    _hou.text = MagicMock()
    _hou.text.expandString = MagicMock(return_value="/tmp/houdini_temp")
    _hou.undos = MagicMock()
    sys.modules["hou"] = _hou
else:
    _hou = sys.modules["hou"]
    if not hasattr(_hou, "undos"):
        _hou.undos = MagicMock()

if "hdefereval" not in sys.modules:
    _hdefereval = types.ModuleType("hdefereval")
    sys.modules["hdefereval"] = _hdefereval
else:
    _hdefereval = sys.modules["hdefereval"]

# Ensure executeDeferred runs immediately (needed by run_on_main)
if not hasattr(_hdefereval, "executeDeferred"):
    _hdefereval.executeDeferred = lambda fn: fn()

# Import handlers via importlib to bypass package __init__
_handlers_path = Path(__file__).resolve().parent.parent / "python" / "synapse" / "server" / "handlers.py"
_proto_path = Path(__file__).resolve().parent.parent / "python" / "synapse" / "core" / "protocol.py"
_aliases_path = Path(__file__).resolve().parent.parent / "python" / "synapse" / "core" / "aliases.py"

# R307: plants each namespace package AND binds it on its parent, so
# sys.modules['synapse.x'] and the attribute synapse.x stay the same object.
import pkgbootstrap  # noqa: E402  (tests/ is on sys.path under pytest)

for mod_name, mod_path in [
    ("synapse", Path(__file__).resolve().parent.parent / "python" / "synapse"),
    ("synapse.core", Path(__file__).resolve().parent.parent / "python" / "synapse" / "core"),
    ("synapse.server", Path(__file__).resolve().parent.parent / "python" / "synapse" / "server"),
    ("synapse.session", Path(__file__).resolve().parent.parent / "python" / "synapse" / "session"),
]:
    pkgbootstrap.ensure_package(mod_name, mod_path)

for mod_name, fpath in [
    ("synapse.core.protocol", _proto_path),
    ("synapse.core.aliases", _aliases_path),
    ("synapse.server.handlers", _handlers_path),
]:
    pkgbootstrap.load_module(mod_name, fpath)

handlers_mod = sys.modules["synapse.server.handlers"]

# Get the hou module that handlers.py actually imported — may differ from
# sys.modules["hou"] if earlier test files replaced it without restoring.
_handlers_hou = handlers_mod.hou
if not hasattr(_handlers_hou, "undos"):
    _handlers_hou.undos = MagicMock()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def handler():
    h = handlers_mod.SynapseHandler()
    h._bridge = MagicMock()
    return h


# ---------------------------------------------------------------------------
# Tests: _find_render_rop
# ---------------------------------------------------------------------------

class TestFindRenderRop:
    def test_finds_karma_in_stage(self):
        karma_node = MagicMock()
        karma_node.type.return_value.name.return_value = "karma"

        stage_parent = MagicMock()
        stage_parent.children.return_value = [karma_node]

        with patch.object(_handlers_hou, "node", create=True, side_effect=lambda p: stage_parent if p == "/stage" else None):
            result = handlers_mod._find_render_rop()
            assert result is karma_node

    def test_finds_mantra_in_out(self):
        mantra_node = MagicMock()
        mantra_node.type.return_value.name.return_value = "ifd"

        out_parent = MagicMock()
        out_parent.children.return_value = [mantra_node]

        def _node(p):
            if p == "/stage":
                m = MagicMock()
                m.children.return_value = []
                return m
            if p == "/out":
                return out_parent
            return None

        with patch.object(_handlers_hou, "node", create=True, side_effect=_node):
            result = handlers_mod._find_render_rop()
            assert result is mantra_node

    def test_raises_when_no_rop(self):
        empty = MagicMock()
        empty.children.return_value = []

        with patch.object(_handlers_hou, "node", create=True, side_effect=lambda p: empty if p in ("/stage", "/out") else None):
            with pytest.raises(ValueError, match="Couldn't auto-find a render ROP"):
                handlers_mod._find_render_rop()


# ---------------------------------------------------------------------------
# Tests: _detect_karma_engine
# ---------------------------------------------------------------------------

class TestDetectKarmaEngine:
    def test_mantra(self):
        assert handlers_mod._detect_karma_engine(MagicMock(), "ifd") == "mantra"

    def test_opengl(self):
        assert handlers_mod._detect_karma_engine(MagicMock(), "opengl") == "opengl"

    def test_karma_xpu(self):
        node = MagicMock()
        parm = MagicMock()
        parm.eval.return_value = "XPU"
        node.parm.side_effect = lambda n: parm if n == "renderer" else None
        assert handlers_mod._detect_karma_engine(node, "karma") == "karma_xpu"

    def test_karma_cpu(self):
        node = MagicMock()
        parm = MagicMock()
        parm.eval.return_value = "CPU"
        node.parm.side_effect = lambda n: parm if n == "renderer" else None
        assert handlers_mod._detect_karma_engine(node, "karma") == "karma_cpu"

    def test_karma_unknown_parm(self):
        node = MagicMock()
        node.parm.return_value = None
        assert handlers_mod._detect_karma_engine(node, "karma") == "karma"

    def test_usdrender_rop_xpu(self):
        node = MagicMock()
        parm = MagicMock()
        parm.eval.return_value = "xpu"
        node.parm.side_effect = lambda n: parm if n == "karmarenderertype" else None
        assert handlers_mod._detect_karma_engine(node, "usdrender_rop") == "karma_xpu"


# ---------------------------------------------------------------------------
# Tests: _handle_render
# ---------------------------------------------------------------------------

class TestHandleRender:
    """Test _handle_render by mocking hdefereval to skip main-thread dispatch."""

    def _mock_hdefereval_and_run(self, handler, payload, fake_node, frame=1.0):
        """Helper: mock hdefereval + hou + pathlib so _handle_render runs."""
        import hdefereval
        hdefereval.executeInMainThreadWithResult = lambda fn, *args, **kwargs: fn(*args, **kwargs)

        # Ensure parm() returns a mock for outputimage/picture so the handler
        # can set the output path on the node (no longer uses output_file kwarg)
        if fake_node.parm.return_value is None:
            out_parm = MagicMock()
            loppath_parm = None
            orig_side_effect = fake_node.parm.side_effect
            def _parm(n):
                if n in ("outputimage", "picture"):
                    return out_parm
                if n == "loppath":
                    return loppath_parm
                if orig_side_effect:
                    return orig_side_effect(n)
                return None
            fake_node.parm.side_effect = _parm

        with patch.object(_handlers_hou, "node", return_value=fake_node, create=True), \
             patch.object(_handlers_hou, "frame", return_value=frame, create=True), \
             patch.object(_handlers_hou, "text", MagicMock(expandString=MagicMock(return_value="/tmp/houdini_temp")), create=True), \
             patch("pathlib.Path.exists", return_value=True), \
             patch("pathlib.Path.stat", side_effect=_stat_that_ages(1024)), \
             patch("pathlib.Path.mkdir", return_value=None):
            return handler._handle_render(payload)

    def test_returns_image_path_and_engine(self, handler):
        """Handler returns dict with image_path, format, engine keys."""
        fake_node = MagicMock()
        fake_node.path.return_value = "/stage/karma1"
        fake_node.type.return_value.name.return_value = "karma"
        fake_node.parm.return_value = None

        result = self._mock_hdefereval_and_run(handler, {"node": "/stage/karma1"}, fake_node, frame=1.0)

        assert "image_path" in result
        assert result["format"] == "jpeg"
        assert result["engine"] == "karma"
        assert result["rop"] == "/stage/karma1"

    def test_frame_defaults_to_current(self, handler):
        """When frame is not specified, uses hou.frame()."""
        fake_node = MagicMock()
        fake_node.path.return_value = "/stage/karma1"
        fake_node.type.return_value.name.return_value = "karma"
        fake_node.parm.return_value = None

        self._mock_hdefereval_and_run(handler, {"node": "/stage/karma1"}, fake_node, frame=42.0)

        call_kwargs = fake_node.render.call_args
        assert call_kwargs is not None
        assert call_kwargs[1]["frame_range"] == (42, 42)

    def test_resolution_override(self, handler):
        """Width/height override sets resolutionx/resolutiony parms."""
        fake_node = MagicMock()
        fake_node.path.return_value = "/stage/karma1"
        fake_node.type.return_value.name.return_value = "karma"
        resx_parm = MagicMock()
        resy_parm = MagicMock()
        out_parm = MagicMock()
        override_parm = MagicMock()
        override_parm.eval.return_value = ""
        fake_node.parm.side_effect = lambda n: {
            "resolutionx": resx_parm,
            "resolutiony": resy_parm,
            "outputimage": out_parm,
            "override_res": override_parm,
        }.get(n)

        self._mock_hdefereval_and_run(
            handler, {"node": "/stage/karma1", "width": 1920, "height": 1080}, fake_node
        )

        # First set is the override; a second set restores the artist's value.
        assert resx_parm.set.call_args_list[0][0][0] == 1920
        assert resy_parm.set.call_args_list[0][0][0] == 1080

    def test_flipbook_fallback_on_usdrender_no_output(self, handler):
        """When usdrender ROP produces no output, fall back to flipbook."""
        import hdefereval
        hdefereval.executeInMainThreadWithResult = lambda fn, *a, **kw: fn(*a, **kw)

        fake_node = MagicMock()
        fake_node.path.return_value = "/stage/usdrender_rop1"
        fake_node.type.return_value.name.return_value = "usdrender_rop"

        out_parm = MagicMock()
        fake_node.parm.side_effect = lambda n: out_parm if n in ("outputimage", "picture") else None

        # G32: the render poll proves a frame by stat identity. The render
        # wrote nothing, so stat raises for the snapshot plus every poll; the
        # flipbook sidecar then exists.
        fake_exists = MagicMock(return_value=True)

        # Mock the Scene Viewer for flipbook
        mock_vp = MagicMock()
        mock_fb_settings = MagicMock()
        mock_sv = MagicMock()
        mock_sv.curViewport.return_value = mock_vp
        mock_sv.flipbookSettings.return_value = mock_fb_settings
        mock_desktop = MagicMock()
        mock_desktop.paneTabOfType.return_value = mock_sv

        with patch.object(_handlers_hou, "node", return_value=fake_node, create=True), \
             patch.object(_handlers_hou, "frame", return_value=1.0, create=True), \
             patch.object(_handlers_hou, "setFrame", create=True), \
             patch.object(_handlers_hou, "ui", MagicMock(curDesktop=MagicMock(return_value=mock_desktop)), create=True), \
             patch.object(_handlers_hou, "paneTabType", MagicMock(SceneViewer="SceneViewer"), create=True), \
             patch.object(_handlers_hou, "text", MagicMock(expandString=MagicMock(return_value="/tmp/houdini_temp")), create=True), \
             patch("pathlib.Path.exists", fake_exists), \
             patch("pathlib.Path.stat", side_effect=_stat_missing_then_present(61, 2048)), \
             patch("pathlib.Path.mkdir", return_value=None), \
             patch("time.sleep"):
            result = handler._handle_render({"node": "/stage/usdrender_rop1"})

        assert result["flipbook_fallback"] is True
        assert result["rop_type"] == "usdrender_rop"
        mock_sv.flipbook.assert_called_once()

    def test_flipbook_fallback_never_writes_beauty_path(self, handler):
        """M2-F (report §3 #11): the GL grab goes to a _glpreview sidecar,
        never the resolved render output path, and the result doesn't claim
        an output_file that was never written."""
        import hdefereval
        hdefereval.executeInMainThreadWithResult = lambda fn, *a, **kw: fn(*a, **kw)

        fake_node = MagicMock()
        fake_node.path.return_value = "/stage/usdrender_rop1"
        fake_node.type.return_value.name.return_value = "usdrender_rop"

        out_parm = MagicMock()
        fake_node.parm.side_effect = lambda n: out_parm if n in ("outputimage", "picture") else None

        # G32: stat, not exists, drives the render poll.
        fake_exists = MagicMock(return_value=True)

        mock_fb_settings = MagicMock()
        mock_sv = MagicMock()
        mock_sv.curViewport.return_value = MagicMock()
        mock_sv.flipbookSettings.return_value = mock_fb_settings
        mock_desktop = MagicMock()
        mock_desktop.paneTabOfType.return_value = mock_sv

        with patch.object(_handlers_hou, "node", return_value=fake_node, create=True), \
             patch.object(_handlers_hou, "frame", return_value=1.0, create=True), \
             patch.object(_handlers_hou, "setFrame", create=True), \
             patch.object(_handlers_hou, "ui", MagicMock(curDesktop=MagicMock(return_value=mock_desktop)), create=True), \
             patch.object(_handlers_hou, "paneTabType", MagicMock(SceneViewer="SceneViewer"), create=True), \
             patch.object(_handlers_hou, "text", MagicMock(expandString=MagicMock(return_value="/tmp/houdini_temp")), create=True), \
             patch("pathlib.Path.exists", fake_exists), \
             patch("pathlib.Path.stat", side_effect=_stat_missing_then_present(61, 2048)), \
             patch("pathlib.Path.mkdir", return_value=None), \
             patch("time.sleep"):
            result = handler._handle_render({"node": "/stage/usdrender_rop1"})

        # The flipbook output pattern is a clearly-marked sidecar with a
        # frame token -- never the resolved render path verbatim.
        fb_out = mock_fb_settings.output.call_args[0][0]
        assert "_glpreview." in fb_out
        assert "$F4" in fb_out
        # The result is honest: preview path marked, no phantom output_file,
        # and the real (uncreated) render path reported separately.
        assert "_glpreview." in result["image_path"]
        assert "output_file" not in result
        assert "_glpreview" not in result["render_output_path"]
        assert "not a render" in result["note"]

    def test_no_flipbook_fallback_for_non_usdrender(self, handler):
        """Non-usdrender ROPs raise RuntimeError without attempting flipbook."""
        import hdefereval
        hdefereval.executeInMainThreadWithResult = lambda fn, *a, **kw: fn(*a, **kw)

        fake_node = MagicMock()
        fake_node.path.return_value = "/out/mantra1"
        fake_node.type.return_value.name.return_value = "ifd"

        out_parm = MagicMock()
        fake_node.parm.side_effect = lambda n: out_parm if n in ("outputimage", "picture") else None

        with patch.object(_handlers_hou, "node", return_value=fake_node, create=True), \
             patch.object(_handlers_hou, "frame", return_value=1.0, create=True), \
             patch.object(_handlers_hou, "text", MagicMock(expandString=MagicMock(return_value="/tmp/houdini_temp")), create=True), \
             patch("pathlib.Path.exists", return_value=False), \
             patch("pathlib.Path.stat", side_effect=_stat_that_ages(0)), \
             patch("pathlib.Path.mkdir", return_value=None), \
             patch("time.sleep"):
            with pytest.raises(RuntimeError, match="output wasn't created"):
                handler._handle_render({"node": "/out/mantra1"})


# ---------------------------------------------------------------------------
# Tests: BL-007 — EXR persistence and pre-render validation
# ---------------------------------------------------------------------------

class TestRenderEXRPersistence:
    """Tests for BL-007: render should write EXR to disk, not just JPEG preview."""

    def _setup_render(self, handler, fake_node, payload, frame=1.0,
                      exists_pattern=None, artist_output=""):
        """Helper to run _handle_render with controlled mocks."""
        import hdefereval
        hdefereval.executeInMainThreadWithResult = lambda fn, *a, **kw: fn(*a, **kw)

        out_parm = MagicMock()
        out_parm.eval.return_value = artist_output
        # M2-D enrichment: the handler reads output parms frame-targeted.
        out_parm.evalAsStringAtFrame.return_value = artist_output
        loppath_parm = MagicMock()
        loppath_parm.eval.return_value = ""

        def _parm(n):
            if n in ("outputimage", "picture"):
                return out_parm
            if n == "loppath":
                return loppath_parm
            return None

        fake_node.parm.side_effect = _parm

        if exists_pattern is None:
            exists_fn = lambda self_path: True
        else:
            exists_fn = exists_pattern

        # Path-aware: only the requested ROP resolves. A blanket
        # return_value=fake_node also answered hou.node("/stage") in the
        # loppath auto-find, conjuring a phantom Karma LOP from auto-mock
        # children — and the old assertions passed VACUOUSLY because
        # MagicMock.endswith() is truthy.
        def _node_lookup(p):
            return fake_node if p == payload.get("node") else None

        with patch.object(_handlers_hou, "node", side_effect=_node_lookup, create=True), \
             patch.object(_handlers_hou, "frame", return_value=frame, create=True), \
             patch.object(_handlers_hou, "text", MagicMock(expandString=MagicMock(return_value="/tmp/houdini_temp")), create=True), \
             patch("pathlib.Path.exists", exists_fn), \
             patch("pathlib.Path.stat", side_effect=_stat_that_ages(1024)), \
             patch("pathlib.Path.mkdir", return_value=None):
            return handler._handle_render(payload)

    def test_default_exr_when_no_artist_output(self, handler):
        """When no artist output path is configured, default to EXR (not JPEG)."""
        fake_node = MagicMock()
        fake_node.path.return_value = "/stage/karma1"
        fake_node.type.return_value.name.return_value = "karma"

        result = self._setup_render(
            handler, fake_node, {"node": "/stage/karma1"}, artist_output=""
        )

        # output_file should be reported in the result
        assert "output_file" in result
        assert result["output_file"].endswith(".exr")

    def test_artist_exr_path_preserved(self, handler):
        """When artist has configured an EXR output path, it's used and reported."""
        fake_node = MagicMock()
        fake_node.path.return_value = "/stage/karma1"
        fake_node.type.return_value.name.return_value = "karma"

        result = self._setup_render(
            handler, fake_node, {"node": "/stage/karma1"},
            artist_output="/renders/beauty/shot.0001.exr"
        )

        assert "output_file" in result
        assert result["output_file"] == "/renders/beauty/shot.0001.exr"

    def test_output_parm_set_even_without_initial_parm(self, handler):
        """Handler sets outputimage/picture parm even if it wasn't initially configured."""
        import hdefereval
        hdefereval.executeInMainThreadWithResult = lambda fn, *a, **kw: fn(*a, **kw)

        fake_node = MagicMock()
        fake_node.path.return_value = "/stage/karma1"
        fake_node.type.return_value.name.return_value = "karma"

        out_parm = MagicMock()
        out_parm.eval.return_value = ""
        out_parm.evalAsStringAtFrame.return_value = ""  # M2-D enrichment
        # No loppath parm on Karma LOP nodes in /stage
        def _parm(n):
            if n in ("outputimage", "picture"):
                return out_parm
            return None  # No loppath, no other parms

        fake_node.parm.side_effect = _parm

        with patch.object(_handlers_hou, "node", return_value=fake_node, create=True), \
             patch.object(_handlers_hou, "frame", return_value=1.0, create=True), \
             patch.object(_handlers_hou, "text", MagicMock(expandString=MagicMock(return_value="/tmp/houdini_temp")), create=True), \
             patch("pathlib.Path.exists", return_value=True), \
             patch("pathlib.Path.stat", side_effect=_stat_that_ages(1024)), \
             patch("pathlib.Path.mkdir", return_value=None):
            handler._handle_render({"node": "/stage/karma1"})

        # The output parm should have been set to an EXR path (first call —
        # the final call is the token-preserving restore of the artist value).
        out_parm.set.assert_called()
        set_path = out_parm.set.call_args_list[0][0][0]
        assert ".exr" in set_path

    def test_upstream_karma_lop_picture_discovered(self, handler):
        """Handler discovers picture parm from upstream Karma LOP when ROP has none."""
        import hdefereval
        hdefereval.executeInMainThreadWithResult = lambda fn, *a, **kw: fn(*a, **kw)

        fake_node = MagicMock()
        fake_node.path.return_value = "/out/usdrender1"
        fake_node.type.return_value.name.return_value = "usdrender"

        # ROP has empty outputimage
        out_parm = MagicMock()
        out_parm.eval.return_value = ""
        out_parm.evalAsStringAtFrame.return_value = ""  # M2-D enrichment

        # loppath points to a Karma LOP that has a picture parm
        loppath_parm = MagicMock()
        loppath_parm.eval.return_value = "/stage/karma1"

        karma_lop = MagicMock()
        karma_picture = MagicMock()
        karma_picture.eval.return_value = "/renders/shot_beauty.$F4.exr"
        karma_picture.evalAsStringAtFrame.return_value = (
            "/renders/shot_beauty.$F4.exr"  # M2-D enrichment
        )
        karma_lop.parm.side_effect = lambda n: karma_picture if n == "picture" else None
        karma_lop.inputs.return_value = []

        def _parm(n):
            if n in ("outputimage", "picture"):
                return out_parm
            if n == "loppath":
                return loppath_parm
            if n == "override_res":
                return None
            return None

        fake_node.parm.side_effect = _parm

        def _hou_node(p):
            if p == "/out/usdrender1":
                return fake_node
            if p == "/stage/karma1":
                return karma_lop
            return None

        with patch.object(_handlers_hou, "node", side_effect=_hou_node, create=True), \
             patch.object(_handlers_hou, "frame", return_value=1.0, create=True), \
             patch.object(_handlers_hou, "text", MagicMock(expandString=MagicMock(return_value="/tmp/houdini_temp")), create=True), \
             patch("pathlib.Path.exists", return_value=True), \
             patch("pathlib.Path.stat", side_effect=_stat_that_ages(1024)), \
             patch("pathlib.Path.mkdir", return_value=None):
            result = handler._handle_render({"node": "/out/usdrender1"})

        # Should have used the Karma LOP's picture path
        assert "output_file" in result
        assert "shot_beauty" in result["output_file"]

    def test_frame_token_resolved_in_output(self, handler):
        """$F4 frame tokens are resolved to actual frame number in output_file."""
        fake_node = MagicMock()
        fake_node.path.return_value = "/stage/karma1"
        fake_node.type.return_value.name.return_value = "karma"

        result = self._setup_render(
            handler, fake_node, {"node": "/stage/karma1", "frame": 42},
            artist_output="/renders/shot.$F4.exr", frame=42.0
        )

        assert "output_file" in result
        assert "0042" in result["output_file"]
        assert "$F4" not in result["output_file"]


# ---------------------------------------------------------------------------
# Tests: aliases
# ---------------------------------------------------------------------------

class TestConfigureRenderPasses:
    """Tests for _handle_configure_render_passes."""

    def _setup_lop_mock(self, handler):
        """Set up a mock LOP node and parent for render passes."""
        lop_node = MagicMock()
        lop_node.path.return_value = "/stage/render_settings"
        parent = MagicMock()
        lop_node.parent.return_value = parent

        py_lop = MagicMock()
        py_lop.path.return_value = "/stage/render_passes"
        parent.createNode.return_value = py_lop

        handler._resolve_lop_node = MagicMock(return_value=lop_node)
        return lop_node, parent, py_lop

    def test_preset_passes_created(self, handler):
        """Preset pass names resolve to correct source_name and data_type."""
        _, parent, py_lop = self._setup_lop_mock(handler)

        result = handler._handle_configure_render_passes({
            "passes": ["beauty", "normal", "depth"],
        })

        assert result["pass_count"] == 3
        names = [p["name"] for p in result["passes"]]
        assert "beauty" in names
        assert "normal" in names
        assert "depth" in names

        # Verify correct source names
        by_name = {p["name"]: p for p in result["passes"]}
        assert by_name["beauty"]["source_name"] == "C"
        assert by_name["beauty"]["data_type"] == "color4f"
        assert by_name["normal"]["source_name"] == "N"
        assert by_name["normal"]["data_type"] == "normal3f"
        assert by_name["depth"]["source_name"] == "Z"
        assert by_name["depth"]["data_type"] == "float"

    def test_comma_separated_string(self, handler):
        """Passes can be a comma-separated string."""
        self._setup_lop_mock(handler)

        result = handler._handle_configure_render_passes({
            "passes": "beauty, diffuse, specular",
        })

        assert result["pass_count"] == 3
        names = [p["name"] for p in result["passes"]]
        assert "beauty" in names
        assert "diffuse" in names
        assert "specular" in names

    def test_custom_pass_dict(self, handler):
        """Custom pass with explicit source_name and data_type."""
        self._setup_lop_mock(handler)

        result = handler._handle_configure_render_passes({
            "passes": [
                {"name": "my_aov", "source_name": "custom_lpe", "data_type": "color4f"},
            ],
        })

        assert result["pass_count"] == 1
        p = result["passes"][0]
        assert p["name"] == "my_aov"
        assert p["source_name"] == "custom_lpe"
        assert p["data_type"] == "color4f"
        assert p["prim_path"] == "/Render/rendersettings/my_aov"

    def test_python_lop_created_and_wired(self, handler):
        """A pythonscript LOP is created, wired to input, and has code set."""
        lop_node, parent, py_lop = self._setup_lop_mock(handler)

        handler._handle_configure_render_passes({
            "passes": ["beauty"],
        })

        parent.createNode.assert_called_once_with("pythonscript", "render_passes")
        py_lop.setInput.assert_called_once_with(0, lop_node)
        py_lop.moveToGoodPosition.assert_called_once()

        # Verify python code was set
        py_lop.parm.assert_called_with("python")
        code_set_call = py_lop.parm.return_value.set
        code_set_call.assert_called_once()
        code = code_set_call.call_args[0][0]
        assert "UsdRender.Var.Define" in code
        assert [r[0] for r in _render_vars(code)] == ["/Render/rendersettings/beauty"]

    def test_clear_existing_flag(self, handler):
        """clear_existing=True adds stage cleanup code."""
        _, _, py_lop = self._setup_lop_mock(handler)

        handler._handle_configure_render_passes({
            "passes": ["beauty"],
            "clear_existing": True,
        })

        code = py_lop.parm.return_value.set.call_args[0][0]
        assert "Clear existing render vars" in code
        assert "RemovePrim" in code

    def test_clear_existing_false_omits_cleanup(self, handler):
        """clear_existing=False (default) does not add cleanup code."""
        _, _, py_lop = self._setup_lop_mock(handler)

        handler._handle_configure_render_passes({
            "passes": ["beauty"],
        })

        code = py_lop.parm.return_value.set.call_args[0][0]
        assert "RemovePrim" not in code
        assert result_check(handler._handle_configure_render_passes({
            "passes": ["beauty"],
        }), "clear_existing", False)

    def test_unknown_pass_treated_as_custom(self, handler):
        """An unknown pass name is treated as custom with color3f default."""
        self._setup_lop_mock(handler)

        result = handler._handle_configure_render_passes({
            "passes": ["my_fancy_pass"],
        })

        assert result["pass_count"] == 1
        p = result["passes"][0]
        assert p["name"] == "my_fancy_pass"
        assert p["source_name"] == "my_fancy_pass"
        assert p["data_type"] == "color3f"

    def test_invalid_passes_type_raises(self, handler):
        """Non-list, non-string passes raises ValueError."""
        self._setup_lop_mock(handler)

        with pytest.raises(ValueError, match="passes should be a list"):
            handler._handle_configure_render_passes({
                "passes": 42,
            })

    def test_cryptomatte_presets(self, handler):
        """Cryptomatte presets resolve correctly."""
        self._setup_lop_mock(handler)

        result = handler._handle_configure_render_passes({
            "passes": ["crypto_material", "crypto_object", "crypto_asset"],
        })

        assert result["pass_count"] == 3
        by_name = {p["name"]: p for p in result["passes"]}
        assert by_name["crypto_material"]["source_name"] == "crypto_material"
        assert by_name["crypto_material"]["data_type"] == "color4f"
        assert by_name["crypto_object"]["source_name"] == "crypto_object"
        assert by_name["crypto_asset"]["source_name"] == "crypto_asset"


def _render_vars(code):
    """The [prim, source, data type, source type] rows the pass code carries."""
    from synapse.core.parm_code import parm_code_args
    return [tuple(row) for row in parm_code_args(code)["render_vars"]]


class TestRenderPassNamesNeverBecomeCode:
    """Pass values are written into a Python LOP's code. A value outside the
    plain-name pattern is refused before any node is made; an accepted one
    travels as data (parm_code), never as code text."""

    CRAFTED = "x')\nimport os\n_=('"

    def _mock(self, handler):
        return TestConfigureRenderPasses()._setup_lop_mock(handler)

    @pytest.mark.parametrize("field", ["name", "source_name", "data_type", "source_type"])
    def test_a_crafted_value_is_refused_and_nothing_is_made(self, handler, field):
        _, parent, _ = self._mock(handler)
        spec = {"name": "x", field: self.CRAFTED}
        with pytest.raises(ValueError, match="Couldn't add the render pass"):
            handler._handle_configure_render_passes({"passes": [spec]})
        parent.createNode.assert_not_called()

    def test_a_crafted_string_pass_is_refused(self, handler):
        _, parent, _ = self._mock(handler)
        with pytest.raises(ValueError, match="Nothing was created"):
            handler._handle_configure_render_passes({"passes": [self.CRAFTED]})
        parent.createNode.assert_not_called()

    def test_accepted_values_travel_as_data(self, handler):
        import ast
        _, _, py_lop = self._mock(handler)
        handler._handle_configure_render_passes({"passes": [
            "beauty", {"name": "my pass/a", "source_name": "albedo"},
            {"name": "diff_lpe", "source_name": "C<RD>.*L'\"", "data_type": "color3f",
             "source_type": "lpe"}]})
        code = py_lop.parm.return_value.set.call_args[0][0]
        rows = _render_vars(code)
        assert rows[0][1] == "C"
        assert ("/Render/rendersettings/my_pass_a", "albedo", "color3f", "raw") in rows
        assert rows[2][1] == "C<RD>.*L'\""
        assert "C<RD>" not in code
        tree = ast.parse(code)
        assert sorted(n.names[0].name for n in tree.body if isinstance(n, ast.Import)) == [
            "base64", "hou"]


def result_check(result, key, expected):
    """Utility to check a result dict key matches expected value."""
    return result.get(key) == expected


class TestRenderAliases:
    def test_frame_alias(self):
        aliases_mod = sys.modules["synapse.core.aliases"]
        assert "frame" in aliases_mod.PARAM_ALIASES
        assert "frame_number" in aliases_mod.PARAM_ALIASES["frame"]


# ---------------------------------------------------------------------------
# Tests: _handle_safe_render
# ---------------------------------------------------------------------------

def _stat_missing_then_present(missing_calls, size=2048):
    """Path.stat() raises for the render poll, then reports the flipbook file.

    G32: the poll proves a frame by stat identity, so "the render wrote
    nothing" is modelled by a missing stat, not by Path.exists.
    """
    state = {"n": 0}

    def _stat():
        state["n"] += 1
        if state["n"] <= missing_calls:
            raise FileNotFoundError("render wrote nothing")
        return SimpleNamespace(st_size=size, st_mtime_ns=10_000 + state["n"])

    return _stat


def _stat_that_ages(size):
    """A Path.stat() stand-in whose mtime advances on every call.

    G32: the handler proves a frame by the product's identity CHANGING, so a
    stat that returns one frozen mtime models a render that wrote nothing.
    """
    ticks = itertools.count(1_000_000)

    def _stat():
        return SimpleNamespace(st_size=size, st_mtime_ns=next(ticks))

    return _stat


class TestSafeRender:
    """Tests for the safe_render handler (pre-flight validation + auto-background)."""

    def _make_handler(self):
        h = handlers_mod.SynapseHandler()
        h._bridge = MagicMock()
        return h

    def test_hard_fail_no_camera(self):
        """Pre-flight fails hard if no cameras on stage."""
        h = self._make_handler()
        # Mock _handle_get_stage_info to return no cameras
        h._handle_get_stage_info = MagicMock(return_value={"cameras": []})
        result = h._handle_safe_render({})
        assert result["passed"] is False
        assert any(c["name"] == "camera" and not c["passed"] for c in result["checks"])

    def test_passes_with_camera(self):
        """Pre-flight passes when camera exists, delegates to render."""
        h = self._make_handler()
        h._handle_get_stage_info = MagicMock(return_value={
            "cameras": ["/cameras/cam1"],
        })
        h._handle_render = MagicMock(return_value={
            "image_path": "/tmp/render.exr", "output_file": "/tmp/render.exr"})
        result = h._handle_safe_render({})
        assert result["passed"] is True
        assert "render" in result
        h._handle_render.assert_called_once()

    def test_forces_background_for_large_resolution(self):
        """Resolutions >512 auto-force background render."""
        h = self._make_handler()
        h._handle_get_stage_info = MagicMock(return_value={"cameras": ["/cameras/cam1"]})
        h._handle_render_settings = MagicMock(return_value={})
        h._handle_render = MagicMock(return_value={
            "image_path": "/tmp/render.exr", "output_file": "/tmp/render.exr"})
        result = h._handle_safe_render({
            "rop_path": "/out/karma",
            "width": 1920,
            "height": 1080,
        })
        assert result["passed"] is True
        assert result["forced_background"] is True

    def test_respects_explicit_foreground(self):
        """User-specified soho_foreground overrides auto-background."""
        h = self._make_handler()
        h._handle_get_stage_info = MagicMock(return_value={"cameras": ["/cameras/cam1"]})
        h._handle_render_settings = MagicMock(return_value={})
        h._handle_render = MagicMock(return_value={
            "image_path": "/tmp/render.exr", "output_file": "/tmp/render.exr"})
        result = h._handle_safe_render({
            "rop_path": "/out/karma",
            "soho_foreground": 1,
            "width": 1920,
            "height": 1080,
        })
        assert result["forced_background"] is False

    def test_soft_warn_unassigned_materials(self):
        """Unassigned materials produce a soft warning, not a hard fail."""
        h = self._make_handler()
        h._handle_get_stage_info = MagicMock(return_value={
            "cameras": ["/cameras/cam1"],
            "unassigned_material_prims": ["/geo/sphere"],
        })
        h._handle_render = MagicMock(return_value={
            "image_path": "/tmp/render.exr", "output_file": "/tmp/render.exr"})
        result = h._handle_safe_render({})
        assert result["passed"] is True
        mat_check = [c for c in result["checks"] if c["name"] == "materials"]
        assert len(mat_check) == 1
        assert mat_check[0]["severity"] == "soft_warn"

    def test_output_path_check_with_rop(self):
        """Output path validation runs when rop_path is given."""
        h = self._make_handler()
        h._handle_get_stage_info = MagicMock(return_value={"cameras": ["/cameras/cam1"]})
        h._handle_render_settings = MagicMock(return_value={
            "settings": {"outputimage": "/tmp/renders/test.exr"},
        })
        h._handle_render = MagicMock(return_value={"image_path": "/tmp/renders/test.exr"})
        result = h._handle_safe_render({"rop_path": "/out/karma"})
        assert result["passed"] is True
        path_checks = [c for c in result["checks"] if c["name"] == "output_path"]
        assert len(path_checks) == 1


# ---------------------------------------------------------------------------
# Tests: _handle_render_progressively
# ---------------------------------------------------------------------------

class TestRenderProgressively:
    """Tests for the render_progressively handler (3-pass pipeline)."""

    def _make_handler(self):
        h = handlers_mod.SynapseHandler()
        h._bridge = MagicMock()
        return h

    def test_three_passes_on_success(self):
        """All 3 passes complete when render + validation succeed."""
        h = self._make_handler()
        h._handle_render_settings = MagicMock(return_value={})
        h._handle_render = MagicMock(return_value={
            "image_path": "/tmp/render.exr", "output_file": "/tmp/render.exr"})
        h._handle_validate_frame = MagicMock(return_value={"valid": True, "summary": "OK"})

        result = h._handle_render_progressively({})
        assert result["success"] is True
        assert result["completed_passes"] == 3
        assert result["total_passes"] == 3
        assert result["final_image"] == "/tmp/render.exr"
        assert len(result["passes"]) == 3
        assert [p["name"] for p in result["passes"]] == ["test", "preview", "production"]

    def test_stops_on_validation_failure(self):
        """Pipeline stops after first validation failure."""
        h = self._make_handler()
        h._handle_render_settings = MagicMock(return_value={})
        h._handle_render = MagicMock(return_value={
            "image_path": "/tmp/render.exr", "output_file": "/tmp/render.exr"})
        # Test pass fails validation
        h._handle_validate_frame = MagicMock(return_value={
            "valid": False, "summary": "Black frame detected",
        })

        result = h._handle_render_progressively({})
        assert result["success"] is False
        assert result["completed_passes"] == 1
        assert result["final_image"] is None
        assert result["passes"][0]["status"] == "failed"

    def test_stops_on_render_failure(self):
        """Pipeline stops if render itself throws."""
        h = self._make_handler()
        h._handle_render_settings = MagicMock(return_value={})
        h._handle_render = MagicMock(side_effect=RuntimeError("Render crashed"))

        result = h._handle_render_progressively({})
        assert result["success"] is False
        assert result["completed_passes"] == 1
        assert result["passes"][0]["status"] == "failed"
        assert "crashed" in result["passes"][0]["validation"]["summary"].lower()

    def test_no_output_image_fails(self):
        """Render returning no image_path fails the pass."""
        h = self._make_handler()
        h._handle_render_settings = MagicMock(return_value={})
        h._handle_render = MagicMock(return_value={})

        result = h._handle_render_progressively({})
        assert result["success"] is False
        assert result["passes"][0]["status"] == "failed"

    def test_validation_exception_treated_as_pass(self):
        """If validate_frame throws (e.g., no OIIO), treat as passed with warning."""
        h = self._make_handler()
        h._handle_render_settings = MagicMock(return_value={})
        h._handle_render = MagicMock(return_value={
            "image_path": "/tmp/render.exr", "output_file": "/tmp/render.exr"})
        h._handle_validate_frame = MagicMock(side_effect=ImportError("No OIIO"))

        result = h._handle_render_progressively({})
        assert result["success"] is True
        assert result["completed_passes"] == 3
        for p in result["passes"]:
            assert p["status"] == "passed"

    def test_custom_resolution_and_samples(self):
        """Custom production resolution and samples are passed through."""
        h = self._make_handler()
        h._handle_render_settings = MagicMock(return_value={})
        h._handle_render = MagicMock(return_value={
            "image_path": "/tmp/render.exr", "output_file": "/tmp/render.exr"})
        h._handle_validate_frame = MagicMock(return_value={"valid": True})

        result = h._handle_render_progressively({
            "resolution": [3840, 2160],
            "samples": 128,
        })
        assert result["success"] is True
        prod_pass = result["passes"][2]
        assert prod_pass["resolution"] == "3840x2160"
        assert prod_pass["samples"] == 128


# ---------------------------------------------------------------------------
# Tests: handler_helpers — _suggest_prim_paths
# ---------------------------------------------------------------------------

class TestSuggestPrimPaths:
    """Tests for _suggest_prim_paths in handler_helpers."""

    def setup_method(self):
        helpers_path = Path(__file__).resolve().parent.parent / "python" / "synapse" / "server" / "handler_helpers.py"
        if "synapse.server.handler_helpers" not in sys.modules:
            spec = importlib.util.spec_from_file_location("synapse.server.handler_helpers", helpers_path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["synapse.server.handler_helpers"] = mod
            spec.loader.exec_module(mod)
        self.helpers = sys.modules["synapse.server.handler_helpers"]

    def test_returns_empty_for_none_stage(self):
        assert self.helpers._suggest_prim_paths(None, "/foo") == ""

    def test_returns_empty_for_empty_path(self):
        stage = MagicMock()
        stage.Traverse.return_value = []
        assert self.helpers._suggest_prim_paths(stage, "") == ""

    def test_suggests_similar_paths(self):
        prim1 = MagicMock()
        prim1.GetPath.return_value = "/scene/rubbertoy/geo"
        prim2 = MagicMock()
        prim2.GetPath.return_value = "/scene/rubbertoy/geo/shape"
        stage = MagicMock()
        stage.Traverse.return_value = [prim1, prim2]

        result = self.helpers._suggest_prim_paths(stage, "/scene/rubbertoy/geo/shap")
        assert "Similar prims:" in result
        assert "/scene/rubbertoy/geo/shape" in result

    def test_deterministic_ordering(self):
        """Same inputs produce same order (He2025 determinism)."""
        prims = []
        for path in ["/a/b", "/a/c", "/a/d"]:
            p = MagicMock()
            p.GetPath.return_value = path
            prims.append(p)
        stage = MagicMock()
        stage.Traverse.return_value = prims

        r1 = self.helpers._suggest_prim_paths(stage, "/a/b")
        r2 = self.helpers._suggest_prim_paths(stage, "/a/b")
        assert r1 == r2

    def test_respects_max_suggestions(self):
        prims = []
        for i in range(10):
            p = MagicMock()
            p.GetPath.return_value = f"/scene/geo{i}"
            prims.append(p)
        stage = MagicMock()
        stage.Traverse.return_value = prims

        result = self.helpers._suggest_prim_paths(stage, "/scene/geo5", max_suggestions=2)
        if result:
            paths = result.replace(" Similar prims: ", "").split(", ")
            assert len(paths) <= 2


# ---------------------------------------------------------------------------
# Tests: handler_helpers — _render_diagnostic_checklist
# ---------------------------------------------------------------------------

class TestRenderDiagnosticChecklist:
    """Tests for _render_diagnostic_checklist in handler_helpers."""

    def setup_method(self):
        self.helpers = sys.modules["synapse.server.handler_helpers"]

    def test_none_node_returns_all_false(self):
        result = self.helpers._render_diagnostic_checklist(None)
        assert all(v is False for v in result.values())

    def test_camera_detected(self):
        node = MagicMock()
        cam_parm = MagicMock()
        cam_parm.eval.return_value = "/cameras/cam1"
        node.parm.side_effect = lambda name: cam_parm if name == "camera" else None
        node.type.return_value = None
        result = self.helpers._render_diagnostic_checklist(node)
        assert result["camera_set"] is True

    def test_output_path_detected(self):
        node = MagicMock()
        pic_parm = MagicMock()
        pic_parm.eval.return_value = "/tmp/renders/test.exr"
        node.parm.side_effect = lambda name: pic_parm if name == "picture" else None
        node.type.return_value = None
        result = self.helpers._render_diagnostic_checklist(node)
        # output_path_exists depends on actual filesystem — just check the key exists
        assert "output_path_exists" in result


class TestRenderPassOrdinaryValuesUnchanged:
    """Ordinary and real-world values are accepted after the quoting fix, and
    each lands in the generated code as the same literal the unquoted code
    wrote, so the stage it builds is unchanged."""

    SOURCES = ["C", "Ci", "N", "P", "depth", "direct_diffuse", "albedo",
               "lpe:C<RD>.*L", "C<TD>[LO]", "lpe:C.*", "lpe:CV.*L", "lpe:C<RS>[LO]",
               "primvars:Cd", "Cf+Af"]

    @pytest.mark.parametrize("source", SOURCES)
    def test_a_real_source_is_accepted_and_written_as_before(self, handler, source):
        _, _, py_lop = TestConfigureRenderPasses()._setup_lop_mock(handler)
        source_type = "lpe" if "<" in source or source.startswith("lpe:") else "raw"
        result = handler._handle_configure_render_passes({"passes": [
            {"name": "aov_1", "source_name": source, "data_type": "color3f",
             "source_type": source_type}]})
        assert result["passes"][0]["source_name"] == source
        code = py_lop.parm.return_value.set.call_args[0][0]
        assert _render_vars(code) == [
            ("/Render/rendersettings/aov_1", source, "color3f", source_type)]

    @pytest.mark.parametrize("data_type", ["color3f", "color4f", "float", "float2",
                                           "float3", "normal3f", "point3f", "vector3f", "int"])
    def test_every_common_data_type_is_accepted(self, handler, data_type):
        _, _, py_lop = TestConfigureRenderPasses()._setup_lop_mock(handler)
        handler._handle_configure_render_passes({"passes": [
            {"name": "aov_1", "source_name": "N", "data_type": data_type}]})
        assert _render_vars(py_lop.parm.return_value.set.call_args[0][0])[0][2] == data_type

    def test_every_preset_still_builds(self, handler):
        _, _, py_lop = TestConfigureRenderPasses()._setup_lop_mock(handler)
        presets = ["beauty", "diffuse", "direct_diffuse", "indirect_diffuse", "specular",
                   "direct_specular", "indirect_specular", "emission", "sss", "normal",
                   "depth", "position", "albedo", "motion", "crypto_material",
                   "crypto_object", "crypto_asset"]
        result = handler._handle_configure_render_passes({"passes": presets})
        assert result["pass_count"] == len(presets)
        code = py_lop.parm.return_value.set.call_args[0][0]
        prims = [r[0] for r in _render_vars(code)]
        for name in presets:
            assert f"/Render/rendersettings/{name}" in prims

    @pytest.mark.parametrize("name,prim", [("My Pass", "My_Pass"), ("fx/smoke", "fx_smoke"),
                                           ("aov2", "aov2")])
    def test_spaces_and_slashes_in_a_pass_name_still_become_underscores(self, handler, name, prim):
        _, _, py_lop = TestConfigureRenderPasses()._setup_lop_mock(handler)
        handler._handle_configure_render_passes({"passes": [{"name": name, "source_name": "C"}]})
        rows = _render_vars(py_lop.parm.return_value.set.call_args[0][0])
        assert rows[0][0] == f"/Render/rendersettings/{prim}"

    @pytest.mark.parametrize("name", ["my-pass", "crypto.obj", "a:b"])
    def test_a_name_that_is_no_prim_name_is_refused_up_front(self, handler, name):
        """Before the fix these built a LOP whose cook failed on an invalid
        prim name; now nothing is made."""
        _, parent, _ = TestConfigureRenderPasses()._setup_lop_mock(handler)
        with pytest.raises(ValueError, match="pass name"):
            handler._handle_configure_render_passes({"passes": [{"name": name, "source_name": "C"}]})
        parent.createNode.assert_not_called()
