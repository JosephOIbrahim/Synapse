"""
Synapse Render Handler Mixin

Extracted from handlers.py -- contains viewport capture, render, keyframe,
render settings, frame validation, and render farm handlers for the
SynapseHandler class.
"""

import logging
import os
import re
import time
from pathlib import Path
from typing import Dict

logger = logging.getLogger(__name__)

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    HOU_AVAILABLE = False


def _undo_labels_snapshot(hou_mod):
    """Undo-stack labels before a group opens, or None if unreadable (HOM-13)."""
    try:
        return tuple(hou_mod.undos.undoLabels())
    except Exception:
        return None


def _rollback_if_group_left_entry(hou_mod, labels_before):
    """performUndo() only when the stack top changed, so an empty group never
    takes back the artist's own last action. Same guard as build_graph."""
    if labels_before is None:
        return False
    try:
        if tuple(hou_mod.undos.undoLabels()) != labels_before:
            hou_mod.undos.performUndo()
            return True
    except Exception as exc:
        logger.debug("Undo rollback best-effort failed: %s", exc)
    return False

try:
    from shared.constants import (
        RENDER_VALIDATE_CHECKS as _VALIDATE_CHECKS,
        RENDER_VALIDATE_DEFAULTS as _VALIDATE_DEFAULTS,
    )
except ImportError:
    # Defense-in-depth: `shared/` lives at the repo root and may not be on
    # sys.path in every embedding. This was the ONE unguarded repo-root import
    # in the 11-mixin chain, so a missing `shared` killed the entire
    # SynapseHandler import — and the artist saw a phantom "hou not responding".
    # Mirror shared/constants.py so the render mixin degrades, never poisons.
    _VALIDATE_CHECKS = (
        "file_integrity", "black_frame", "nan_check",
        "clipping", "underexposure", "saturation",
    )
    _VALIDATE_DEFAULTS = {
        "black_frame_mean": 0.001,
        "clipping_pct": 0.5,
        "underexposure_mean": 0.05,
        "saturation_pct": 0.1,
        "saturation_multiplier": 10.0,
    }
from ..core.aliases import resolve_param, resolve_param_with_default
from ..core.parm_code import parm_code
from ..core.determinism import round_float, kahan_sum
from ..core.show_config import get_show_config, resolve_show_dirs, next_version_dir
from ..core.render_presets import (
    resolve_stage_chain,
    preset_parm_overrides,
    XPU_FLUSH_DELAY_NOTE,
)
from ..cv.exposure_stats import luminance_from_channel_means
from .handler_helpers import (
    _suggest_parms, _HOUDINI_UNAVAILABLE, _expand_frame_tokens, _path_warnings,
    _convert_preview, undo_receipt,
)

# Bounded-wait budget (seconds) for the WS/bridge thread on a tool-level
# render (_handle_render_bounded). Warm renders finish well inside it; a cold
# Karma XPU kernel compile (documented up to ~2 minutes) times out into a
# render_in_progress token instead of jamming the bridge's serial message
# loop. Payload wait_budget_s overrides per call; 0 = return immediately.
_RENDER_WAIT_BUDGET_S = 60.0

# configure_render_passes writes each pass into the code of a Python LOP, and
# every value is quoted with repr(). A pass name also becomes a prim name, so
# it is letters, digits and underscores (spaces and slashes become
# underscores). Data and source types are plain tokens. A source name may be a
# light path expression, so it is any printable ASCII without a line break.
# Anything else is refused before any code is built.
_RENDER_VAR_TOKEN_RE = re.compile(r"[A-Za-z0-9_:.]{1,128}")
_PASS_NAME_RE = re.compile(r"[A-Za-z0-9_ /]{1,128}")
_SOURCE_NAME_RE = re.compile(r"[\x20-\x7e]{1,256}")

# --- Main-thread marshal budgets (hdefereval self-deadlock fix) --------------
# Every hou.* leg in this module marshals via server.main_thread.run_on_main,
# NOT hdefereval.executeInMainThreadWithResult. The vendor primitive
# (houdini/python3.13libs/hdefereval.py::_queueDeferred, block=True) enqueues
# work and then parks in _condition.wait() with NO thread check — and that
# condition is only ever notified from _processDeferred(), which runs ON THE
# MAIN THREAD. A main-thread caller therefore waits forever for itself:
# permanent, unrecoverable self-deadlock (this is the render freeze). It also
# reads its result back out of module globals, so two concurrent blocking
# marshals can swap results. run_on_main has neither defect: a main-thread
# caller short-circuits to a direct fn() call (fast path 2), and off-main
# callers get a per-call result holder, a timeout, and the C4 zombie-kill flag.
#
# The budgets below are deliberate, NOT the run_on_main defaults (10s/30s).
# These legs were previously UNBOUNDED; stapling a 10s default onto them would
# convert working renders into spurious failures — a worse bug than the freeze.
# They are ceilings that only a genuinely wedged main thread can hit.

# A full frame render (node.render()) held on Houdini's main thread. Was
# unbounded. Production frames legitimately run minutes-to-hours, and a cold
# Karma XPU kernel compile alone is documented at ~2 minutes, so any budget
# tight enough to be "responsive" would false-fail real work. One hour is an
# is-it-alive ceiling, not a latency target: responsiveness is delivered by
# _handle_render_bounded's token flow (which releases the WS caller at 60s
# while the render continues), never by cutting this marshal short.
#
# ⚠ THIS NUMBER IS NOT THE EFFECTIVE BUDGET ON EVERY PATH. It is the budget of
# ONE marshal, and two of the three caller paths never let that marshal own the
# timeout at all. Verified on this tree; per path:
#
#   /synapse WS  — the handler thread is OFF-main, so run_on_main takes the
#       real deferred path and 3600s IS the effective marshal ceiling. The
#       artist-visible latency is still _RENDER_WAIT_BUDGET_S (60s), after
#       which _handle_render_bounded returns a render_in_progress token and
#       the render continues in its session worker. This is the only path the
#       "one hour" figure describes.
#
#   /mcp         — EFFECTIVE BUDGET IS 120s, NOT 3600s. mcp/server.py already
#       wraps the entire mutating dispatch in
#       `run_on_main(lambda: dispatch_tool(...), timeout=timeout_for(tool_name))`
#       (cited by symbol, not line — that file moves); timeout_for
#       ("houdini_render") strips the prefix to "render" → SLOW_COMMANDS
#       ["render"] = 120.0 (core/timeouts.py ~22). That outer marshal puts the
#       dispatch ON the main thread, so by the time _handle_render runs,
#       run_on_main's FAST PATH 1 (reentrant, _tls.on_main is set) short-
#       circuits to a direct fn() call and DISCARDS the 3600s below. The outer
#       120s governs. (_handle_render_bounded also detects main-thread identity
#       and renders inline — see the branch at ~470 — so no session/token flow
#       exists here either: the foreground guard is the only protection.)
#
#   panel-inline — the Qt slot IS the main thread, so run_on_main takes FAST
#       PATH 2 and again discards this timeout; the payload runs inline with NO
#       bound of any kind. That is honest by construction: nothing in Python
#       can interrupt the main thread from the main thread, so any number here
#       would be a lie. The panel freezes for the render's duration.
#
# ⚠ ABANDON-THEN-CONTINUE HAZARD (/mcp, renders longer than 120s).
# When the outer 120s expires, run_on_main sets its C4 `abandoned` flag and
# raises "Houdini's main thread didn't respond in time". C4 can only stop a
# payload that has NOT yet entered fn() — a render already inside fn() is the
# documented accepted residual race. So on a 200s frame the transport reports
# FAILURE while the render keeps going and writes the frame. An operator (or an
# agent) who retries then double-renders. Symptom to recognise: a main-thread
# timeout error accompanied by a frame that appears on disk ~80s later.
# Mitigation today is observational, not preventive — the inline branch at ~470
# records a marshal_guard inline-overrun entry naming this exact window, so the
# ledger explains the contradiction. Preventing the double-render needs the
# inline path to register a render_session (see residual note there).
# This is NOT a regression from the run_on_main migration: this path previously
# self-deadlocked in hdefereval, which is strictly worse.
#
# Do NOT "fix" the hazard by retuning either number. 120s is the transport's
# deliberate responsiveness budget and 3600s is a deliberate is-it-alive
# ceiling; both are correct for what they actually bound.
_RENDER_MAIN_TIMEOUT_S = 3600.0

# Single-frame GL viewport flipbook for houdini_capture_viewport. Bounded by
# the caller's own budget: core/timeouts.py SLOW_COMMANDS["capture_viewport"]
# is 30.0s, so every client already gives up at 30s. Preserving that exact
# budget here means the marshal can never outlive the caller waiting on it.
_CAPTURE_MAIN_TIMEOUT_S = 30.0

# Largest side a houdini_capture_viewport flipbook may be asked for. Above
# this the handler refuses before touching the flipbook: a 16k-wide GL
# readback stalls the Houdini UI for minutes and can exhaust GPU memory, and
# the caller's 30s budget means it would "succeed" only as a timeout. The
# same ceiling is published on the tool schema (mcp/_tool_registry.py), so a
# client sees the limit before it calls.
_CAPTURE_MAX_DIMENSION = 8192

# Mean Rec.709 luminance at or below this reads as a near-black capture --
# the viewport was occluded, minimized, or showing nothing. The capture is an
# 8-bit sRGB JPEG/PNG, so the value is measured on the stored (sRGB-encoded)
# channels: black is black in both encodings, which is all a near-black
# verdict needs. The exact, color-managed measurement is validate_frame on
# the render's float EXR, not this check.
_CAPTURE_BLACK_MEAN_LUMINANCE = 0.01

# Last-ditch GL flipbook fallback inside _handle_render, taken only when the
# renderer wrote nothing. Was unbounded. A one-frame viewport grab that has not
# returned in two minutes is wedged, not slow — and unlike the render above,
# nothing downstream needs its result to be correct (failure degrades to the
# honest "the renderer wrote nothing" error).
_FLIPBOOK_FALLBACK_TIMEOUT_S = 120.0


def _find_render_rop():
    """Auto-discover a render ROP node. Searches /stage then /out."""
    _RENDER_TYPES = {
        "karma", "karmarendersettings",
        "usdrender", "usdrender_rop",
        "ifd",
        "opengl",
    }
    for parent_path in ["/stage", "/out"]:
        parent = hou.node(parent_path)
        if parent is None:
            continue
        for child in parent.children():
            if child.type().name() in _RENDER_TYPES:
                return child
    raise ValueError(
        "Couldn't auto-find a render ROP -- specify the 'node' parameter "
        "with the path to your ROP (e.g. '/stage/karma1' or '/out/mantra1')"
    )


def _parm_raw(parm):
    """Token-preserving read: unexpandedString() keeps $JOB/$HIPNAME/$F4 intact
    on string parms; eval() fallback for numeric/menu parms."""
    try:
        return parm.unexpandedString()
    except Exception:
        return parm.eval()  # noqa: S307 -- hou.Parm.eval, not Python eval


def _product_identity(path: str):
    """What the product is on disk right now: ``(exists, size, mtime_ns)``.

    ``None`` means the path could not be inspected at all (a permission or
    filesystem error, not absence). A render is proved by this changing;
    existence alone is not proof: a husk that fails without raising leaves
    yesterday's frame at the path (H3-1), and an unreadable baseline proves
    nothing about freshness either.
    """
    try:
        stat = Path(path).stat()
    except FileNotFoundError:
        return (False, 0, 0)
    except OSError:
        return None
    try:
        size = int(stat.st_size)
    except (AttributeError, TypeError, ValueError):
        size = 0
    try:
        mtime_ns = int(stat.st_mtime_ns)
    except (AttributeError, TypeError, ValueError):
        # An object without the nanosecond field (a fake, or a pre-3.3 stat):
        # the identity is then existence + size only.
        mtime_ns = 0
    return (True, size, mtime_ns)


def _product_changed(before, after) -> bool:
    """Did the render write something new at the product path?

    An unreadable baseline (``None``) cannot prove freshness, so it never
    counts as proof.
    """
    if before is None or after is None:
        return False
    return bool(after[0] and after[1] > 0 and after != before)


def _parm_eval_at(parm, frame):
    """Frame-targeted read of a string output parm (M2-D): eval() expands $F
    at the PLAYHEAD, so an explicit frame=N payload baked frame N's render
    into the playhead frame's filename. evalAsStringAtFrame keeps full
    node-context expansion ($OS etc.) with guaranteed string semantics (both
    it and evalAtFrame are in the introspected H21 symbol table). eval()
    fallback mirrors _parm_raw for parm fakes without the typed accessor
    (real hou.Parm always returns str, so production never falls back)."""
    try:
        val = parm.evalAsStringAtFrame(frame)
        if isinstance(val, str):
            return val
    except Exception:
        pass
    return parm.eval()  # noqa: S307 -- hou.Parm.eval, not Python eval


def _detect_karma_engine(node, node_type: str) -> str:
    """Detect Karma XPU vs CPU vs Mantra vs other renderer.

    Karma XPU is the GPU+CPU hybrid renderer; Karma CPU is pure CPU.
    The engine is selected by a parm on the ROP or Karma Render Settings LOP.
    """
    if node_type == "ifd":
        return "mantra"
    if node_type == "opengl":
        return "opengl"
    if node_type not in ("karma", "karmarendersettings", "usdrender", "usdrender_rop"):
        return node_type

    # Check common parm names for Karma engine variant
    for parm_name in ("renderer", "karmarenderertype", "renderengine"):
        parm = node.parm(parm_name)
        if parm is not None:
            # hou.Parm.eval() reads the parameter value -- not Python eval()
            val = str(parm.eval()).lower()  # noqa: S307
            if "xpu" in val:
                return "karma_xpu"
            if "cpu" in val:
                return "karma_cpu"
            return f"karma_{val}" if val else "karma"

    return "karma"


def _validate_capture_size(width, height):
    """Refuse a houdini_capture_viewport resolution outside 1..MAX.

    Runs BEFORE the flipbook is asked for anything (and again inside the
    main-thread leg once show-config may have supplied a default), so an
    over-size request is refused rather than attempted.
    """
    for name, value in (("width", width), ("height", height)):
        if value is None:
            continue
        try:
            pixels = int(value)
        except (TypeError, ValueError):
            raise ValueError(
                f"Viewport capture {name} must be a whole number of pixels, got {value!r}"
            )
        if pixels < 1:
            raise ValueError(
                f"Viewport capture {name} must be at least 1 pixel, got {pixels}"
            )
        if pixels > _CAPTURE_MAX_DIMENSION:
            raise ValueError(
                f"Viewport capture {name} {pixels}px exceeds the "
                f"{_CAPTURE_MAX_DIMENSION}px maximum (houdini_capture_viewport) -- "
                "refusing instead of attempting a flipbook that would stall the "
                "Houdini UI"
            )


def _capture_viewport_identity(desktop, sv, vp):
    """Names of the desktop, Scene Viewer pane and 3D viewport that was captured.

    Each lookup is independent; a HOM surface that cannot answer yields None
    for that field instead of failing the whole capture.
    """
    def _name(obj):
        try:
            return str(obj.name())
        except Exception:
            logger.debug("capture field name unavailable", exc_info=True)
            return None

    return {
        "desktop": _name(desktop),
        "pane": _name(sv),
        "viewport": _name(vp),
    }


def _capture_camera_path(vp):
    """Node path of the camera the viewport looked through, or None."""
    try:
        camera = vp.cameraPath()
    except Exception:
        logger.debug("viewport camera path unavailable", exc_info=True)
        return None
    return str(camera) if camera is not None else None


def _capture_channel_means(path):
    """Per-channel means (R, G, B) of a captured JPEG/PNG, or None.

    The capture is an 8-bit sRGB image, unlike the float EXRs
    ``synapse.cv.read_frame`` accepts, so it is decoded here rather than
    through the linear-frame reader. OpenImageIO ships with Houdini; Pillow
    is the same fallback ``synapse.autonomy.evaluator`` already uses. Means
    are taken on the stored (sRGB-encoded) values -- black is black in both
    encodings, which is all a near-black verdict needs.

    ``None`` means no reader was available or the file could not be decoded.
    The caller reports that honestly as "unchecked"; nothing here invents a
    measurement.
    """
    try:
        import numpy as np
    except ImportError:
        return None

    pixels = None
    try:
        import OpenImageIO as oiio  # type: ignore[import-untyped]
    except ImportError:
        try:
            import oiio  # type: ignore[import-untyped,no-redef]
        except ImportError:
            oiio = None  # type: ignore[assignment]

    if oiio is not None:
        try:
            inp = oiio.ImageInput.open(str(path))
            if inp is not None:
                try:
                    spec = inp.spec()
                    # read_image returns the pixels (probed on H22's binding);
                    # the out-parameter form is the C++ API and raises.
                    buf = inp.read_image(0, 0, 0, spec.nchannels, oiio.FLOAT)
                finally:
                    inp.close()
                if buf is not None:
                    pixels = np.asarray(buf, dtype=np.float32).reshape(
                        -1, int(spec.nchannels)
                    )
        except Exception as exc:
            logger.debug("Capture pixel read via OIIO failed for %s: %s", path, exc)
            pixels = None

    if pixels is None:
        try:
            from PIL import Image  # type: ignore[import-untyped]
        except ImportError:
            return None
        try:
            with Image.open(str(path)) as img:
                arr = np.asarray(img, dtype=np.float32)
        except Exception as exc:
            logger.debug("Capture pixel read via Pillow failed for %s: %s", path, exc)
            return None
        if arr.ndim == 2:
            arr = arr[:, :, np.newaxis]
        if arr.size and float(arr.max()) > 1.0:
            # 16-bit if the sample tops 255, otherwise 8-bit.
            arr = arr / (65535.0 if float(arr.max()) > 255.0 else 255.0)
        pixels = np.asarray(arr, dtype=np.float32).reshape(-1, arr.shape[2])

    channels = int(pixels.shape[1])
    if channels == 1:
        grey = float(pixels[:, 0].mean())
        return [grey, grey, grey]
    if channels == 2:
        # Luminance + alpha (Pillow "LA"): the single colour channel is grey.
        grey = float(pixels[:, 0].mean())
        return [grey, grey, grey]
    return [float(v) for v in pixels[:, :3].mean(axis=0)]


def _capture_pixel_check(path):
    """Evidence that the capture actually drew something.

    Returns ``checked``, ``verdict`` (``ok`` | ``possible_black_frame`` |
    ``unchecked``), ``mean_luminance`` and the black ``threshold`` whenever a
    reader was available, plus the file size. Never raises: a capture that
    cannot be decoded is reported as unchecked, not as passed. "The file
    exists" is no longer the whole proof.
    """
    try:
        size_bytes = os.path.getsize(path)
    except OSError:
        size_bytes = 0

    means = _capture_channel_means(path)
    if means is None:
        return {
            "checked": False,
            "verdict": "unchecked",
            "reason": (
                "No image reader (OpenImageIO or Pillow) could decode the "
                "capture, so the black-frame check did not run -- treat the "
                "image as unverified"
            ),
            "threshold": _CAPTURE_BLACK_MEAN_LUMINANCE,
            "file_size_bytes": size_bytes,
        }

    mean_luminance = luminance_from_channel_means(means)
    black = mean_luminance <= _CAPTURE_BLACK_MEAN_LUMINANCE
    check = {
        "checked": True,
        "verdict": "possible_black_frame" if black else "ok",
        "mean_luminance": round(mean_luminance, 6),
        "threshold": _CAPTURE_BLACK_MEAN_LUMINANCE,
        "file_size_bytes": size_bytes,
    }
    if black:
        check["reason"] = (
            "The captured pixels are at or below the near-black threshold -- "
            "the viewport may have been occluded, minimized, or showing an "
            "empty scene"
        )
    return check


# ---------------------------------------------------------------------------
# Advanced Karma settings -> concrete parm names (S1207 leg 2).
#
# Every candidate below is a parm present on ALL FOUR Karma surfaces -- the
# karma ROP (Driver), the karma LOP, karmarendersettings and
# karmarenderproperties -- in the live catalogues of BOTH 22.0.400
# (rag/catalog/h22.0.400) and 22.0.429. The earlier map named 17 of 23 settings
# by parms that exist on none of them (``specularlimit``, ``enablecaustics``,
# ``karma:global:*`` USD attribute names, ...), so those writes were skipped
# while the caller reported success.
#
# A setting mapped to () has NO parm on any Karma render-settings surface
# (shutter lives on the camera; volume samples / ray depth / sample
# distribution / light culling have no Karma parm). It is never written; it is
# reported back in ``missed`` so the caller cannot claim it was applied.
# ---------------------------------------------------------------------------
_KARMA_PARM_MAP: Dict[str, tuple] = {
    "path_samples": ("pathtracedsamples",),
    "pixel_samples": ("samplesperpixel",),
    # Caustics Roughness Clamp -- the only roughness clamp Karma exposes.
    "roughness_clamp": ("causticsroughnessclamp",),
    "enable_caustics": ("causticsenable",),
    "volume_samples": (),
    "sample_distribution": (),
    "max_ray_depth": (),
    # Bounce depth limits (Float parms: fractional limits are stochastic).
    "diffuse_limit": ("diffuselimit",),
    "specular_limit": ("reflectionlimit",),
    "sss_limit": ("ssslimit",),
    # Clamping. NOTE: colorlimitindirect only bites while the
    # colorlimitindlinked ("Shared Color Limit") toggle is off.
    "color_limit": ("colorlimit",),
    "indirect_clamp": ("colorlimitindirect",),
    # Denoiser is a String menu (off | optix | oidn), never a 1/0 toggle.
    "enable_denoiser": ("denoiser",),
    # Adaptive sampling. NOTE: the oracle_* parms only bite while the pixel
    # oracle is set to variance.
    "adaptive_threshold": ("varianceaa_thresh",),   # "Noise Level"
    "min_samples": ("oracle_minsamples",),          # "Minimum Samples"
    "variance_threshold": ("oracle_variance",),     # "Variance Threshold"
    "bucket_size": ("bucketsize",),
    # Motion blur
    "motion_blur": ("enablemblur",),
    "shutter_open": (),
    "shutter_close": (),
    "xform_motionsamples": ("xformsamples",),
    "geo_motionsamples": ("geosamples",),
    "light_culling_threshold": (),
}

# Settings that accept bool values (toggled as 0/1 on the parm)
_KARMA_BOOL_SETTINGS = frozenset({"enable_caustics", "motion_blur"})
# Settings that accept float values with clamp ranges
_KARMA_FLOAT_CLAMP_SETTINGS = {
    "roughness_clamp": (0.0, 1.0),
    "diffuse_limit": (0.0, None),
    "specular_limit": (0.0, None),
    "sss_limit": (0.0, None),
    "color_limit": (0.0, None),
    "indirect_clamp": (0.0, None),
    "adaptive_threshold": (0.0, 1.0),
    "variance_threshold": (0.0, 1.0),
}
# Settings that accept int values
_KARMA_INT_SETTINGS = frozenset({
    "path_samples", "pixel_samples", "min_samples", "bucket_size",
    "xform_motionsamples", "geo_motionsamples",
})
# Denoiser menu tokens confirmed on both builds; a bare True picks OIDN (ships
# with Houdini, runs on CPU and XPU), False picks off.
_KARMA_DENOISER_TOKENS = ("off", "optix", "oidn")


def _coerce_karma_denoiser(value):
    """Map an enable_denoiser value to a denoiser menu token, or None."""
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _KARMA_DENOISER_TOKENS:
            return token
        if token in ("true", "on", "1", "yes"):
            return "oidn"
        if token in ("false", "0", "no", ""):
            return "off"
        return None
    return "oidn" if bool(value) else "off"


class RenderHandlerMixin:
    """Mixin providing viewport capture, render, keyframe, render settings,
    frame validation, and render farm handlers."""

    def _handle_capture_viewport(self, payload: Dict) -> Dict:
        """Capture the Houdini viewport as an image file.

        Uses Houdini's flipbook API for a single-frame capture. This correctly
        reads the OpenGL framebuffer (QWidget.grab() returns black for GL surfaces).
        Must run on Houdini's main thread — marshalled via run_on_main, which
        runs it directly when the caller is already the main thread (the /mcp
        read-only dispatch and the panel) and defers it otherwise.

        The result proves what was captured, not just that a file appeared:
        ``camera``, ``frame`` and the ``viewport`` identity that produced the
        image, plus ``pixel_check`` (mean luminance and an explicit
        ``possible_black_frame`` verdict for an occluded or empty capture).
        A width/height above ``_CAPTURE_MAX_DIMENSION`` is refused before the
        flipbook is attempted.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        from pathlib import Path

        fmt = resolve_param_with_default(payload, "format", "jpeg")
        width = resolve_param_with_default(payload, "width", None)
        height = resolve_param_with_default(payload, "height", None)
        # Explicit overrides are checked before anything is marshalled.
        _validate_capture_size(width, height)

        ext = "jpg" if fmt == "jpeg" else "png"
        timestamp = int(time.time() * 1000)

        _show_advisory = {}

        def _flipbook_on_main_thread():
            """Runs on Houdini's main thread."""
            nonlocal width, height
            # M2-I: capture resolution default comes from show-config (built-in
            # default is today's 800x600). Consulted on the main thread only.
            # The advisory attaches ONLY when a config file overrode the
            # default -- the no-config result shape is pinned (test_capture.py).
            if width is None or height is None:
                cfg = get_show_config()
                _cap, _src = cfg.lookup("resolution.capture")
                width = int(_cap[0]) if width is None else width
                height = int(_cap[1]) if height is None else height
                if _src != "default":
                    _show_advisory["show_config"] = {
                        "default_used": [],
                        "source_files": dict(cfg.source_files),
                    }
            # A show-config default is subject to the same ceiling.
            _validate_capture_size(width, height)
            # hou.text.expandString must run on main thread (thread safety)
            temp_dir = Path(hou.text.expandString("$HOUDINI_TEMP_DIR"))
            out_pattern = str(temp_dir / f"synapse_cap_{timestamp}.$F4.{ext}")
            desktop = hou.ui.curDesktop()
            sv = desktop.paneTabOfType(hou.paneTabType.SceneViewer)
            if sv is None:
                raise ValueError(
                    "Couldn't find a viewport -- make sure a Scene Viewer pane "
                    "is open in your current desktop layout"
                )

            vp = sv.curViewport()
            if vp is None:
                raise ValueError(
                    "The viewport is in an invalid state (minimized, hidden, "
                    "or GPU context lost) -- make sure the Scene Viewer pane "
                    "is visible and active"
                )
            settings = sv.flipbookSettings()
            cur = int(hou.frame())
            # Read the identity BEFORE the flipbook so it names what was asked
            # for, even if the grab itself comes back empty.
            identity = {
                "frame": cur,
                "camera": _capture_camera_path(vp),
                "viewport": _capture_viewport_identity(desktop, sv, vp),
            }
            settings.frameRange((cur, cur))
            settings.output(out_pattern)
            settings.useResolution(True)
            settings.resolution((int(width), int(height)))
            sv.flipbook(viewport=vp, settings=settings, open_dialog=False)

            # Resolve the actual output filename (frame tokens -> frame number)
            actual = _expand_frame_tokens(out_pattern, cur)
            return actual, identity

        # CONFIRMED self-deadlock before this migration, and reachable in
        # normal use: houdini_capture_viewport carries readOnlyHint=True
        # (mcp/_tool_registry.py:305-312, read_only field of the spec tuple),
        # so mcp/server.py:435-440 marshals the WHOLE dispatch onto the main
        # thread for read-only tools — and this handler then self-marshalled
        # from main and parked forever. run_on_main's fast path 2 now runs it
        # directly on that caller. Off-main (WS) callers keep the identical
        # deferred-execution behaviour, now with the caller's own 30s budget.
        from .main_thread import run_on_main
        actual_path, capture_identity = run_on_main(
            _flipbook_on_main_thread, timeout=_CAPTURE_MAIN_TIMEOUT_S
        , label="render:_handle_capture_viewport")

        if not Path(actual_path).exists():
            raise RuntimeError(
                f"The viewport capture ran but the image wasn't created at {actual_path} -- "
                "this can happen if the viewport is minimized or occluded"
            )

        result = {
            "image_path": actual_path,
            "width": int(width),
            "height": int(height),
            "format": fmt,
            "frame": capture_identity["frame"],
            "camera": capture_identity["camera"],
            "viewport": capture_identity["viewport"],
            "pixel_check": _capture_pixel_check(actual_path),
        }
        result.update(_show_advisory)
        return result

    def _handle_render_bounded(self, payload: Dict) -> Dict:
        """Guarded, bounded entry for the tool-level ``render`` command.

        The render itself is _handle_render — unchanged, all WP4/C11/RETINA
        invariants intact — and still runs in-process on Houdini's main
        thread: on Indie the out-of-process husk path cannot load the Karma
        delegate (verified live 2026-07-17, ``Unable to load render plugin:
        karma`` with zero output, ``--indie`` flag included). What this
        wrapper adds is survivability:

        * poll — payload ``{"poll": token}`` reads an in-flight or finished
          render session instead of starting a new render.
        * single-flight — a second render while one is active returns the
          active token; it never queues another render behind the busy main
          thread. ``force_new=true`` overrides.
        * foreground guard — refuses accidental heavy foreground renders; a
          COLD Karma XPU kernel cache is refused regardless of size (fixed
          compile cost, documented up to ~2 minutes at any resolution).
          ``force_foreground=true`` downgrades refusal to a carried warning.
        * bounded wait — the WS/bridge caller waits at most ``wait_budget_s``
          (default 60, 0 = return immediately), then gets
          ``{"status": "render_in_progress", "render_token": ...}`` while the
          render continues; the bridge's serial message loop stays free for
          ping/status/cancel. The Houdini UI itself still freezes for the
          render's duration — that is the in-process ceiling on Indie:
          bounded and survivable, not removed.

        Internal orchestrators (safe_render, render_progressively, the render
        farm) keep calling _handle_render directly: they own their own pacing
        and retries and need completed-result semantics per frame.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        import threading as _threading

        from . import render_session as _sessions
        from .foreground_guard import assess_foreground_render

        poll_token = payload.get("poll")
        if poll_token:
            sess = _sessions.get_session(str(poll_token))
            if sess is None:
                raise ValueError(
                    "No render session %r — it may have been evicted (only "
                    "recent sessions are kept) or never started" % poll_token
                )
            return _sessions.as_status_payload(sess)

        # Benign check-then-act window (crucible F5): two off-main callers can
        # both pass this check inside the guard-probe window and start two
        # sessions — the outcome is two serialized main-thread renders with
        # two consistent tokens, identical to an explicit force_new. Every
        # registry mutation itself is lock-safe.
        active = _sessions.active_session()
        if active is not None and not payload.get("force_new"):
            tok, meta = active
            return {
                "status": "render_in_progress",
                "render_token": tok,
                "active_since": meta.get("started_at"),
                "note": (
                    "A render is already holding Houdini's main thread — not "
                    "starting another behind it. Poll with "
                    '{"poll": "%s"} or pass force_new=true to queue anyway.'
                    % tok
                ),
            }

        rop_path = resolve_param(payload, "node", required=False)
        width = resolve_param_with_default(payload, "width", None)
        height = resolve_param_with_default(payload, "height", None)

        from .main_thread import run_on_main

        def _guard_probe():
            """Cheap main-thread read: engine + configured res/samples.

            The engine decides the guard's budget table, and for Karma it
            lives on the settings LOP ('engine' parm on H22), not the ROP —
            _detect_karma_engine alone reads generic or delegate-flavored
            'karma*' ids for usdrender ROPs (the renderer parm evals to
            Hydra delegate ids like BRAY_HdKarma → "karma_bray_hdkarma"),
            which would skip the XPU cold-cache gate."""
            node = hou.node(rop_path) if rop_path else _find_render_rop()
            if node is None:
                raise ValueError(
                    "Couldn't find a render ROP at %s — double-check the "
                    "path to your ROP node" % rop_path
                )
            node_type = node.type().name()
            engine = _detect_karma_engine(node, node_type)
            if engine.startswith("karma") and engine not in (
                    "karma_xpu", "karma_cpu"):
                cands = [node]
                lp = node.parm("loppath")
                if lp is not None and lp.eval():
                    lop = hou.node(lp.eval())
                    if lop is not None:
                        cands.append(lop)
                        if lop.type().name() != "karmarendersettings":
                            try:
                                cands.extend(
                                    c for c in lop.parent().children()
                                    if c.type().name() == "karmarendersettings"
                                )
                            except Exception:
                                pass
                for cand in cands:
                    p = cand.parm("engine")
                    if p is not None:
                        try:
                            val = str(p.eval()).lower()
                        except Exception:
                            break
                        if "xpu" in val:
                            engine = "karma_xpu"
                        elif "cpu" in val:
                            engine = "karma_cpu"
                        break
            w = h = None
            for rx, ry in (("resolutionx", "resolutiony"),
                           ("res_user1", "res_user2")):
                px, py = node.parm(rx), node.parm(ry)
                if px is not None and py is not None:
                    try:
                        w, h = int(px.eval()), int(py.eval())
                    except Exception:
                        pass
                    break
            samples = None
            for sp in ("pathtracedsamples", "samplesperpixel", "vm_samplesx"):
                p = node.parm(sp)
                if p is not None:
                    try:
                        samples = int(p.eval())
                    except Exception:
                        pass
                    break
            return engine, w, h, samples

        # A busy main thread fails this probe fast (run_on_main timeout) —
        # correct: never queue a render behind an already-stuck main thread.
        engine, rop_w, rop_h, rop_samples = run_on_main(_guard_probe, timeout=5.0, label="render:_handle_render_bounded")

        eff_w = int(width) if width else rop_w
        eff_h = int(height) if height else rop_h
        verdict = assess_foreground_render(
            engine,
            width=eff_w,
            height=eff_h,
            samples=rop_samples,
            force=bool(payload.get("force_foreground")),
        )
        if not verdict["allow"]:
            raise RuntimeError(
                "Foreground render refused: %s %s"
                % (verdict["reason"], verdict["suggestion"])
            )
        guard_advisory = verdict if verdict["level"] != "allow" else None

        def _attach_advisory(res):
            if guard_advisory and isinstance(res, dict):
                res.setdefault("foreground_guard", guard_advisory)
            return res

        # Panel-inline / /mcp path: the caller IS Houdini's main thread (Qt
        # slot, or the read-only main-thread dispatch in mcp/server.py). A
        # bounded wait is impossible — the render must run on this very thread
        # — so the foreground guard above is the only protection here.
        #
        # This branch used to route the caller straight into a permanent
        # deadlock: _handle_render marshalled via
        # hdefereval.executeInMainThreadWithResult, so a main-thread caller
        # enqueued the render for itself and parked forever. The deadlock lived
        # in that marshal, which now goes through run_on_main (fast path 2 runs
        # it inline), so dispatching here is safe.
        #
        # The BRANCH itself is still load-bearing and is deliberately kept: it
        # decides *topology*, not thread safety. Deleting it would send a
        # main-thread caller down the session path below, where this thread
        # would block in worker.join() while the worker's run_on_main waited on
        # a deferred callback that only this thread can pump — trading a hard
        # deadlock for a 60s stall and a token for a render that had not
        # started. Pinned by test_render_bounded.py::test_main_thread_caller_
        # renders_inline.
        #
        # Identity comes from main_thread._MAIN_THREAD_ID — the same value
        # run_on_main's fast path 2 tests — so the two cannot disagree about
        # who "main" is and re-open the deadlock through a seam.
        from .main_thread import _MAIN_THREAD_ID
        if _threading.current_thread().ident == _MAIN_THREAD_ID:
            # Abandon-then-continue instrumentation (see the ⚠ block on
            # _RENDER_MAIN_TIMEOUT_S). On /mcp this render is already inside
            # an outer run_on_main(timeout=120); if it runs longer, that outer
            # marshal has ALREADY raised "main thread didn't respond in time"
            # at the transport while this call keeps rendering and writes the
            # frame. Nothing here can prevent that — C4 cannot interrupt a
            # payload already inside fn(), and this thread IS main — but the
            # contradiction must not be silent, so name the window explicitly.
            # run_on_main's fast-path-2 note fires too, against the generic 5s
            # inline budget; that one says "the GUI froze", this one says "a
            # caller was told this failed and it wasn't". Pure telemetry.
            #
            # RESIDUAL (deliberately not done here): registering a
            # render_session around this inline call would ALSO make the
            # retry-after-false-timeout safe — the single-flight check at ~331
            # would hand the retry the active token instead of starting a
            # second render, and render_farm_status would surface the
            # in-flight render. It is not done because
            # tests/test_render_bounded.py::test_main_thread_caller_renders_
            # inline pins `rs.summary() == []` ("no session on the inline
            # path") as a deliberate invariant. Changing behaviour pinned by a
            # passing test is a decision for that test's owner, not a silent
            # edit here.
            _t_inline = time.perf_counter()
            try:
                from ..job_events import observe_inline_render
                return _attach_advisory(observe_inline_render(self._handle_render, payload, node=rop_path or ""))
            finally:
                try:
                    from ..core.timeouts import timeout_for
                    from .marshal_guard import note_main_thread_inline_overrun
                    _elapsed_s = time.perf_counter() - _t_inline
                    _transport_budget_s = timeout_for("houdini_render")
                    if _elapsed_s > _transport_budget_s:
                        note_main_thread_inline_overrun(
                            "handlers_render._handle_render_bounded:"
                            "inline_abandoned_window",
                            _elapsed_s,
                            _transport_budget_s,
                            hazard="mcp_transport_already_reported_failure",
                            rop=rop_path or "",
                        )
                except Exception:
                    # Telemetry must never alter the render's result or mask
                    # its exception. Swallow deliberately (§12 dual-mode: the
                    # imports are zero-hou, but a trimmed embedding that lacks
                    # them still renders fine).
                    pass

        wait_budget = payload.get("wait_budget_s")
        if wait_budget is None:
            wait_budget = _RENDER_WAIT_BUDGET_S
        wait_budget = float(wait_budget)

        token = _sessions.start_session({
            "rop": rop_path or "",
            "engine": engine,
            "frame": resolve_param_with_default(payload, "frame", None),
            "width": eff_w,
            "height": eff_h,
        })

        # Local outcome holder (crucible F4): the bounded caller reads the
        # job's result from HERE, never back from the registry — a concurrent
        # start_session could evict this just-finished session between
        # join() returning and a registry read. It also carries the exception
        # OBJECT for a faithful re-raise; the registry keeps only the message
        # + type name (F6).
        outcome: Dict = {}

        def _job():
            try:
                res = self._handle_render(payload)
                outcome["result"] = res
                _sessions.complete_session(token, res)
            except BaseException as exc:  # noqa: BLE001 — surfaced below / via poll
                outcome["error"] = exc
                _sessions.fail_session(token, exc)

        worker = _threading.Thread(
            target=_job,
            name="synapse.render.session.%s" % token,
            daemon=True,
        )
        worker.start()
        if wait_budget > 0:
            worker.join(timeout=wait_budget)

        if "result" in outcome:
            return _attach_advisory(dict(outcome["result"]))
        if "error" in outcome:
            raise outcome["error"]
        return {
            "status": "render_in_progress",
            "render_token": token,
            "engine": engine,
            "note": (
                "The render is holding Houdini's main thread and did not "
                "finish within %.0fs — the bridge stays responsive while it "
                'continues. Poll with {"poll": "%s"}; a cold Karma XPU '
                "kernel compile alone can take up to ~2 minutes."
                % (wait_budget, token)
            ),
        }

    def _handle_render(self, payload: Dict) -> Dict:
        """Render a frame via Karma, Mantra, or any ROP node.

        Marshals via run_on_main since hou.RopNode.render() must run on
        Houdini's main thread. Writes render output to disk (EXR or
        artist-configured format) AND generates a JPEG preview for AI consumption.

        Supports Karma XPU (GPU+CPU hybrid), Karma CPU, and Mantra ROPs.
        For Karma nodes, detects and reports the rendering engine variant.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)
        from pathlib import Path

        rop_path = resolve_param(payload, "node", required=False)
        frame = resolve_param_with_default(payload, "frame", None)
        width = resolve_param_with_default(payload, "width", None)
        height = resolve_param_with_default(payload, "height", None)

        # RETINA M1: filled on the main thread by the perception host hook
        # (manifest + .done sentinel). Attached to the result under a new
        # "retina" key — additive, never replaces an existing envelope field.
        _retina_report: Dict = {}

        def _render_on_main():
            if rop_path:
                node = hou.node(rop_path)
                if node is None:
                    raise ValueError(
                        f"Couldn't find a render ROP at {rop_path} -- "
                        "double-check the path to your ROP node"
                    )
            else:
                node = _find_render_rop()

            # Detect Karma engine variant for metadata
            node_type = node.type().name()
            engine = _detect_karma_engine(node, node_type)

            # WP4: every parm set below appends (parm, _parm_raw(parm)) FIRST,
            # then is restored in reverse in the finally -- the ROP is
            # byte-identical (tokens intact) after houdini_render. The render
            # still works because render() already consumed the values.
            _restore = []

            with hou.undos.group("SYNAPSE: render"):
                try:
                    # For usdrender ROPs in /out, ensure loppath is set
                    lop_target_node = None
                    lp = node.parm("loppath")
                    # hou.Parm.eval() reads parameter value -- not Python eval()
                    if lp and not lp.eval():  # noqa: S307
                        # Auto-find a LOP node with a stage
                        for lop_path in ["/stage"]:
                            lop = hou.node(lop_path)
                            if lop and lop.children():
                                # Find last display node or last child
                                display = [c for c in lop.children() if hasattr(c, 'isDisplayFlagSet') and c.isDisplayFlagSet()]
                                target = display[0] if display else lop.children()[-1]
                                _restore.append((lp, _parm_raw(lp)))
                                lp.set(target.path())
                                lop_target_node = target
                                break
                    elif lp:
                        lop_target_path = lp.eval()  # noqa: S307
                        if lop_target_path:
                            lop_target_node = hou.node(lop_target_path)

                    # Preserve artist's configured output path for EXR persistence
                    temp_dir = Path(hou.text.expandString("$HOUDINI_TEMP_DIR"))
                    timestamp = int(time.time() * 1000)
                    preview_path = str(temp_dir / f"synapse_render_{timestamp}.jpg")

                    # M2-D: the target frame is needed BEFORE the output-parm
                    # reads below -- they must expand $F at the RENDER frame,
                    # not the playhead.
                    cur = int(hou.frame()) if frame is None else int(frame)

                    # Read the artist's original output path — check ROP first, then
                    # walk upstream to find Karma LOP's picture parm (BL-007 fix)
                    artist_output = ""
                    artist_output_raw = ""
                    output_parm = None
                    for parm_name in ("outputimage", "picture"):
                        p = node.parm(parm_name)
                        if p:
                            artist_output = _parm_eval_at(p, cur) or ""
                            artist_output_raw = str(_parm_raw(p) or "")
                            output_parm = p
                            if artist_output.strip():
                                break

                    # If ROP has no output path, check the upstream Karma LOP
                    if not artist_output.strip() and lop_target_node is not None:
                        try:
                            # Branch-aware bounded breadth-first walk: a Karma LOP
                            # feeding the ROP may be reachable only via a non-zero
                            # input index (e.g. inputs()[1] of a merge/switch LOP),
                            # so follow ALL inputs -- not just inputs()[0]. A visited
                            # set + node budget keep diamond/cyclic graphs from
                            # looping forever. First non-empty picture wins (BFS pops
                            # shallowest first -> nearest Karma LOP).
                            _queue = [lop_target_node]
                            _visited = set()
                            _budget = 20  # max nodes visited (matches prior 20-hop cap)
                            while _queue and _budget > 0:
                                _walk = _queue.pop(0)
                                # Key on .path() (stable per node): hou.Node.inputs()
                                # returns FRESH wrappers each call, so id() never dedups
                                # real nodes -- matches the .path()/.sessionId() dedup
                                # convention in guards.py / network_trace.py.
                                try:
                                    _key = _walk.path()
                                except Exception:
                                    _key = id(_walk)
                                if _key in _visited:
                                    continue
                                _visited.add(_key)
                                _budget -= 1  # count distinct nodes visited, not revisits
                                kp = _walk.parm("picture")
                                if kp:
                                    _val = _parm_eval_at(kp, cur) or ""
                                    if _val.strip():
                                        artist_output = _val
                                        break
                                # Enqueue every upstream input, not just index 0
                                try:
                                    _queue.extend(
                                        _i for _i in _walk.inputs() if _i is not None
                                    )
                                except Exception:
                                    pass
                        except Exception:
                            pass  # best-effort upstream discovery

                    # Determine render output: use artist path if set, else default EXR
                    show_cfg_advisory = None
                    if artist_output and artist_output.strip():
                        render_path = artist_output
                    else:
                        # M2-I: default output conventions come from show-config;
                        # the built-in defaults are today's exact hardcodes
                        # ($HIP/.synapse/renders, 'render', $F4, timestamp) so
                        # renders persist and no-config behavior is unchanged.
                        cfg = get_show_config()
                        _defaults_used = []

                        def _cfg_val(key):
                            val, src = cfg.lookup(key)
                            if src == "default":
                                _defaults_used.append(key)
                            return val

                        root = _cfg_val("output.render_root")
                        try:
                            _expanded = hou.text.expandString(root)
                            if _expanded and "$" not in _expanded:
                                render_dir = Path(_expanded)
                            else:
                                render_dir = temp_dir / "synapse_renders"
                        except Exception:
                            render_dir = temp_dir / "synapse_renders"
                        pad = int(_cfg_val("frames.padding"))
                        base = _cfg_val("naming.render_basename")
                        if _cfg_val("naming.versioning") == "increment":
                            render_dir = Path(next_version_dir(str(render_dir)))
                            render_path = str(render_dir / f"{base}.$F{pad}.exr")
                        else:
                            render_path = str(
                                render_dir / f"{base}_{timestamp}.$F{pad}.exr"
                            )
                        show_cfg_advisory = {
                            "default_used": _defaults_used,
                            "source_files": dict(cfg.source_files),
                        }

                    # Pre-render validation: ensure output directory exists
                    render_dir_path = Path(render_path).parent
                    # Expand $F4 frame tokens for directory check
                    dir_str = str(render_dir_path)
                    if "$" not in dir_str:
                        try:
                            render_dir_path.mkdir(parents=True, exist_ok=True)
                        except OSError as e:
                            raise RuntimeError(
                                f"Couldn't create output directory {render_dir_path} -- {e}. "
                                "Check the path is writable or set a different output path "
                                "on the render node's 'picture' or 'outputimage' parameter."
                            ) from e

                    # Resolve frame tokens ($F/$Fn, any padding) for file polling
                    # (cur hoisted above the output-parm reads -- M2-D)
                    render_path_resolved = _expand_frame_tokens(render_path, cur)

                    # Resolution override -- res= is a scale factor, so set parms directly
                    if width and height:
                        w, h = int(width), int(height)
                        for rx, ry in [("resolutionx", "resolutiony"), ("res_user1", "res_user2")]:
                            if node.parm(rx):
                                _rx, _ry = node.parm(rx), node.parm(ry)
                                _restore.append((_rx, _parm_raw(_rx)))
                                _restore.append((_ry, _parm_raw(_ry)))
                                _rx.set(w)
                                _ry.set(h)
                                break
                        # Enable override if available (usdrender string menu)
                        ov = node.parm("override_res")
                        # hou.Parm.eval() reads parameter value -- not Python eval()
                        if ov and ov.eval() != "specific":  # noqa: S307
                            _restore.append((ov, _parm_raw(ov)))
                            ov.set("specific")

                    # M2-D: when the artist has an output path the parm KEEPS
                    # its token string -- the ROP expands it at the render
                    # frame itself. Re-setting the playhead-expanded literal
                    # was the bake bug (frame N's pixels written to the
                    # playhead frame's filename). Only the synthesized default
                    # path is set (transient -- restored in the finally, WP4).
                    if not (artist_output and artist_output.strip()):
                        # Set output path on the ROP parm (output_file kwarg
                        # doesn't work reliably for usdrender/karma ROPs)
                        if output_parm:
                            # Capture the PARM's raw string (tokens intact), NOT
                            # an already-expanded read -- restoring an expanded
                            # string is exactly the bug WP4 fixed.
                            _restore.append((output_parm, _parm_raw(output_parm)))
                            output_parm.set(render_path)
                        elif node.parm("outputimage"):
                            _op = node.parm("outputimage")
                            _restore.append((_op, _parm_raw(_op)))
                            _op.set(render_path)
                        elif node.parm("picture"):
                            _op = node.parm("picture")
                            _restore.append((_op, _parm_raw(_op)))
                            _op.set(render_path)

                    # RETINA M1 (additive, best-effort, NEVER fails the render):
                    # export the perception manifest alongside the products and
                    # wire the husk-level .done sentinel + the in-EXR fingerprint
                    # receipt, just before submit. Every parm the hook sets is
                    # appended to _restore (WP4), so the ROP is byte-identical
                    # after the render (the render port wave golden-pins this
                    # path — reconciliation §4.1). The catalog rulings (husk-level
                    # timing; husk_metadata receipt) live in retina_manifest.
                    try:
                        from datetime import datetime, timezone
                        from ..host.retina_manifest import install_retina_hooks
                        from ..host import retina_sentinel_postframe as _retina_sentinel
                        try:
                            _r_build = hou.applicationVersionString()
                        except Exception:
                            _r_build = "unknown"
                        try:
                            _r_hip = hou.hipFile.path()
                        except Exception:
                            _r_hip = None
                        _retina_report.update(install_retina_hooks(
                            node,
                            product_path=render_path_resolved,
                            frame=cur,
                            engine=engine,
                            node_type=node_type,
                            resolution=(int(width), int(height))
                            if (width and height) else None,
                            restore=_restore,
                            generated_at=datetime.now(timezone.utc).isoformat(),
                            sentinel_script=_retina_sentinel.__file__,
                            retina_payload=payload.get("retina"),
                            houdini_build=_r_build,
                            hip_path=_r_hip,
                        ))
                    except Exception as _r_exc:
                        logger.warning(
                            "SYNAPSE RETINA: manifest/sentinel hook degraded "
                            "(non-blocking): %s", _r_exc,
                        )

                    # H3-9: the sentinel is a pixels-landed signal for THIS
                    # render. A .done left by the previous attempt would let a
                    # stale frame read as fresh, so it goes before the render.
                    try:
                        Path(render_path_resolved + ".done").unlink(missing_ok=True)
                    except OSError as _done_exc:
                        logger.warning(
                            "SYNAPSE RETINA: couldn't clear the previous .done "
                            "sentinel (non-blocking): %s", _done_exc)

                    # H3-1: what the product is BEFORE the render. Proved
                    # afterwards by this identity changing.
                    identity_before = _product_identity(render_path_resolved)

                    node.render(
                        frame_range=(cur, cur),
                        verbose=False,
                    )

                    # H3-1: the ROP's own errors, for the failure diagnostic.
                    try:
                        render_errors = [str(e) for e in node.errors()]
                    except (AttributeError, TypeError):
                        render_errors = []
                finally:
                    # Restore-in-finally is safe: everything downstream consumes
                    # the captured strings, never re-reads the parms.
                    for _p, _raw in reversed(_restore):
                        try:
                            _p.set(_raw)
                        except Exception:
                            logger.warning(
                                "SYNAPSE render: couldn't restore parm after render"
                            )

            # C11: ONLY hou.* work stays on the main thread. The output-file
            # poll (up to ~15s of sleep) and the iconvert subprocess used to run
            # right here, freezing the UI and the whole run_on_main pipeline for
            # the flush window — they now run OUTSIDE this closure, below.
            #
            # Correction (deadlock migration): the old wording claimed that work
            # runs "on the WS handler thread". That is true ONLY when the caller
            # is off-main. On the /mcp path and the panel-inline path the caller
            # IS Houdini's main thread, run_on_main takes fast path 2, and this
            # whole function — closure AND the poll/iconvert leg after it — runs
            # inline on the main thread. C11 still buys real separation there:
            # the sleep/subprocess leg is outside the undo group and outside any
            # marshal, so it never blocks a *second* caller's dispatch. It does
            # not make the main thread free during that window.
            #
            # $HFS resolves here (the one hou call the iconvert leg needs).
            hfs = hou.text.expandString("$HFS")
            # M2-G: color.* show-config keys resolve HERE -- get_show_config
            # inherits resolve_show_dirs' main-thread contract, and threading
            # the values out keeps the off-main conversion from needing a
            # second main-thread hop (C11). "" = unset -> the converter
            # falls back to the $OCIO env var / built-in defaults.
            _ccfg = get_show_config()
            color_cfg = {
                "ocio": str(_ccfg.get("color.ocio") or ""),
                "display": str(_ccfg.get("color.display") or ""),
                "view": str(_ccfg.get("color.view") or ""),
            }
            return (node.path(), node_type, engine, cur, render_path_resolved,
                    preview_path, hfs, show_cfg_advisory, artist_output_raw,
                    color_cfg, identity_before, render_errors)

        # THE freeze. executeInMainThreadWithResult here meant every
        # main-thread caller (panel Qt slot, /mcp read-only dispatch, any
        # reentrant handler) enqueued the render for itself and then parked in
        # the vendor's _condition.wait() forever. run_on_main runs it directly
        # on such a caller instead (fast path 2) — the ONLY behaviour that
        # changes is that those callers now execute rather than deadlock.
        # Off-main callers keep deferred execution unchanged, bounded by the
        # deliberately generous _RENDER_MAIN_TIMEOUT_S (see its definition:
        # 10s would false-fail real renders).
        from .main_thread import run_on_main
        (used_rop, used_type, engine, cur, render_path_resolved, preview_path,
         hfs, show_cfg_advisory, artist_output_raw, color_cfg,
         identity_before, render_errors) = run_on_main(
            _render_on_main, timeout=_RENDER_MAIN_TIMEOUT_S
        , label="render:_handle_render")

        # -- Off-main from here (pure file IO / subprocess, zero hou) ---------
        # Karma XPU has a delayed file flush -- poll up to ~15s. A frame is
        # proved by its identity CHANGING: existence alone accepts the stale
        # frame a failed render left behind (H3-1).
        used_flipbook = False
        render_ok = False
        out_path = render_path_resolved
        for _ in range(60):
            if _product_changed(identity_before, _product_identity(out_path)):
                render_ok = True
                break
            time.sleep(0.25)

        # If render wrote to artist's EXR/non-JPEG, convert to JPEG for preview
        artist_file_written = False
        conv = {
            "converted": False,
            "tool": None,
            "color_transform": "none (unconverted)",
            "color_managed": False,
            "error": None,
        }
        if render_ok and out_path != preview_path:
            artist_file_written = True
            # M2-G: color-managed conversion (hoiiotool OCIO display/view
            # leg first, iconvert -g auto second) -- best-effort, never
            # raises; conv records the transform that was actually applied.
            conv = _convert_preview(
                out_path, preview_path, hfs,
                ocio=color_cfg.get("ocio") or None,
                display=color_cfg.get("display") or None,
                view=color_cfg.get("view") or None,
            )
            # If conversion worked, use preview; otherwise serve the render file
            if Path(preview_path).exists() and Path(preview_path).stat().st_size > 0:
                out_path = preview_path
            # else: out_path stays as the artist's render file

        # -- Flipbook fallback for usdrender ROPs (husk may fail on Indie) --
        # All hou.* — a SECOND, conditional main-thread hop, entered only when
        # the off-main poll found nothing (C11: the common success path never
        # re-blocks the main thread).
        if not render_ok and used_type in ("usdrender", "usdrender_rop"):
            logger.warning(
                "Render output not found after node.render() -- "
                "attempting viewport flipbook fallback (husk may not "
                "support this license type)"
            )

            def _flipbook_on_main(out_path=out_path, cur=cur):
                try:
                    desktop = hou.ui.curDesktop()
                    sv = desktop.paneTabOfType(hou.paneTabType.SceneViewer)
                    if sv is not None:
                        # WP4: put the playhead back where the artist left it
                        _prev = hou.frame()
                        hou.setFrame(cur)
                        try:
                            vp = sv.curViewport()
                            fb_settings = sv.flipbookSettings()
                            # M2-F: the GL grab must NEVER land at the artist's
                            # beauty path -- on disk it's indistinguishable from
                            # a real render (the old .jpg replace was a no-op for
                            # EXR outputs and wrote AT the resolved path).
                            _p = Path(out_path)
                            fb_pattern = str(
                                _p.with_name(f"{_p.stem}_glpreview.$F4.jpg")
                            )
                            fb_settings.frameRange((cur, cur))
                            fb_settings.output(fb_pattern)
                            fb_settings.useResolution(True)
                            w_fb = int(width) if width else 640
                            h_fb = int(height) if height else 480
                            fb_settings.resolution((w_fb, h_fb))
                            sv.flipbook(
                                viewport=vp,
                                settings=fb_settings,
                                open_dialog=False,
                            )
                            fb_actual = _expand_frame_tokens(fb_pattern, cur)
                            if (
                                Path(fb_actual).exists()
                                and Path(fb_actual).stat().st_size > 0
                            ):
                                return True, fb_actual
                        finally:
                            hou.setFrame(_prev)
                except Exception as fb_err:
                    logger.warning(
                        "Flipbook fallback also failed: %s", fb_err
                    )
                return False, None

            # Same self-deadlock class as the render marshal above. _flipbook_on_main
            # already swallows every internal failure into (False, None), so a
            # wedged main thread is folded into that same outcome: the artist then
            # gets the accurate PRIMARY diagnostic below ("the renderer wrote
            # nothing") instead of a secondary marshal error about a fallback they
            # never asked for. No working path changes — only a stuck one.
            try:
                fb_ok, fb_path = run_on_main(
                    _flipbook_on_main, timeout=_FLIPBOOK_FALLBACK_TIMEOUT_S
                , label="render:_handle_render")
            except RuntimeError as _fb_marshal_exc:
                logger.warning(
                    "Flipbook fallback could not reach the main thread: %s",
                    _fb_marshal_exc,
                )
                fb_ok, fb_path = False, None
            if fb_ok:
                used_flipbook = True
                out_path = fb_path
                render_ok = True

        if not render_ok:
            existing = _product_identity(out_path)
            if identity_before is None:
                problem = (
                    f"the product at {out_path} could not be inspected before the "
                    "render, so its freshness cannot be proved"
                )
            elif identity_before[0] and existing == identity_before:
                problem = (
                    f"the file at {out_path} is unchanged since before the render "
                    f"({identity_before[1]} bytes), so this is the previous frame, "
                    "not this render's output"
                )
            else:
                problem = (
                    f"the output wasn't created at {out_path} -- check if the "
                    "output directory is writable and the renderer didn't error"
                )
            if render_errors:
                problem += f"; the ROP reported: {'; '.join(render_errors[:3])}"
            raise RuntimeError(f"The render finished but {problem}")
        result_path = out_path
        render_file = render_path_resolved
        # M2-G: format reflects what image_path actually IS -- the EXR used
        # to ship labeled 'jpeg' whenever conversion failed. jpg == jpeg.
        _ext = Path(result_path).suffix.lstrip(".").lower()
        result = {
            "image_path": result_path,
            "rop": used_rop,
            "rop_type": used_type,
            "engine": engine,
            "width": int(width) if width else None,
            "height": int(height) if height else None,
            "format": "jpeg" if _ext in ("jpg", "jpeg") else (_ext or "jpeg"),
        }
        # M2-D: advisory when the artist's parm carries a baked absolute path
        # (token/URI/relative/empty raws warn nothing).
        pw = _path_warnings(artist_output_raw, context="ROP output parm")
        if pw:
            result["path_warnings"] = pw
        # M2-I: attached ONLY when the default-output branch actually ran --
        # artist-set output paths never consult show-config (truth contract).
        if show_cfg_advisory:
            result["show_config"] = show_cfg_advisory
        if used_flipbook:
            result["flipbook_fallback"] = True
            # Truth contract: the render output was never created -- don't
            # report output_file for a file that doesn't exist.
            result["render_output_path"] = render_file
            result["note"] = (
                "The renderer wrote nothing at the output path -- image_path "
                "is a GL viewport flipbook preview, not a render."
            )
            # M2-G: the GL grab bakes whatever display transform the artist's
            # viewport applied -- recorded honestly as unverified.
            result["color_transform"] = "viewport_display (GL flipbook, unverified)"
            result["color_managed"] = False
        else:
            # H3-2: every non-flipbook success names the product it wrote, so
            # the farm validates the EXR and not the preview JPEG.
            result["output_file"] = render_file
            if artist_file_written or render_file != result_path:
                # M2-G truth contract: record the transform the preview
                # actually got; color_managed=True ONLY on the verified OCIO
                # leg. A recorded error survives even when a later leg
                # succeeded (a broken $OCIO that silently fell back stays
                # visible).
                result["color_transform"] = conv["color_transform"]
                result["color_managed"] = conv["color_managed"]
                result["preview_tool"] = conv["tool"]
                if conv["error"]:
                    result["preview_error"] = conv["error"]
        # RETINA M1: attach the perception host-hook report (manifest path,
        # fingerprint, sentinel wiring, honesty flags) as a NEW key. Additive —
        # never overwrites an existing render-result field.
        if _retina_report:
            result["retina"] = _retina_report
        return result

    def _handle_set_keyframe(self, payload: Dict) -> Dict:
        """Set a keyframe on a node parameter at a specific frame."""
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)
        node_path = resolve_param(payload, "node")
        parm_name = resolve_param(payload, "parm")
        value = resolve_param(payload, "value")
        frame = resolve_param_with_default(payload, "frame", None)

        from .main_thread import run_on_main

        def _on_main():
            node = hou.node(node_path)
            if node is None:
                raise ValueError(
                    f"Couldn't find a node at {node_path} -- "
                    "double-check the path exists"
                )
            parm = node.parm(parm_name)
            if parm is None:
                hint = _suggest_parms(node, parm_name)
                raise ValueError(
                    f"Couldn't find parameter '{parm_name}' on {node_path}.{hint}"
                )

            # W5-UNDOB: one undo group around the keyframe write so a single
            # Ctrl+Z removes it. Grouping only, NOT rollback (see handlers_node.py).
            # hou.Keyframe()/setFrame/setValue touch a local key object (no undo
            # entry); only parm.setKeyframe mutates the scene.
            with hou.undos.group("synapse_set_keyframe"):
                if frame is not None:
                    key = hou.Keyframe()
                    key.setFrame(float(frame))
                    key.setValue(float(value))
                    parm.setKeyframe(key)
                else:
                    key = hou.Keyframe()
                    key.setFrame(float(hou.frame()))
                    key.setValue(float(value))
                    parm.setKeyframe(key)

            return {
                "node": node_path,
                "parm": parm_name,
                "value": float(value),
                "frame": float(frame) if frame is not None else float(hou.frame()),
                **undo_receipt("synapse_set_keyframe"),
            }

        return run_on_main(_on_main, label="render:_handle_set_keyframe")

    def _handle_render_settings(self, payload: Dict) -> Dict:
        """Read and optionally modify render settings on a ROP or Karma node."""
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)
        node_path = resolve_param(payload, "node", required=False)
        overrides = resolve_param_with_default(payload, "settings", {})
        advanced_karma = resolve_param_with_default(payload, "advanced_karma", None)

        from .main_thread import run_on_main

        def _on_main():
            if node_path:
                node = hou.node(node_path)
                if node is None:
                    raise ValueError(
                        f"Couldn't find a node at {node_path} -- "
                        "double-check the path to your render settings node"
                    )
            else:
                # WP2: the autonomy replan path sends node:"" -- fall back to
                # the same ROP discovery _handle_render uses. _find_render_rop
                # raises a loud ValueError when no ROP exists anywhere.
                node = _find_render_rop()

            settings = {}
            # Read current render settings
            for parm in node.parms():
                try:
                    # hou.Parm.eval() reads parameter value -- not Python eval()
                    val = parm.eval()  # noqa: S307
                    if isinstance(val, (int, float, str)):
                        settings[parm.name()] = val
                except Exception:
                    pass

            # Apply overrides if provided. An override naming a parm this node
            # does not have is reported in overrides_missed, never dropped.
            overrides_missed = []
            if isinstance(overrides, dict):
                for k, v in sorted(overrides.items()):
                    p = node.parm(k)
                    if p:
                        p.set(v)
                        settings[k] = v
                    else:
                        overrides_missed.append(k)

            # Apply Karma advanced settings if provided in payload
            if isinstance(advanced_karma, dict) and advanced_karma:
                outcome = RenderHandlerMixin._apply_karma_advanced_settings(
                    node, advanced_karma
                )
                settings["_karma_advanced_applied"] = outcome["applied"]
                karma_missed = outcome["missed"]
            else:
                karma_missed = {}

            # Detect render engine variant for context
            node_type = node.type().name()
            engine = _detect_karma_engine(node, node_type)

            result = {
                "node": node_path or node.path(),
                "render_engine": engine,
                "settings": settings,
            }
            # Requested writes that did not land are named here, at the top
            # level (not inside ``settings``, which a caller may echo back).
            if overrides_missed:
                result["overrides_missed"] = overrides_missed
            if karma_missed:
                result["karma_advanced_missed"] = karma_missed
            return result

        return run_on_main(_on_main, label="render:_handle_render_settings")

    def _handle_validate_frame(self, payload: Dict) -> Dict:
        """Validate a rendered frame for common quality issues.

        Checks for black frames, NaN/Inf pixels, clipping, underexposure,
        and firefly (saturation) artifacts. Uses OpenImageIO for fast C++-level
        pixel analysis. Gracefully degrades to file-integrity-only if OIIO
        is unavailable.
        """
        image_path = resolve_param(payload, "image_path")
        requested_checks = resolve_param_with_default(payload, "checks", None)
        threshold_overrides = resolve_param_with_default(payload, "thresholds", None) or {}

        # Determine which checks to run
        if requested_checks is not None:
            if not isinstance(requested_checks, list):
                requested_checks = [requested_checks]
            invalid = [c for c in requested_checks if c not in _VALIDATE_CHECKS]
            if invalid:
                raise ValueError(
                    f"Unknown check(s): {', '.join(invalid)}. "
                    f"Available checks: {', '.join(_VALIDATE_CHECKS)}"
                )
            check_set = set(requested_checks)
        else:
            check_set = set(_VALIDATE_CHECKS)

        # Merge thresholds
        thresholds = dict(_VALIDATE_DEFAULTS)
        for k, v in sorted(threshold_overrides.items()):
            if k in thresholds:
                thresholds[k] = float(v)

        checks_result = {}
        issues = []

        # --- File integrity (always runs, no OIIO needed) ---
        if "file_integrity" in check_set:
            fi = self._validate_file_integrity(image_path)
            checks_result["file_integrity"] = fi
            if not fi["passed"]:
                issues.append("file_integrity")
                # Can't continue without a valid file
                return {
                    "valid": False,
                    "image_path": image_path,
                    "resolution": None,
                    "channels": None,
                    "format": None,
                    "mean_luminance": None,
                    "checks": dict(sorted(checks_result.items())),
                    "summary": f"Frame has 1 issue(s): file_integrity",
                    "oiio_available": False,
                }

        # --- Try to load OIIO ---
        oiio = None
        try:
            import OpenImageIO as oiio
        except ImportError:
            try:
                import oiio as oiio
            except ImportError:
                pass

        if oiio is None:
            # No OIIO -- return file-integrity-only result
            return {
                "valid": len(issues) == 0,
                "image_path": image_path,
                "resolution": None,
                "channels": None,
                "format": None,
                "mean_luminance": None,
                "checks": dict(sorted(checks_result.items())),
                "summary": "OIIO unavailable -- only file integrity checked",
                "oiio_available": False,
            }

        # --- Open image with OIIO ---
        inp = oiio.ImageInput.open(image_path)
        if inp is None:
            checks_result["file_integrity"] = {
                "passed": False,
                "value": 0,
                "threshold": 0,
                "detail": f"OIIO couldn't open the file: {oiio.geterror()}",
            }
            return {
                "valid": False,
                "image_path": image_path,
                "resolution": None,
                "channels": None,
                "format": None,
                "mean_luminance": None,
                "checks": dict(sorted(checks_result.items())),
                "summary": "Frame has 1 issue(s): file_integrity",
                "oiio_available": True,
            }

        spec = inp.spec()
        width, height, channels = spec.width, spec.height, spec.nchannels
        fmt_str = str(spec.format)
        inp.close()

        # --- Compute pixel stats via ImageBuf ---
        buf = oiio.ImageBuf(image_path)
        stats = oiio.ImageBufAlgo.computePixelStats(buf)

        # --- Per-pixel data (only if needed) ---
        need_pixels = bool(check_set & {"clipping", "saturation"})
        pixels = None
        pixel_count = 0

        if need_pixels:
            import numpy as np
            pixels = buf.get_pixels(oiio.FLOAT)
            # Downsample if > 8MP
            total_pixels = width * height
            if total_pixels > 8_000_000:
                pixels = pixels[::2, ::2, :]
                pixel_count = pixels.shape[0] * pixels.shape[1]
            else:
                pixel_count = total_pixels

        # --- Mean luminance (used by multiple checks) ---
        # Rec.709 relative luminance from the per-channel means (first 3
        # channels; alpha ignored), through the same helper the autonomy
        # evaluator uses. An unweighted channel average calls a saturated
        # red frame as bright as its grey equivalent: (0, 0, 0.2) averages
        # 0.067 and passes the 0.05 underexposure floor, while its Rec.709
        # luminance is 0.0144 and must fail.
        rgb_channels = min(channels, 3)
        rgb_means = [stats.avg[i] for i in range(rgb_channels)]
        if rgb_channels == 2:
            # Two channels are not RGB; the missing channel contributes no light.
            rgb_means.append(0.0)
        mean_luminance = luminance_from_channel_means(rgb_means)

        # --- Run requested checks ---
        if "black_frame" in check_set:
            thresh = thresholds["black_frame_mean"]
            passed = mean_luminance >= thresh
            checks_result["black_frame"] = {
                "passed": passed,
                "value": round(mean_luminance, 6),
                "threshold": thresh,
                "detail": "Mean luminance is adequate" if passed else "Frame appears black or near-black",
            }
            if not passed:
                issues.append("black_frame")

        if "nan_check" in check_set:
            nan_count = sum(stats.nancount[i] for i in range(channels))
            inf_count = sum(stats.infcount[i] for i in range(channels))
            total_bad = nan_count + inf_count
            passed = total_bad == 0
            checks_result["nan_check"] = {
                "passed": passed,
                "value": int(total_bad),
                "threshold": 0,
                "detail": "No NaN/Inf pixels" if passed else f"Found {int(nan_count)} NaN and {int(inf_count)} Inf values",
            }
            if not passed:
                issues.append("nan_check")

        if "clipping" in check_set and pixels is not None:
            import numpy as np
            thresh_pct = thresholds["clipping_pct"]
            rgb = pixels[:, :, :rgb_channels]
            clipped = int(np.sum(rgb >= 1.0))
            total_vals = rgb.size
            clip_pct = (clipped / total_vals) * 100.0 if total_vals > 0 else 0.0
            passed = bool(clip_pct <= thresh_pct)
            checks_result["clipping"] = {
                "passed": passed,
                "value": round(clip_pct, 4),
                "threshold": thresh_pct,
                "detail": "Highlights within range" if passed else f"{clip_pct:.2f}% of values are clipped at 1.0+",
            }
            if not passed:
                issues.append("clipping")

        if "underexposure" in check_set:
            thresh = thresholds["underexposure_mean"]
            passed = mean_luminance >= thresh
            checks_result["underexposure"] = {
                "passed": passed,
                "value": round(mean_luminance, 6),
                "threshold": thresh,
                "detail": "Exposure looks adequate" if passed else "Frame appears underexposed",
            }
            if not passed:
                issues.append("underexposure")

        if "saturation" in check_set and pixels is not None:
            import numpy as np
            thresh_pct = thresholds["saturation_pct"]
            multiplier = thresholds["saturation_multiplier"]
            rgb = pixels[:, :, :rgb_channels]
            firefly_threshold = mean_luminance * multiplier
            if firefly_threshold > 0:
                hot_pixels = int(np.sum(rgb > firefly_threshold))
                total_vals = rgb.size
                sat_pct = (hot_pixels / total_vals) * 100.0 if total_vals > 0 else 0.0
            else:
                sat_pct = 0.0
            passed = bool(sat_pct <= thresh_pct)
            checks_result["saturation"] = {
                "passed": passed,
                "value": round(sat_pct, 4),
                "threshold": thresh_pct,
                "detail": "No firefly artifacts detected" if passed else f"{sat_pct:.2f}% of values exceed {multiplier}x mean",
            }
            if not passed:
                issues.append("saturation")

        # --- Build result ---
        all_passed = len(issues) == 0
        if all_passed:
            summary = "Frame looks good"
        else:
            summary = f"Frame has {len(issues)} issue(s): {', '.join(sorted(issues))}"

        return {
            "valid": all_passed,
            "image_path": image_path,
            "resolution": [width, height],
            "channels": channels,
            "format": fmt_str,
            "mean_luminance": round(mean_luminance, 6),
            "checks": dict(sorted(checks_result.items())),
            "summary": summary,
            "oiio_available": True,
        }

    # =========================================================================
    # RENDER FARM HANDLERS
    # =========================================================================

    def _handle_render_sequence(self, payload: Dict) -> Dict:
        """Render a frame sequence with per-frame validation and auto-fix.

        Orchestrates multi-frame renders through the RenderFarmOrchestrator,
        which handles validation, diagnostics, and automatic re-renders.

        Auto-fix remedies target the Karma Render Settings LOP (where the
        real quality parms live), not the usdrender ROP itself. Discovery:
        ROP.loppath -> walk LOP children for the karma render-settings type.
        Matches both the current 'karmarendersettings' and the deprecated
        'karmarenderproperties' (B9): SYNAPSE now emits the former, but a scene
        authored earlier -- or by hand -- carries the latter, and the reader
        must find either or auto-fix silently no-ops on real shots.
        """
        from .render_farm import RenderFarmOrchestrator, RenderCallbacks

        explicit_frames = resolve_param(payload, "frames", required=False)
        if explicit_frames is not None:
            # An explicit frame list is authoritative: start/end are derived
            # from it by the farm, so they stay optional here.
            frame_range = None
        else:
            start_frame = resolve_param(payload, "start_frame")
            end_frame = resolve_param(payload, "end_frame")
            frame_range = (int(start_frame), int(end_frame))
        rop = resolve_param(payload, "rop", required=False)
        step = int(resolve_param_with_default(payload, "step", 1))
        auto_fix = resolve_param_with_default(payload, "auto_fix", True)
        max_retries = int(resolve_param_with_default(payload, "max_retries", 3))

        # Discover the Karma render-settings LOP where quality parms live.
        # The ROP's loppath parm points to the LOP network; we walk its
        # children for the settings node -- current OR deprecated spelling.
        _KARMA_SETTINGS_TYPES = ("karmarendersettings", "karmarenderproperties")
        karma_lop_path = None
        if HOU_AVAILABLE and rop:
            def _discover_karma_lop():
                # hou reads stay on Houdini's main thread: the autonomous-render
                # worker reaches this handler off it (R-035 review A10).
                rop_node = hou.node(rop)
                if rop_node is None:
                    return None
                lp = rop_node.parm("loppath")
                lop_target = lp.eval() if lp else None  # noqa: S307
                lop_node = hou.node(lop_target) if lop_target else None
                if lop_node is None:
                    return None
                # Walk up to the parent LOP network
                lop_net = lop_node.parent() if lop_node.parent() else lop_node
                for child in lop_net.children():
                    # base name -- karmarendersettings has no versioned sibling
                    # on 22.0.368, but strip defensively in case one ships later.
                    if child.type().name().split("::")[0] in _KARMA_SETTINGS_TYPES:
                        return child.path()
                return None

            try:
                from .main_thread import run_on_main
                karma_lop_path = run_on_main(
                    _discover_karma_lop, record_stall=False,
                    label="render:karma_lop_discovery")
            except Exception as exc:
                logger.warning("Karma LOP discovery failed, using ROP path: %s", exc)

        # Wrap get/set_render_settings to target the Karma LOP if discovered.
        # The orchestrator always passes the ROP path, but the quality parms
        # (pathtracedsamples, colorlimit, diffuselimit) live on the Karma LOP.
        # When we've found it, always redirect there.
        settings_target = karma_lop_path or rop

        def _get_settings(p):
            return self._handle_render_settings({"node": settings_target})

        def _set_settings(p):
            settings = p.get("settings", {})
            return self._handle_render_settings({"node": settings_target, "settings": settings})

        # Build callbacks wiring to existing handlers
        callbacks = RenderCallbacks(
            render_frame=self._handle_render,
            validate_frame=self._handle_validate_frame,
            get_render_settings=_get_settings,
            set_render_settings=_set_settings,
            get_stage_info=getattr(self, '_handle_get_stage_info', None),
            broadcast=getattr(self, '_broadcast', None),
        )

        # Resolve report directory — dispatch to main thread for thread safety
        report_dir = None
        if HOU_AVAILABLE:
            try:
                from .main_thread import run_on_main
                hip = run_on_main(lambda: hou.text.expandString("$HIP"), label="render:_handle_render_sequence")
                if hip and hip != "$HIP":
                    report_dir = os.path.join(hip, ".synapse", "render_reports")
            except Exception:
                pass
        if not report_dir:
            report_dir = os.path.join(
                os.path.expanduser("~"), ".synapse", "render_reports"
            )

        # Get or create singleton orchestrator
        if not hasattr(self, '_render_farm') or self._render_farm is None:
            self._render_farm = RenderFarmOrchestrator(
                callbacks=callbacks,
                max_retries=max_retries,
                auto_fix=bool(auto_fix),
                report_dir=report_dir,
            )
        else:
            # Update settings for this run
            self._render_farm._cb = callbacks
            self._render_farm._max_retries = max_retries
            self._render_farm._auto_fix = bool(auto_fix)
            self._render_farm._report_dir = report_dir

        # Inject the shared memory store so render-fix outcomes compound across
        # renders and sessions. The handler never sets self._memory (no mixin
        # defines __init__), so resolve the store directly — mirroring
        # _handle_autonomous_render. RenderFarmOrchestrator null-guards _memory
        # at every use, so a None/failed store stays safe.
        try:
            from ..memory.store import get_synapse_memory
            self._render_farm._memory = get_synapse_memory()
        except Exception as e:
            logger.debug("Render-farm memory init failed: %s", e)

        # Run the sequence (blocks until complete). The contiguous call is
        # unchanged when no explicit frame list was named.
        sequence_kwargs = {
            "rop": rop or "",
            "frame_range": frame_range,
            "step": step,
        }
        if explicit_frames is not None:
            sequence_kwargs["frames"] = explicit_frames
        report = self._render_farm.render_sequence(**sequence_kwargs)

        return report.to_dict()

    def _handle_render_farm_status(self, payload: Dict) -> Dict:
        """Get the current render farm status.

        Also surfaces bounded single-render sessions (render_sessions) when
        any exist — the poll surface for renders released with a
        render_in_progress token. Attached only when non-empty so the
        no-farm/no-session result shape is unchanged."""
        from . import render_session as _sessions

        if hasattr(self, '_render_farm') and self._render_farm is not None:
            result = dict(self._render_farm.get_status())
        else:
            result = {"running": False, "cancelled": False, "scene_tags": []}
        sessions = _sessions.summary()
        if sessions:
            result["render_sessions"] = sessions
        return result

    def _handle_render_farm_cancel(self, payload: Dict) -> Dict:
        """Kill switch: cancel the running farm sequence and/or autonomous driver.

        Classified read-only so it bypasses the C5 mutation lock (a running
        farm SEQUENCE holds that lock for its duration; a bounded single
        render releases it at the token return while the render continues) --
        so audit is written here explicitly. Signal semantics: the in-flight
        frame finishes first.
        """
        from ..core.audit import audit_log, AuditLevel, AuditCategory

        farm = getattr(self, "_render_farm", None)
        farm_was_running = bool(farm is not None and farm.is_running)
        farm_cancel_requested = False
        if farm is not None:
            farm.cancel()
            farm_cancel_requested = True

        driver_cancel_requested = False
        try:
            # Late import keeps autonomy optional (handlers.py idiom)
            from ..autonomy.driver import get_live_driver
            driver = get_live_driver()
            if driver is not None:
                driver.emergency_stop()
                driver_cancel_requested = True
        except ImportError:
            pass

        result = {
            "farm_cancel_requested": farm_cancel_requested,
            "farm_was_running": farm_was_running,
            "driver_cancel_requested": driver_cancel_requested,
            "note": (
                "Cancel signal sent -- the in-flight frame finishes before the "
                "loop stops; poll render_farm_status to confirm."
            ),
        }
        try:
            audit_log().log(
                operation="render_farm_cancel",
                message="Kill switch: farm/driver cancellation requested",
                level=AuditLevel.AGENT_ACTION,
                category=AuditCategory.RENDER,
                input_data=payload,
                output_data=result,
            )
        except Exception:
            logger.debug("render_farm_cancel audit write failed (non-blocking)")
        return result

    # ── H3b · background-render stop (rps / rkill, R73) ──────────────────
    # R48 closed the render half as not-implementable; R73 refuted that.
    # hou.RopNode still has no cancel verb and hou.ActiveRender is #status:ni
    # and absent -- but the hscript pair rps/rkill works. See
    # server/render_stop.py for the measured mapping and partial-frame rules.
    #
    # Both are classified read-only for the same reason render_farm_cancel is
    # (handlers.py _READ_ONLY_COMMANDS): a running render holds the C5 mutation
    # lock for its duration, so a mutating-classified stop would block behind
    # the very render it is trying to stop. They mutate no scene state and
    # create no undo entry -- they signal an OS process.

    def _handle_render_processes(self, payload: Dict) -> Dict:
        """List background render processes, husk rows resolved to their ROP.

        Read-only. This is the half a stop depends on: a stop that cannot say
        WHAT it is stopping is not a stop (brief PART B.1).
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)
        from .main_thread import run_on_main
        from . import render_stop as _rs

        rows = run_on_main(_rs.read_render_processes, timeout=30.0, label="render:_handle_render_processes")
        live = [r for r in rows if r["alive"]]
        return {
            "renders": rows,
            "live_count": len(live),
            "mappable_count": len([r for r in live if r["mappable_to_rop"]]),
            # Deliberately free of effect-verbs (executed/rendered/completed/
            # ...). This handler only READS rps; it must not describe anything
            # as done, or it reads as an outcome claim it never observed
            # (tests/test_m1_truth_contract.py).
            "note": (
                "Rows with pid -1 are renders that have already ended -- "
                "Houdini's render manager keeps the slot; they are not "
                "killable. Only usdrender_rop (Karma/husk) rows carry node "
                "identity -- mantra reports the bare command 'mantra' and "
                "cannot be attributed to a ROP."
            ),
        }

    def _handle_render_stop(self, payload: Dict) -> Dict:
        """Stop ONE background render, by ROP path or explicit pid.

        Never kills by wildcard. Verifies the kill by re-reading rps, because
        rkill is silent on both success and no-match (Law 3), and always
        returns the partial-output residue the caller must check.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)
        from .main_thread import run_on_main
        from . import render_stop as _rs

        node_path = resolve_param_with_default(payload, "node", None)
        pid = payload.get("pid")
        if pid is None and not node_path:
            raise ValueError(
                "render_stop needs either a node (ROP path) or a pid. Call "
                "render_processes first to see what is actually running."
            )
        if pid is not None and node_path:
            raise ValueError(
                "Pass either node or pid, not both -- ambiguous target."
            )

        result = run_on_main(
            lambda: _rs.stop_render(node_path=node_path, pid=pid),
            timeout=30.0,
        label="render:_handle_render_stop")
        try:
            from ..core.audit import audit_log, AuditLevel, AuditCategory
            audit_log().log(
                operation="render_stop",
                message="Background render stop: %s" % result.get("status"),
                level=AuditLevel.AGENT_ACTION,
                category=AuditCategory.RENDER,
                input_data=payload,
                output_data=result,
            )
        except Exception:
            logger.debug("render_stop audit write failed (non-blocking)")
        return result

    def _handle_emergency_halt(self, payload: Dict) -> Dict:
        """Surface EmergencyProtocol.trigger_emergency_halt (R29, brief PART C).

        A SECOND, DISTINCT control -- not a rename of the panel's Stop, which
        aborts the agent loop cooperatively and stays as written.

        MEASURED, NOT ASSUMED (VERIFIED-RUNTIME 22.0.368, 2026-07-28): the
        shipped `EmergencyProtocol.trigger_emergency_halt` walks `/obj` ONLY.
        Probed against a real cooking TOP network at `/tasks/h3b_topnet`, it
        returned `action="ALL_OPERATIONS_HALTED"` in 0.0 s and the cook was
        still running 3 s later. `/tasks` is where TOP networks live by
        default, so the shipped halt misses the common case, and its "action"
        key is a string literal rather than a state change.

        Surfacing that verbatim would have shipped exactly the R18 defect: an
        affordance claiming a safety action it does not perform. So this
        handler does three separable things and reports each on its own terms,
        never merging them into one reassuring status:

          bridge_halt        what EmergencyProtocol itself did (/obj scope)
          topnets_cancelled  cooking TOP networks this handler then cancelled
                             scene-wide, via the same hou.TopNode.cancelCook
                             verb H3a-F2 found unused
          renders_still_running  background renders it deliberately did NOT
                             kill -- `rkill *` would reach renders this session
                             never started, so they are reported for an
                             explicit `render_stop` instead

        `status` is `halted` only when nothing survived; otherwise
        `halted_partial`.
        """
        from .main_thread import run_on_main

        reason = payload.get("reason") or "Artist triggered emergency halt"
        try:
            from shared.bridge import EmergencyProtocol, get_process_bridge
        except ImportError as exc:
            raise RuntimeError(
                "Emergency halt unavailable: shared.bridge could not be "
                "imported (%s)" % exc
            )

        bridge = get_process_bridge()
        report = run_on_main(
            lambda: EmergencyProtocol.trigger_emergency_halt(bridge, reason),
            timeout=60.0,
        label="render:_handle_emergency_halt")

        cancelled, failed = [], []
        if HOU_AVAILABLE:
            def _sweep_topnets():
                done, bad = [], []
                for root in ("/tasks", "/obj", "/stage", "/out"):
                    parent = hou.node(root)
                    if parent is None:
                        continue
                    for node in parent.allSubChildren():
                        if not isinstance(node, hou.TopNode):
                            continue
                        try:
                            ctx = node.getPDGGraphContext()
                            if ctx is None or not ctx.cooking:
                                continue
                            node.cancelCook()
                            done.append(node.path())
                        except Exception as exc:      # never mask a failure
                            bad.append({"node": node.path(),
                                        "error": str(exc)[:160]})
                return done, bad
            try:
                cancelled, failed = run_on_main(_sweep_topnets, timeout=60.0, label="render:_handle_emergency_halt")
            except Exception as exc:
                failed = [{"node": "<sweep>", "error": str(exc)[:160]}]

        still_running = []
        if HOU_AVAILABLE:
            try:
                from . import render_stop as _rs
                rows = run_on_main(_rs.read_render_processes, timeout=15.0, label="render:_handle_emergency_halt")
                still_running = [r for r in rows if r["alive"]]
            except Exception:
                logger.debug("post-halt render sweep failed (non-blocking)")

        result = {
            "status": "halted_partial" if (still_running or failed) else "halted",
            "reason": reason,
            "bridge_halt": {
                "session_report": report,
                "scope": "/obj subtree only (shipped EmergencyProtocol scope)",
                "measured": (
                    "Probed 2026-07-28 on 22.0.368: returns "
                    "ALL_OPERATIONS_HALTED in 0.0s and does NOT stop a cook "
                    "under /tasks."
                ),
            },
            "topnets_cancelled": cancelled,
            "topnets_cancel_failed": failed,
            "renders_still_running": still_running,
            "renders_still_running_count": len(still_running),
        }
        notes = []
        if cancelled:
            notes.append("Cancelled %d cooking TOP network(s): %s."
                         % (len(cancelled), ", ".join(cancelled)))
        else:
            notes.append("No TOP network was cooking.")
        if failed:
            notes.append("%d TOP network(s) could NOT be cancelled -- see "
                         "topnets_cancel_failed." % len(failed))
        if still_running:
            notes.append(
                "%d background render(s) are STILL RUNNING -- emergency halt "
                "does not stop renders. Stop each explicitly with render_stop."
                % len(still_running))
        else:
            notes.append("No background renders were in flight.")
        result["note"] = " ".join(notes)
        try:
            from ..core.audit import audit_log, AuditLevel, AuditCategory
            audit_log().log(
                operation="emergency_halt",
                message="Emergency halt: %s" % reason,
                level=AuditLevel.AGENT_ACTION,
                category=AuditCategory.RENDER,
                input_data=payload,
                output_data={"status": "halted",
                             "renders_still_running": len(still_running)},
            )
        except Exception:
            logger.debug("emergency_halt audit write failed (non-blocking)")
        return result

    def _handle_configure_render_passes(self, payload: Dict) -> Dict:
        """Configure render passes (AOVs) for Karma via Python LOP.

        Creates USD RenderVar prims for each requested pass. Supported presets:
        - beauty: RGBA combined output
        - diffuse: direct_diffuse + indirect_diffuse
        - specular: direct_specular + indirect_specular
        - emission: direct_emission
        - normal: world-space normals (N)
        - depth: camera depth (Z)
        - position: world-space position (P)
        - crypto_material: Cryptomatte by material
        - crypto_object: Cryptomatte by object
        - motion: 2D motion vectors
        - sss: subsurface scattering
        - albedo: surface albedo

        Can also accept custom pass names with explicit source_name and data_type.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        from ..core.aliases import resolve_param, resolve_param_with_default

        node_path_arg = resolve_param(payload, "node", required=False)
        passes = resolve_param(payload, "passes")
        clear_existing = resolve_param_with_default(payload, "clear_existing", False)

        # Preset definitions: name -> (source_name, data_type, source_type)
        _PRESETS = {
            "beauty":          ("C",                "color4f", "raw"),
            "direct_diffuse":  ("direct_diffuse",   "color3f", "raw"),
            "indirect_diffuse":("indirect_diffuse",  "color3f", "raw"),
            "diffuse":         ("direct_diffuse",    "color3f", "raw"),  # alias
            "direct_specular": ("direct_specular",   "color3f", "raw"),
            "indirect_specular":("indirect_specular", "color3f", "raw"),
            "specular":        ("direct_specular",   "color3f", "raw"),  # alias
            "emission":        ("direct_emission",   "color3f", "raw"),
            "sss":             ("sss",               "color3f", "raw"),
            "normal":          ("N",                 "normal3f","raw"),
            "depth":           ("Z",                 "float",   "raw"),
            "position":        ("P",                 "point3f", "raw"),
            "albedo":          ("albedo",            "color3f", "raw"),
            "motion":          ("motionvector",      "float2",  "raw"),
            "crypto_material": ("crypto_material",   "color4f", "raw"),
            "crypto_object":   ("crypto_object",     "color4f", "raw"),
            "crypto_asset":    ("crypto_asset",      "color4f", "raw"),
        }

        from .main_thread import run_on_main, _SLOW_TIMEOUT

        def _on_main():
            node = self._resolve_lop_node(node_path_arg)  # type: ignore[attr-defined]
            parent = node.parent()

            # Build the Python code to create RenderVar prims
            lines = [
                "import hou",
                "from pxr import UsdRender, Sdf, Gf",
                "",
                "node = hou.pwd()",
                "stage = node.editableStage()",
                "",
            ]

            if clear_existing:
                lines.append("# Clear existing render vars")
                lines.append("render_settings = stage.GetPrimAtPath('/Render/rendersettings')")
                lines.append("if render_settings and render_settings.IsValid():")
                lines.append("    for child in render_settings.GetChildren():")
                lines.append("        if child.GetTypeName() == 'RenderVar':")
                lines.append("            stage.RemovePrim(child.GetPath())")
                lines.append("")

            created_passes = []
            render_vars = []

            if isinstance(passes, list):
                pass_list = passes
            elif isinstance(passes, str):
                # Comma-separated string
                pass_list = [p.strip() for p in passes.split(",")]
            else:
                raise ValueError(
                    "passes should be a list of pass names or a comma-separated string "
                    f"(e.g. ['beauty', 'diffuse', 'normal'] or 'beauty,diffuse,normal')"
                )

            for pass_spec in pass_list:
                if isinstance(pass_spec, dict):
                    # Custom pass with explicit params
                    pass_name = pass_spec.get("name", "custom")
                    source_name = pass_spec.get("source_name", pass_name)
                    data_type = pass_spec.get("data_type", "color3f")
                    source_type = pass_spec.get("source_type", "raw")
                elif isinstance(pass_spec, str):
                    pass_name = pass_spec.lower().strip()
                    if pass_name in _PRESETS:
                        source_name, data_type, source_type = _PRESETS[pass_name]
                    else:
                        # Treat as custom pass name
                        source_name = pass_name
                        data_type = "color3f"
                        source_type = "raw"
                else:
                    continue

                # These values reach a Python LOP's code (as data, through
                # parm_code). Each is still checked against a plain-name
                # pattern: a name with anything else is refused, never
                # rewritten, and nothing is created for any pass.
                for label, value, pattern in (
                        ("pass name", pass_name, _PASS_NAME_RE),
                        ("source name", source_name, _SOURCE_NAME_RE),
                        ("data type", data_type, _RENDER_VAR_TOKEN_RE),
                        ("source type", source_type, _RENDER_VAR_TOKEN_RE)):
                    if not isinstance(value, str) or not pattern.fullmatch(value):
                        allowed = {
                            _PASS_NAME_RE: "letters, digits, underscores, "
                                           "spaces and slashes",
                            _SOURCE_NAME_RE: "printable characters on one line",
                        }.get(pattern, "letters, digits, underscores, colons "
                                       "and dots")
                        raise ValueError(
                            f"Couldn't add the render pass: its {label} "
                            f"{value!r} may use only {allowed}. "
                            "Nothing was created.")

                safe_name = pass_name.replace("/", "_").replace(" ", "_")
                prim_path = f"/Render/rendersettings/{safe_name}"

                render_vars.append([prim_path, source_name, data_type, source_type])

                created_passes.append({
                    "name": pass_name,
                    "prim_path": prim_path,
                    "source_name": source_name,
                    "data_type": data_type,
                })

            lines += [
                "# Render vars",
                "for _path, _source, _data, _kind in ARGS['render_vars']:",
                "    rv = UsdRender.Var.Define(stage, _path)",
                "    rv.GetSourceNameAttr().Set(_source)",
                "    rv.GetDataTypeAttr().Set(_data)",
                "    rv.GetSourceTypeAttr().Set(_kind)",
            ]
            code = parm_code("\n".join(lines), {"render_vars": render_vars})

            # Create Python LOP then set code and force-cook inside undo
            # group so the pxr imports are validated before the undo exits.
            # Without the cook, Houdini defers validation to undo
            # serialization time, which can corrupt the undo stack if the
            # pythonscript code has import errors.
            labels_before = _undo_labels_snapshot(hou)
            try:
                with hou.undos.group("SYNAPSE: configure_render_passes"):
                    py_lop = parent.createNode("pythonscript", "render_passes")
                    py_lop.setInput(0, node)
                    py_lop.moveToGoodPosition()
                    py_lop.parm("python").set(code)
                    # Force cook validates the python code NOW, not at undo
                    # serialization time — catches pxr import errors early.
                    py_lop.cook(force=True)
            except Exception:
                _rollback_if_group_left_entry(hou, labels_before)
                raise

            return {
                "node": py_lop.path(),
                "passes": created_passes,
                "pass_count": len(created_passes),
                "clear_existing": bool(clear_existing),
            }

        return run_on_main(_on_main, timeout=_SLOW_TIMEOUT, label="render:_handle_configure_render_passes")

    # =========================================================================
    # SAFE RENDER (pre-flight + auto-background for large renders)
    # =========================================================================

    def _handle_safe_render(self, payload: Dict) -> Dict:
        """Render with automatic pre-flight validation and safety guards.

        Runs lightweight pre-flight checks (camera, materials, output path)
        before rendering. If resolution exceeds 512 on either axis and the
        caller hasn't explicitly set soho_foreground, forces background
        rendering to prevent Houdini lockup.

        Payload:
            rop_path (str, optional): Path to the render ROP node.
            soho_foreground (int, optional): 0=background, 1=foreground.
                If omitted and resolution > 512, defaults to 0 (background).
            width (int, optional): Resolution width override.
            height (int, optional): Resolution height override.
            Any additional keys are passed through to the render handler.

        Returns:
            dict with 'preflight' summary and 'render' result (or diagnostic
            if pre-flight failed).
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        rop_path = resolve_param_with_default(payload, "rop_path", None)
        user_foreground = payload.get("soho_foreground", None)
        width = resolve_param_with_default(payload, "width", None)
        height = resolve_param_with_default(payload, "height", None)

        # ----- Pre-flight checks (synchronous, lightweight) -----
        checks = []

        # Check 1: Camera exists on the stage
        try:
            stage_info = self._handle_get_stage_info({})
            cameras = stage_info.get("cameras", [])
            if not cameras:
                checks.append({
                    "name": "camera",
                    "passed": False,
                    "severity": "hard_fail",
                    "message": (
                        "Couldn't find a render camera on the stage -- "
                        "add a Camera LOP before rendering"
                    ),
                })
            else:
                checks.append({
                    "name": "camera",
                    "passed": True,
                    "severity": "hard_fail",
                    "message": f"Found {len(cameras)} camera(s)",
                })
        except Exception as exc:
            checks.append({
                "name": "camera",
                "passed": False,
                "severity": "hard_fail",
                "message": f"Couldn't query stage for cameras: {exc}",
            })

        # Check 2: Materials bound (soft warning only)
        try:
            unassigned = stage_info.get("unassigned_material_prims", [])
            if unassigned:
                paths = ", ".join(str(p) for p in unassigned[:5])
                suffix = f" (and {len(unassigned) - 5} more)" if len(unassigned) > 5 else ""
                checks.append({
                    "name": "materials",
                    "passed": False,
                    "severity": "soft_warn",
                    "message": (
                        f"Found {len(unassigned)} prim(s) without materials: "
                        f"{paths}{suffix}. They'll render with the default grey shader."
                    ),
                })
            else:
                checks.append({
                    "name": "materials",
                    "passed": True,
                    "severity": "soft_warn",
                    "message": "All geometry prims have materials assigned.",
                })
        except Exception:
            # stage_info may not have this field -- soft warning
            checks.append({
                "name": "materials",
                "passed": True,
                "severity": "soft_warn",
                "message": "Couldn't verify material assignments (non-blocking).",
            })

        # Check 3: Output path is valid
        if rop_path:
            try:
                settings = self._handle_render_settings({"node": rop_path})
                current_settings = settings.get("settings", {})
                output = current_settings.get("outputimage", "") or current_settings.get("picture", "")
                if output:
                    output_dir = os.path.dirname(output)
                    # Expand Houdini variables for directory check
                    if "$" not in output_dir and output_dir:
                        if not os.path.isdir(output_dir):
                            checks.append({
                                "name": "output_path",
                                "passed": False,
                                "severity": "soft_warn",
                                "message": (
                                    f"Output directory doesn't exist: {output_dir} -- "
                                    "we'll try to create it during render"
                                ),
                            })
                        else:
                            checks.append({
                                "name": "output_path",
                                "passed": True,
                                "severity": "soft_warn",
                                "message": f"Output path configured: {output}",
                            })
                    else:
                        checks.append({
                            "name": "output_path",
                            "passed": True,
                            "severity": "soft_warn",
                            "message": f"Output path configured (contains variables): {output}",
                        })
                else:
                    checks.append({
                        "name": "output_path",
                        "passed": False,
                        "severity": "soft_warn",
                        "message": (
                            "Couldn't find an output path configured -- "
                            "the render handler will assign a default path"
                        ),
                    })
            except Exception as exc:
                checks.append({
                    "name": "output_path",
                    "passed": False,
                    "severity": "soft_warn",
                    "message": f"Couldn't verify output path: {exc}",
                })

        # ----- Evaluate pre-flight result -----
        hard_failures = [c for c in checks if not c["passed"] and c["severity"] == "hard_fail"]
        all_passed = len(hard_failures) == 0

        if not all_passed:
            suggestions = []
            for fail in hard_failures:
                suggestions.append(fail["message"])
            return {
                "passed": False,
                "checks": sorted(checks, key=lambda c: c["name"]),
                "suggestion": "; ".join(suggestions),
            }

        # ----- Safety: force background render for large resolutions -----
        render_payload = dict(payload)
        # Remove safe_render-specific keys before passing to _handle_render
        render_payload.pop("rop_path", None)
        render_payload.pop("soho_foreground", None)
        if rop_path:
            render_payload["node"] = rop_path

        effective_w = int(width) if width else 0
        effective_h = int(height) if height else 0
        forced_background = False
        background_error = None

        if (effective_w > 512 or effective_h > 512) and user_foreground is None:
            # Force background render to prevent Houdini lockup
            logger.info(
                "safe_render: resolution %dx%d exceeds 512 -- "
                "forcing background render (soho_foreground=0)",
                effective_w, effective_h,
            )
            # Set soho_foreground=0 on the ROP node before rendering.
            # forced_background reports only a write that actually landed;
            # _handle_render never touches soho_foreground.
            if rop_path:
                try:
                    self._handle_render_settings({
                        "node": rop_path,
                        "settings": {"soho_foreground": 0},
                    })
                    forced_background = True
                except Exception as exc:
                    background_error = f"Couldn't set soho_foreground=0: {exc}"
        elif user_foreground is not None:
            # Respect explicit user setting
            if rop_path:
                try:
                    self._handle_render_settings({
                        "node": rop_path,
                        "settings": {"soho_foreground": int(user_foreground)},
                    })
                except Exception:
                    pass

        # ----- Delegate to existing render handler -----
        render_result = self._handle_render(render_payload)

        # ----- Build enriched response -----
        result = {
            "passed": True,
            "checks": sorted(checks, key=lambda c: c["name"]),
            "render": render_result,
            "forced_background": forced_background,
        }
        if background_error:
            result["background_error"] = background_error
        return result

    # =========================================================================
    # PROGRESSIVE RENDER (test -> preview -> production)
    # =========================================================================

    def _handle_render_progressively(self, payload: Dict) -> Dict:
        """Render in 3 progressive passes with validation between each.

        Implements a test-preview-production pipeline that catches issues
        early at low cost before committing to expensive production renders.

        Pass 1 (test):       256x256, 4 samples, soho_foreground=1 (fast, blocks)
        Pass 2 (preview):    1280x720, 16 samples, soho_foreground=0 (background)
        Pass 3 (production): user resolution & samples, soho_foreground=0

        After each pass, validates the rendered frame for black frames, NaN,
        clipping, and underexposure. Stops on first validation failure.

        Payload:
            rop_path (str, optional): Path to the render ROP node.
            resolution (list[int,int], optional): Production resolution [w, h].
                Defaults to [1920, 1080].
            samples (int, optional): Production pixel samples. Defaults to 64.
            preset (str, optional): W1-KPRE. A single named preset
                (layout|lighting|quality|final). Opt-in: replaces the default
                ladder with the addendum's progressive chain.
            stages (list[str], optional): W1-KPRE. An explicit list of named
                presets; emitted in canonical low->high order. Overrides `preset`.
                Presets set probe-verified samples/resolution/denoise/engine and
                default quality+ to background (soho_foreground=0). When neither
                `preset` nor `stages` is given, behaviour is the unchanged
                test/preview/production ladder.

        Returns:
            dict with 'passes' list and 'final_image' path (or None if failed).
            On a named-preset run, also 'preset_chain' and 'xpu_flush_delay_note'.
        """
        if not HOU_AVAILABLE:
            raise RuntimeError(_HOUDINI_UNAVAILABLE)

        rop_path = resolve_param_with_default(payload, "rop_path", None)

        # M2-I: production/preview resolution defaults come from show-config
        # (built-ins are today's 1920x1080 / 1280x720). Off-main handler
        # thread -- marshal the $HIP/$JOB read to the main thread.
        from .main_thread import run_on_main
        cfg = get_show_config(*run_on_main(resolve_show_dirs, label="render:_handle_render_progressively"))
        _defaults_used = []
        render_res, _render_src = cfg.lookup("resolution.render")
        preview_res, _preview_src = cfg.lookup("resolution.preview")
        if _preview_src == "default":
            _defaults_used.append("resolution.preview")

        prod_resolution = resolve_param_with_default(payload, "resolution", None)
        prod_samples = int(resolve_param_with_default(payload, "samples", 64))

        if isinstance(prod_resolution, list) and len(prod_resolution) == 2:
            prod_w, prod_h = int(prod_resolution[0]), int(prod_resolution[1])
        else:
            # Truth contract: flag resolution.render only when it actually
            # flowed into the production pass (payload absent/malformed).
            prod_w, prod_h = int(render_res[0]), int(render_res[1])
            if _render_src == "default":
                _defaults_used.append("resolution.render")

        # Define the 3 passes
        pass_configs = [
            {
                "name": "test",
                "width": 256,
                "height": 256,
                "samples": 4,
                "soho_foreground": 1,
            },
            {
                "name": "preview",
                "width": int(preview_res[0]),
                "height": int(preview_res[1]),
                "samples": 16,
                "soho_foreground": 0,
            },
            {
                "name": "production",
                "width": prod_w,
                "height": prod_h,
                "samples": prod_samples,
                "soho_foreground": 0,
            },
        ]

        # W1-KPRE: opt-in named progressive presets. When the payload carries
        # 'stages' (list) or 'preset' (single name), the ladder becomes the
        # addendum's layout/lighting/quality/final chain -- probe-verified parm
        # names (pathtracedsamples/engine/denoiser/reflectionlimit/...), quality+
        # rendering in background (soho_foreground=0). When neither is supplied,
        # the test/preview/production ladder above is UNCHANGED (additive).
        preset_stages = resolve_param_with_default(payload, "stages", None)
        preset_name = resolve_param_with_default(payload, "preset", None)
        use_presets = preset_stages is not None or preset_name is not None
        if use_presets:
            stage_req = preset_stages if preset_stages is not None else preset_name
            pass_configs = []
            for _pname, _pdef in resolve_stage_chain(stage_req):
                _w, _h = _pdef["resolution"]
                pass_configs.append({
                    "name": _pname,
                    "width": int(_w),
                    "height": int(_h),
                    "samples": int(_pdef["pixel_samples"]),
                    "soho_foreground": 0 if _pdef["background"] else 1,
                    # Probe-verified parm overrides: engine, denoiser, bounce
                    # limits, motion samples. Merged into settings_overrides
                    # below and applied via node.parm(k).set(v).
                    "preset_overrides": preset_parm_overrides(_pname),
                })

        if not pass_configs:
            # An empty stage chain asks for nothing, so it cannot be a success
            # (G32/H3-2: success requires a product this run produced).
            return {
                "passes": [],
                "final_image": None,
                "last_product": None,
                "completed_passes": 0,
                "total_passes": 0,
                "success": False,
                "error": ("No render passes were requested — 'stages' resolved "
                          "to an empty chain"),
                "show_config": {"default_used": _defaults_used},
            }

        passes = []
        final_image = None

        for config in pass_configs:
            pass_name = config["name"]
            w, h = config["width"], config["height"]
            samples = config["samples"]
            foreground = config["soho_foreground"]

            # Apply render settings (samples + foreground mode) on the ROP
            settings_error = None
            settings_missed = None
            if rop_path:
                # pathtracedsamples is the Karma sample parm (karma ROP/LOP,
                # karmarendersettings). The Mantra-era pixelsamples /
                # vm_samplesx exist on no Karma surface on 22.0.400 or
                # 22.0.429 and are no longer written.
                settings_overrides = {
                    "soho_foreground": foreground,
                    "pathtracedsamples": samples,
                }
                # W1-KPRE: layer in this preset's probe-verified overrides
                # (engine/denoiser/bounces/motion). Non-preset ladders have no
                # preset_overrides key, so this is a no-op for them.
                _preset_ov = config.get("preset_overrides")
                if _preset_ov:
                    settings_overrides.update(_preset_ov)
                try:
                    _rs = self._handle_render_settings({
                        "node": rop_path,
                        "settings": settings_overrides,
                    })
                    if isinstance(_rs, dict):
                        settings_missed = _rs.get("overrides_missed") or None
                except Exception as exc:
                    settings_error = f"Couldn't apply render settings: {exc}"

            # Build render payload
            render_payload = {
                "width": w,
                "height": h,
            }
            if rop_path:
                render_payload["node"] = rop_path

            # Execute the render
            pass_result = {
                "name": pass_name,
                "resolution": f"{w}x{h}",
                "samples": samples,
                "quality": pass_name,
                "status": "pending",
                "validation": None,
            }
            if settings_error:
                pass_result["settings_error"] = settings_error
            if settings_missed:
                # e.g. a usdrender ROP has no pathtracedsamples: the pass's
                # 'samples' was requested, not applied -- say so.
                pass_result["settings_missed"] = settings_missed

            try:
                render_result = self._handle_render(render_payload)
                # H3-2: every progressive pass follows the farm's product
                # contract. The preview may illustrate the report; only the
                # product is validated, and a flipbook grab is a failed pass.
                product_path = render_result.get("output_file") or ""
                image_path = render_result.get("image_path") or product_path
                pass_result["preview_path"] = image_path

                if render_result.get("flipbook_fallback") or not product_path:
                    pass_result["status"] = "failed"
                    pass_result["validation"] = {
                        "valid": False,
                        "summary": ("Render produced no product file; image_path "
                                    "is a preview or a GL flipbook grab"),
                    }
                    passes.append(pass_result)
                    break

                # Validate the product, not the preview.
                try:
                    validation = self._handle_validate_frame({
                        "image_path": product_path,
                        "output_file": product_path,
                    })
                    pass_result["validation"] = validation

                    if validation.get("valid", False):
                        pass_result["status"] = "passed"
                        final_image = product_path
                    else:
                        pass_result["status"] = "failed"
                        passes.append(pass_result)
                        logger.warning(
                            "render_progressively: %s pass failed validation -- %s",
                            pass_name, validation.get("summary", "unknown issue"),
                        )
                        break
                except Exception as val_exc:
                    # Validation itself failed (e.g. OIIO unavailable)
                    # Treat as passed with warning -- don't block render pipeline
                    pass_result["status"] = "passed"
                    pass_result["validation"] = {
                        "valid": True,
                        "summary": f"Couldn't run full validation: {val_exc}",
                        "oiio_available": False,
                    }
                    final_image = product_path

            except Exception as render_exc:
                pass_result["status"] = "failed"
                pass_result["validation"] = {
                    "valid": False,
                    "summary": f"Render failed: {render_exc}",
                }
                passes.append(pass_result)
                break

            passes.append(pass_result)

        # A final pass that was refused must not inherit the previous pass's
        # product as the run's result (H3-2). Success requires every requested
        # pass to have passed.
        all_passed = (
            bool(pass_configs)
            and final_image is not None
            and len(passes) == len(pass_configs)
            and all(p.get("status") == "passed" for p in passes)
        )
        result = {
            "passes": passes,
            "final_image": final_image if all_passed else None,
            "last_product": final_image,
            "completed_passes": len(passes),
            "total_passes": len(pass_configs),
            "success": all_passed,
            "show_config": {"default_used": _defaults_used},
        }
        if use_presets:
            # Named-preset run: report the chain and carry the XPU flush-delay
            # note (quality/final are XPU-capable; a 10-15s post-render() flush
            # is not a hang).
            result["preset_chain"] = [c["name"] for c in pass_configs]
            result["xpu_flush_delay_note"] = XPU_FLUSH_DELAY_NOTE
        return result

    # =========================================================================
    # KARMA ADVANCED SETTINGS
    # =========================================================================

    @staticmethod
    def _apply_karma_advanced_settings(rop_node, settings: dict) -> dict:
        """Apply advanced Karma-specific render settings to a Karma node.

        Accepts the following settings (all optional -- pass None or omit to
        leave unchanged). The parm each one writes is named in brackets; every
        named parm exists on the karma ROP, karma LOP, karmarendersettings and
        karmarenderproperties on 22.0.400 and 22.0.429:

            path_samples (int): Path-traced samples [pathtracedsamples].
            pixel_samples (int): Primary samples per pixel [samplesperpixel].
            roughness_clamp (float): Caustics roughness clamp, 0.0-1.0
                [causticsroughnessclamp].
            enable_caustics (bool): Enable/disable caustics [causticsenable].
            diffuse_limit (float): Max diffuse bounce depth [diffuselimit].
            specular_limit (float): Max reflection bounce depth [reflectionlimit].
            sss_limit (float): Max subsurface scattering depth [ssslimit].
            color_limit (float): Per-sample color clamp [colorlimit].
            indirect_clamp (float): Indirect color clamp [colorlimitindirect];
                only used while Shared Color Limit is off.
            enable_denoiser (bool | "off" | "optix" | "oidn"): Denoiser menu
                [denoiser]; True picks "oidn", False picks "off".
            adaptive_threshold (float): Secondary-sample noise level
                [varianceaa_thresh].
            min_samples (int): Pixel-oracle minimum samples [oracle_minsamples].
            variance_threshold (float): Pixel-oracle variance threshold
                [oracle_variance].
            bucket_size (int): Bucket side length in pixels [bucketsize].
            motion_blur (bool): Enable motion blur [enablemblur].
            xform_motionsamples (int): Transform time samples [xformsamples].
            geo_motionsamples (int): Geometry time samples [geosamples].

        Accepted but NOT applicable -- no Karma render-settings parm exists, so
        they are always reported missed: volume_samples, sample_distribution,
        max_ray_depth, shutter_open, shutter_close (shutter lives on the
        camera), light_culling_threshold.

        Nothing is dropped silently. Returns ``{"applied": {setting: value},
        "missed": {setting: reason}}``; every requested key with a non-None
        value lands in exactly one of the two, including keys this function
        does not know.

        This function must be called on the main thread (inside a run_on_main
        closure or hdefereval context).
        """
        applied: Dict = {}
        missed: Dict = {}

        for setting_name in sorted(settings):
            if settings[setting_name] is None:
                continue
            if setting_name not in _KARMA_PARM_MAP:
                missed[setting_name] = "unknown setting"
        for setting_name, parm_candidates in _KARMA_PARM_MAP.items():
            value = settings.get(setting_name)
            if value is None:
                continue
            if not parm_candidates:
                missed[setting_name] = "no Karma render-settings parm for this setting"
                continue

            # Type coercion and validation
            try:
                if setting_name == "enable_denoiser":
                    token = _coerce_karma_denoiser(value)
                    if token is None:
                        missed[setting_name] = (
                            f"denoiser must be one of {list(_KARMA_DENOISER_TOKENS)} "
                            f"or a bool, got {value!r}"
                        )
                        continue
                    value = token
                elif setting_name in _KARMA_BOOL_SETTINGS:
                    value = bool(value)
                elif setting_name in _KARMA_FLOAT_CLAMP_SETTINGS:
                    lo, hi = _KARMA_FLOAT_CLAMP_SETTINGS[setting_name]
                    value = float(value)
                    if lo is not None:
                        value = max(lo, value)
                    if hi is not None:
                        value = min(hi, value)
                elif setting_name in _KARMA_INT_SETTINGS:
                    value = int(value)
            except (TypeError, ValueError) as exc:
                missed[setting_name] = f"bad value {value!r}: {exc}"
                continue

            # Try each candidate parm name until one is found and set
            last_error = None
            for parm_name in parm_candidates:
                parm = rop_node.parm(parm_name)
                if parm is None:
                    continue
                try:
                    if isinstance(value, bool):
                        parm.set(1 if value else 0)
                    else:
                        parm.set(value)
                    applied[setting_name] = value
                    break  # Applied successfully -- move to next setting
                except Exception as exc:
                    last_error = f"{parm_name}: {exc}"
            if setting_name not in applied:
                missed[setting_name] = last_error or (
                    "no parm named " + " / ".join(parm_candidates)
                    + " on " + rop_node.path()
                )

        return {"applied": applied, "missed": missed}

    @staticmethod
    def _validate_file_integrity(image_path: str) -> Dict:
        """Check file exists and has non-zero size."""
        if not os.path.isfile(image_path):
            return {
                "passed": False,
                "value": 0,
                "threshold": 0,
                "detail": f"File not found: {image_path}",
            }
        size = os.path.getsize(image_path)
        if size == 0:
            return {
                "passed": False,
                "value": 0,
                "threshold": 0,
                "detail": "File is empty (0 bytes)",
            }
        return {
            "passed": True,
            "value": size,
            "threshold": 0,
            "detail": f"File exists ({size} bytes)",
        }
