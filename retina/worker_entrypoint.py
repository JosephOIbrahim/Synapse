"""Supervised RETINA worker: one request in, one result out (NR-WORKER-SUPERVISED).

Run by the R4 CPU worker interpreter (CPython 3.12.10 with cv2, numpy and the cp312
OpenImageIO wheel), never by Houdini::

    <worker python> -E -s -B -m retina.worker_entrypoint <request.json>

with the repository root as the working directory (it is also put on ``sys.path``
from this file's own location, so running the file by path works too). The host
side is ``python/synapse/host/retina_worker.py``; only paths and small JSON cross.

Request (``<name>.json``), protocol :data:`PROTOCOL`::

    {"protocol": PROTOCOL, "request_id": <str>, "op": <str>, "product": <abs path>,
     "subimage": <int >= 0>, "roots": [<abs dir>, ...], "mask": "beside_frame"|"none",
     "now": <ISO timestamp str or null>}

Result (``<name>.result.json`` beside the request, written atomically: ``.part``
then ``os.replace``)::

    {"protocol", "request_id", "op", "status": "ok"|"refused"|"error",
     "code": <str or null>, "pass": True|False|None, "reason": <str or null>,
     "check": <retina.events.make_check record>,
     "event": <retina.events.make_event, tier 1, checks == [check]>,
     "mask_path": <str or null>}

Rules:

* Only ops in :data:`ALLOWED_OPS` (owner ruling QC-Q7: the firefly scan is the only
  quality check) and :data:`SIGHT_OPS` (below) run. Anything else is ``refused`` /
  ``op_not_allowed``.
* The product must resolve (``realpath``, symlinks and ``..`` followed) inside one
  of the declared read-only roots (I-6), else ``refused`` / ``outside_roots``. The
  check runs before any pixel is read.
* The mask path is never taken from the request: the only policies are
  ``beside_frame`` (owner ruling QC-Q4, :func:`mask_path_for`) and ``none``. A
  mask path that already exists as a link, junction, reparse point or multiply
  hard-linked file, or whose realpath leaves the frame's folder, is ``refused`` /
  ``unsafe_mask_path`` before the frame is read (:func:`_check_mask_path`).
* ``pass`` is the check's verdict; ``reason`` is set exactly when ``pass`` is None.
* Any exception becomes an ``error`` result with ``pass`` None and the reason; a
  request that cannot be parsed still gets a result, because the result path comes
  from argv, not from the request. Exit status 0 means a result was written.

Sight's three ops (docs/SIGHT.md) use the same envelope with other request fields:

* ``change`` compares pictures. Request: ``{"before": [<abs path>, ...], "after":
  [...], "mode": "viewport"|"render", "picture": <abs .png path or "">, "roots"}``;
  no ``product``, ``subimage`` or ``mask``. Every path must resolve inside a root.
  ``picture`` is the one output path a request may name, because the host has to know
  where to look: it must end in .png, have its folder inside a root, and pass the
  mask's link checks, all before any picture is read. The result carries ``finding``,
  the fields of ``synapse.sight.contract.Finding`` plus ``why_cpu``, ``noise`` and
  ``excluded_pixels``. With ``"look": true`` (optional; the protocol tag is unchanged
  because a request without it is answered as before) the result also carries ``look``,
  as for ``check``, about the last ``after`` picture, so that one start does both.
* ``check`` looks at one picture. Request: ``{"look_at": <abs path>, "mode":
  "viewport"|"render", "subject": [x0, y0, x1, y1] or null, "roots"}``; it writes no
  file. The result carries ``look``, what ``retina.picture_checks.look`` returns.
* ``hello`` takes no path. It loads OpenCV, NumPy and OpenImageIO and the result
  carries ``hello``: their versions, and whether a graphics card can be used.

Their ``pass`` is True when the op could answer, else None. None of them passes or fails
a picture: ``look`` holds one answer per question, for the artist to weigh.

Imports nothing from ``synapse`` and never ``hou``. The frame reader and the scan
(which need OpenImageIO, numpy and cv2) are imported inside the operation, so a
refusal never depends on them.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from retina.events import make_check, make_event  # noqa: E402 - after the sys.path line

#: Request/result protocol tag; the host adapter carries its own copy.
PROTOCOL = "synapse.retina.worker/1"

#: The only operations this worker runs (owner ruling QC-Q7).
ALLOWED_OPS = frozenset({"fireflies"})

#: Sight's operations (docs/SIGHT.md): they compare or report, and judge nothing.
SIGHT_OPS = frozenset({"change", "check", "sequence", "hello"})

#: Mask policies a request may name. The path itself is always computed here.
MASK_POLICIES = frozenset({"beside_frame", "none"})

#: Name of the check each op produces (``retina.firefly_scan.firefly_check``'s).
CHECK_NAMES = {"fireflies": "firefly_scan", "change": "picture_change", "check": "picture_check",
               "sequence": "picture_sequence", "hello": "worker_hello"}

#: What an op's event says it is about.
_CLAIMS = {"change": "comparison of two pictures", "check": "check of one picture",
           "sequence": "one job over a run of frames",
           "hello": "check of the worker's Python"}

#: Most pictures per end of a ``change`` request.
MAX_PICTURES = 4
#: Largest picture read: 8192x8192. A bigger one would need several GB.
MAX_PICTURE_PIXELS = 2**26
#: Largest file part read, in values, all channels counted: 2 GB as float32.
MAX_PICTURE_VALUES = 2**29
CHANGE_MODES = frozenset({"viewport", "render"})
#: Widest comparison picture, all three panels together.
PICTURE_WIDTH = 1600

#: A request is a few hundred bytes; anything past this is not a request.
MAX_REQUEST_BYTES = 64 * 1024

_MAX_ID_LEN = 128


class Refusal(Exception):
    """The request is refused; ``code`` is machine-readable, the message says why."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code


def result_path_for(request_path: str) -> str:
    """``<dir>/<name>.json`` -> ``<dir>/<name>.result.json`` (beside the request)."""
    # PLAN_GAP: PLAN.md item 1 says the result JSON goes beside the frame; the
    # builder brief says beside the request. Implemented as: beside the request
    # (the host's per-call temp directory), so the read-only root only ever gains
    # the mask.
    base = request_path[: -len(".json")] if request_path.lower().endswith(".json") else request_path
    return base + ".result.json"


def mask_path_for(product: str, subimage: int) -> str:
    """The firefly mask beside the frame: ``beauty.0001.exr`` -> ``beauty.0001.fireflies.png``
    (``beauty.0001.sub2.fireflies.png`` for subimage 2)."""
    # PLAN_GAP: QC-Q4 rules the mask goes beside the frame, not its name.
    # Implemented as: the frame's stem + ".fireflies.png" (".subN" before it for a
    # non-zero subimage), written for clean frames too (an all-zero mask).
    directory, name = os.path.split(product)
    stem = os.path.splitext(name)[0]
    if subimage:
        stem = f"{stem}.sub{int(subimage)}"
    return os.path.join(directory, f"{stem}.fireflies.png")


#: ``stat.FILE_ATTRIBUTE_REPARSE_POINT`` (Windows); spelled out so the check does
#: not depend on the constant existing on every platform's ``stat`` module.
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _is_link(path: str) -> bool:
    """True when ``path`` itself (not its target) is a symlink, a junction or any
    other Windows reparse point. ``lstat`` never follows the final component."""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None and isjunction(path):
        return True
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & _FILE_ATTRIBUTE_REPARSE_POINT)


def _check_mask_path(mask_path: str, frame_dir: str) -> None:
    """Refuse a mask path the write could follow out of the frame's folder.

    ``frame_dir`` is the folder of the product's realpath. Refused (``unsafe_mask_path``)
    when the mask path already exists as a link of any kind (``lexists``, so a
    dangling link counts), as a file with more than one hard link (a write through
    it lands in the other name too), or when its realpath is not directly inside
    ``frame_dir``. Called before the frame is read, so nothing is written.

    Residual: a link planted between this check and the write is not caught.
    """
    if os.path.lexists(mask_path):
        if _is_link(mask_path):
            raise Refusal("unsafe_mask_path",
                          f"mask path {mask_path!r} is a link or reparse point; the worker "
                          f"never writes through one")
        try:
            links = os.lstat(mask_path).st_nlink
        except OSError as exc:
            raise Refusal("unsafe_mask_path",
                          f"mask path {mask_path!r} cannot be inspected: {type(exc).__name__}: {exc}") from None
        if links > 1:
            raise Refusal("unsafe_mask_path",
                          f"mask path {mask_path!r} has {links} hard links; a write would reach "
                          f"the other names too")
    real_dir = os.path.normcase(os.path.dirname(os.path.realpath(mask_path)))
    if real_dir != os.path.normcase(frame_dir):
        raise Refusal("unsafe_mask_path",
                      f"mask path {mask_path!r} resolves to {os.path.realpath(mask_path)!r}, "
                      f"outside the frame's folder {frame_dir!r}")


def _norm(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _inside(path: str, root: str) -> bool:
    """True when ``path`` is ``root`` or below it (both already normalised)."""
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:  # different drives on Windows
        return False


def _read_request(request_path: str) -> Dict[str, Any]:
    try:
        size = os.path.getsize(request_path)
    except OSError as exc:
        raise Refusal("bad_request", f"cannot read the request file: {type(exc).__name__}: {exc}") from None
    if size > MAX_REQUEST_BYTES:
        raise Refusal("bad_request", f"request is {size} bytes, over the {MAX_REQUEST_BYTES} byte cap")
    try:
        with open(request_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise Refusal("bad_request", f"request is not readable JSON: {type(exc).__name__}: {exc}") from None
    if not isinstance(data, dict):
        raise Refusal("bad_request", f"request is a JSON {type(data).__name__}, not an object")
    return data


def _roots(req: Dict[str, Any]) -> List[str]:
    """The request's declared roots, normalised; refused when there is none or one is bad."""
    roots = req.get("roots")
    if not isinstance(roots, list) or not roots:
        raise Refusal("bad_request", "no read-only roots declared; the worker reads nothing without one")
    norm_roots: List[str] = []
    for root in roots:
        if not isinstance(root, str) or not root or not os.path.isabs(root):
            raise Refusal("bad_request", f"root {root!r} is not an absolute path")
        if not os.path.isdir(root):
            raise Refusal("bad_request", f"root {root!r} is not an existing directory")
        norm_roots.append(_norm(root))
    return norm_roots


def _validate(req: Dict[str, Any]) -> Tuple[str, int, str, Optional[str]]:
    """Check the request; return ``(product_realpath, subimage, mask_policy, now)``.

    Order matters: the op is judged before any path, and the roots before the
    product is touched.
    """
    if req.get("protocol") != PROTOCOL:
        raise Refusal("bad_request", f"protocol {req.get('protocol')!r} is not {PROTOCOL!r}")
    op = req.get("op")
    if not isinstance(op, str) or op not in ALLOWED_OPS:
        raise Refusal("op_not_allowed", f"op {op!r} is not in the allowlist {sorted(ALLOWED_OPS | SIGHT_OPS)}")

    norm_roots = _roots(req)
    product = req.get("product")
    if not isinstance(product, str) or not product or not os.path.isabs(product):
        raise Refusal("bad_request", f"product {product!r} is not an absolute path")
    real = os.path.realpath(product)
    if not any(_inside(os.path.normcase(real), r) for r in norm_roots):
        raise Refusal("outside_roots",
                      f"product {product!r} resolves to {real!r}, outside the declared read-only roots")

    subimage = req.get("subimage", 0)
    if isinstance(subimage, bool) or not isinstance(subimage, int) or subimage < 0:
        raise Refusal("bad_request", f"subimage {subimage!r} is not a whole number >= 0")

    mask = req.get("mask", "beside_frame")
    if mask not in MASK_POLICIES:
        raise Refusal("bad_mask_policy",
                      f"mask policy {mask!r} is not one of {sorted(MASK_POLICIES)}; "
                      f"the mask path is never taken from a request")

    now = req.get("now")
    if now is not None and not isinstance(now, str):
        raise Refusal("bad_request", f"now {now!r} is not a string")
    return real, subimage, mask, now


def _run_fireflies(product: str, subimage: int, mask: str) -> Tuple[Dict[str, Any], Optional[str]]:
    """frame_reader -> fireflies -> firefly_check; return ``(check, mask_path)``.

    The mask path is checked (:func:`_check_mask_path`) before the frame is read or
    any module that writes is imported, so an unsafe one is refused with no write.

    ``backend="auto"``: the noise step runs on the card when this interpreter's cv2 is a
    CUDA build and the card is free enough, else on the CPU. The check's ``backend``
    extra says which. With the stock CPU wheel nothing of CUDA is loaded.
    """
    mask_path = mask_path_for(product, subimage) if mask == "beside_frame" else None
    if mask_path is not None:
        _check_mask_path(mask_path, os.path.dirname(product))

    from retina.firefly_scan import firefly_check, fireflies
    from retina.frame_reader import read_frame

    rgb, info = read_frame(product, subimage=subimage)
    result = fireflies(rgb, origin=info["origin"], reader=info["reader"], mask_path=mask_path,
                       backend="auto")
    return firefly_check(result), result.get("mask_path")


def _validate_check(req: Dict[str, Any]) -> Tuple[str, str, Optional[List[float]]]:
    """Check a ``check`` request; return ``(picture, mode, subject box)``."""
    norm_roots = _roots(req)
    path = req.get("look_at")
    if not isinstance(path, str) or not os.path.isabs(path) or not path.lower().endswith((".exr", ".png")):
        raise Refusal("bad_request", f"picture {path!r} is not an absolute .exr or .png path")
    real = os.path.realpath(path)
    if not any(_inside(os.path.normcase(real), r) for r in norm_roots):
        raise Refusal("outside_roots", f"picture {path!r} resolves to {real!r}, outside the declared roots")
    mode = req.get("mode")
    if not isinstance(mode, str) or mode not in CHANGE_MODES:
        raise Refusal("bad_request", f"mode {mode!r} is not one of {sorted(CHANGE_MODES)}")
    box = req.get("subject")
    if box is not None and not (
            isinstance(box, list) and len(box) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= 1 for v in box)
            and box[0] <= box[2] and box[1] <= box[3]):
        raise Refusal("bad_request", f"subject {box!r} is not a box of fractions")
    return real, mode, box


def _validate_sequence(req: Dict[str, Any]) -> Dict[str, Any]:
    """Check a ``sequence`` request; return the arguments of ``retina.sequence.run``.
    Every frame's path is resolved and held to the roots before any is read."""
    from retina.sequence import JOBS, MAX_FRAMES, MAX_WORKERS, frame_path

    norm_roots = _roots(req)
    job, mode, patterns = req.get("job"), req.get("mode"), req.get("patterns")
    if not isinstance(job, str) or job not in JOBS:
        raise Refusal("bad_request", f"job {job!r} is not one of {JOBS}")
    if not isinstance(mode, str) or mode not in CHANGE_MODES:
        raise Refusal("bad_request", f"mode {mode!r} is not one of {sorted(CHANGE_MODES)}")
    first, last, workers = req.get("first"), req.get("last"), req.get("workers", 0)
    if any(not isinstance(v, int) or isinstance(v, bool) for v in (first, last, workers)) \
            or not 0 <= last - first < MAX_FRAMES or not 0 <= workers <= MAX_WORKERS or abs(first) > 10**7:
        raise Refusal("bad_request", f"frames {first!r} to {last!r} with {workers!r} workers can't be run")
    if not isinstance(patterns, list) or len(patterns) != (2 if job == "change" else 1):
        raise Refusal("bad_request", f"{job} needs {2 if job == 'change' else 1} sequence paths")
    for pattern in patterns:
        if not isinstance(pattern, str) or not os.path.isabs(pattern) or not pattern.lower().endswith((".exr", ".png")):
            raise Refusal("bad_request", f"sequence {pattern!r} is not an absolute .exr or .png path")
        for frame in range(first, last + 1):
            try:
                path = frame_path(pattern, frame)
            except ValueError as exc:
                raise Refusal("bad_request", str(exc)) from None
            real = os.path.realpath(path)
            if not any(_inside(os.path.normcase(real), r) for r in norm_roots):
                raise Refusal("outside_roots", f"frame {path!r} resolves to {real!r}, outside the declared roots")
    return {"job": job, "patterns": patterns, "first": first, "last": last, "mode": mode, "workers": workers}


def _validate_change(req: Dict[str, Any]) -> Tuple[List[str], List[str], str, str]:
    """Check a ``change`` request; return ``(before, after, mode, picture)``, the paths
    resolved. Everything is judged before any picture is read."""
    norm_roots = _roots(req)

    def inside(path: str, what: str) -> str:
        real = os.path.realpath(path)
        if not any(_inside(os.path.normcase(real), r) for r in norm_roots):
            raise Refusal("outside_roots", f"{what} {path!r} resolves to {real!r}, outside the declared roots")
        return real

    ends = []
    for name in ("before", "after"):
        paths = req.get(name)
        if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_PICTURES:
            raise Refusal("bad_request", f"{name} is not a list of 1 to {MAX_PICTURES} pictures")
        for path in paths:
            if not isinstance(path, str) or not os.path.isabs(path) or not path.lower().endswith((".exr", ".png")):
                raise Refusal("bad_request", f"{name} picture {path!r} is not an absolute .exr or .png path")
        ends.append([inside(path, "picture") for path in paths])

    mode = req.get("mode")
    if not isinstance(mode, str) or mode not in CHANGE_MODES:
        raise Refusal("bad_request", f"mode {mode!r} is not one of {sorted(CHANGE_MODES)}")

    picture = req.get("picture", "")
    if not isinstance(picture, str):
        raise Refusal("bad_request", f"picture {picture!r} is not a path")
    if picture:
        if not os.path.isabs(picture) or not picture.lower().endswith(".png"):
            raise Refusal("unsafe_picture_path", f"picture {picture!r} is not an absolute .png path")
        folder = inside(os.path.dirname(picture), "picture folder")
        if not os.path.isdir(folder):
            raise Refusal("unsafe_picture_path", f"picture folder {folder!r} does not exist")
        picture = os.path.join(folder, os.path.basename(picture))
        try:
            _check_mask_path(picture, folder)
        except Refusal as exc:
            raise Refusal("unsafe_picture_path", str(exc).replace("mask path", "picture path", 1)) from None
        if os.path.isdir(picture):
            raise Refusal("unsafe_picture_path", f"picture {picture!r} is a folder")
        if os.path.normcase(picture) in {os.path.normcase(p) for p in ends[0] + ends[1]}:
            raise Refusal("unsafe_picture_path", "the picture would replace one of the pictures compared")
    return ends[0], ends[1], mode, picture


def _check_size(width: int, height: int, channels: int) -> None:
    if width * height > MAX_PICTURE_PIXELS or width * height * channels > MAX_PICTURE_VALUES:
        raise Refusal("too_large", f"a picture is {width}x{height} with {channels} channels, too large to compare")


def _read_png(np: Any, cv2: Any, path: str) -> Any:
    """An 8 or 16-bit sRGB .png as linear float32 R, G, B. Alpha is dropped."""
    with open(path, "rb") as fh:
        head = fh.read(33)
        if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
            raise ValueError(f"{path} is not a PNG file")
        # From the header, so that a small file cannot unpack into all of the memory.
        _check_size(int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big"), 4)
        fh.seek(0)
        data = np.frombuffer(fh.read(), np.uint8)
    # Decoded from memory: cv2.imread cannot open every Windows path.
    img = cv2.imdecode(data, cv2.IMREAD_UNCHANGED)
    if img is None or img.dtype not in (np.uint8, np.uint16):
        raise ValueError(f"{path} could not be read as an 8 or 16-bit PNG")
    if img.ndim == 2 or img.shape[2] == 1:
        img = cv2.cvtColor(img, cv2.COLOR_GRAY2RGB)
    else:
        img = cv2.cvtColor(img, cv2.COLOR_BGRA2RGB if img.shape[2] == 4 else cv2.COLOR_BGR2RGB)
    top = int(np.iinfo(img.dtype).max)
    x = np.arange(top + 1, dtype=np.float64) / top
    table = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4).astype(np.float32)
    return table[img]


def _read_exr(np: Any, path: str) -> Any:
    """The R, G, B of an .exr, placed in its display window so that positions are
    positions in the frame and two crops of one frame line up."""
    import OpenImageIO as oiio
    from retina.frame_reader import read_frame

    inp = oiio.ImageInput.open(path)
    if inp is not None:
        spec = inp.spec()
        inp.close()
        _check_size(spec.width, spec.height, spec.nchannels)
        _check_size(spec.full_width, spec.full_height, 3)
    rgb, info = read_frame(path)
    window = info["window"]
    ox, oy = info["origin"]
    full_w, full_h = window["full_width"], window["full_height"]
    if [ox, oy, window["width"], window["height"]] == [0, 0, full_w, full_h] or full_w < 1 or full_h < 1:
        return rgb
    frame = np.zeros((full_h, full_w, 3), np.float32)
    x0, y0 = max(0, ox), max(0, oy)
    x1, y1 = min(full_w, ox + window["width"]), min(full_h, oy + window["height"])
    if x1 > x0 and y1 > y0:
        frame[y0:y1, x0:x1] = rgb[y0 - oy:y1 - oy, x0 - ox:x1 - ox]
    return frame


def _draw(np: Any, cv2: Any, before: Any, after: Any, mask: Any, picture: str) -> None:
    """Write before | after | after with the changed areas outlined, as a display PNG."""
    gap = 8
    height, width = before.shape[:2]
    panel_w = min(width, (PICTURE_WIDTH - 2 * gap) // 3)
    panel_h = max(1, round(height * panel_w / width))

    def shown(linear: Any) -> Any:
        x = np.clip(np.nan_to_num(linear, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
        x = cv2.resize(x, (panel_w, panel_h), interpolation=cv2.INTER_AREA)
        x = np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(np.maximum(x, 1e-9), 1 / 2.4) - 0.055)
        return cv2.cvtColor(np.rint(x * 255).clip(0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR)

    first, second = shown(before), shown(after)
    marked = second.copy()
    if mask is not None:
        area = cv2.resize(mask.astype(np.float32), (panel_w, panel_h), interpolation=cv2.INTER_AREA)
        # Closed and widened a little, so the line runs around an area and not over it.
        area = cv2.morphologyEx((area > 0).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        area = cv2.dilate(area, np.ones((5, 5), np.uint8))
        lines, _ = cv2.findContours(area, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        # Orange on black: one of the two shows on any picture.
        cv2.drawContours(marked, lines, -1, (0, 0, 0), 4)
        cv2.drawContours(marked, lines, -1, (0, 140, 255), 2)
    bar = np.full((panel_h, gap, 3), 40, np.uint8)
    ok, data = cv2.imencode(".png", np.hstack([first, bar, second, bar, marked]))
    if not ok:
        raise ValueError("the comparison picture could not be made")
    # A new file under a name nobody else can have placed there, then one swap.
    part = f"{picture}.{os.getpid()}.part"
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data.tobytes())
        os.replace(part, picture)
    except OSError:
        os.unlink(part)
        raise


def _look_at(picture: Any, mode: str, png: bool) -> Dict[str, Any]:
    """The single-picture checks on a picture already read. A problem is its ``why``,
    so that it never costs the comparison."""
    from retina.picture_checks import look

    try:
        return look(picture, mode=mode, display=png or mode == "viewport",
                    backend="cpu" if mode == "viewport" else "auto")
    except Exception as exc:  # noqa: BLE001 - said in words, the comparison stands
        sys.stderr.write(f"picture not checked: {type(exc).__name__}: {exc}\n")
        return {"why": "the check stopped because of a problem", "checks": [], "ran_on": "cpu",
                "why_cpu": "", "took_ms": 0.0}


def _run_change(before: List[str], after: List[str], mode: str, picture: str,
                looked: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Read the pictures, compare them, and draw the comparison when one was asked for.
    A ``looked`` dict is filled with the checks on the closing picture."""
    from retina.change_scan import compare_with_mask
    from retina.firefly_scan import require_cv2, require_numpy

    np, cv2 = require_numpy(), require_cv2()

    def read(path: str) -> Any:
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        return _read_exr(np, path) if path.lower().endswith(".exr") else _read_png(np, cv2, path)

    # compare() uses the last two of each end, so no more are read.
    first, second = ([read(path) for path in end[-2:]] for end in (before, after))
    finding, mask = compare_with_mask(first, second, mode=mode)
    if looked is not None:
        looked.update(_look_at(second[-1], mode, after[-1].lower().endswith(".png")))
    finding["picture"] = ""
    if picture and first[-1].shape == second[-1].shape:
        try:
            _draw(np, cv2, first[-1], second[-1], mask, picture)
            finding["picture"] = picture
        except (OSError, ValueError, cv2.error) as exc:
            sys.stderr.write(f"comparison picture not written: {type(exc).__name__}: {exc}\n")
    return finding


def _run_check(path: str, mode: str, subject: Optional[List[float]]) -> Dict[str, Any]:
    from retina.firefly_scan import require_cv2, require_numpy
    from retina.picture_checks import look

    np, cv2 = require_numpy(), require_cv2()
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    png = path.lower().endswith(".png")
    picture = _read_png(np, cv2, path) if png else _read_exr(np, path)
    return look(picture, mode=mode, subject=subject, display=png or mode == "viewport")


def _run_sequence(asked: Dict[str, Any]) -> Dict[str, Any]:
    from retina.firefly_scan import require_cv2, require_numpy
    from retina.sequence import run

    np, cv2 = require_numpy(), require_cv2()
    return run(asked["job"], asked["patterns"], asked["first"], asked["last"], mode=asked["mode"],
               workers=asked["workers"], read=lambda path: (
                   _read_exr(np, path) if path.lower().endswith(".exr") else _read_png(np, cv2, path)))


def _device_name(cv2: Any) -> str:
    """The card's name, or "". Python's cv2 has no call for it; OpenCV prints it, so the
    print is caught."""
    import re
    import tempfile

    try:
        with tempfile.TemporaryFile() as caught:
            sys.stdout.flush()
            kept = os.dup(1)
            try:
                os.dup2(caught.fileno(), 1)
                cv2.cuda.printShortCudaDeviceInfo(cv2.cuda.getDevice())
            finally:
                os.dup2(kept, 1)
                os.close(kept)
            caught.seek(0)
            found = re.search(r'"([^"]+)"', caught.read(4096).decode("utf-8", "replace"))
        return found.group(1).strip()[:120] if found else ""
    except Exception:  # noqa: BLE001 - the name is a nicety
        return ""


def _run_hello() -> Dict[str, Any]:
    """Load what the worker needs and say what it found. Raises when something is missing."""
    from retina.backend_cuda import CudaUnavailable, cuda_status, require_room
    from retina.firefly_scan import require_cv2, require_numpy
    from retina.frame_reader import _require

    np, cv2, oiio = require_numpy(), require_cv2(), _require("OpenImageIO", "OpenImageIO")
    gpu, why = cuda_status()
    if gpu:
        try:
            require_room(512 * 2**20)       # starting CUDA alone takes about 340 MB
            cv2.cuda.GpuMat(16, 16, cv2.CV_32F).setTo((0.0, 0.0, 0.0, 0.0))
        except CudaUnavailable as exc:
            gpu, why = False, str(exc)
        except Exception as exc:  # noqa: BLE001 - a card that fails here is not usable
            gpu, why = False, f"the card did not accept an image: {type(exc).__name__}: {exc}"
    return {"opencv": cv2.__version__, "numpy": np.__version__, "openimageio": oiio.__version__,
            "gpu": gpu, "gpu_name": _device_name(cv2) if gpu else "", "gpu_why": "" if gpu else str(why)[:500]}


def _handle_sight(req: Dict[str, Any]) -> Dict[str, Any]:
    op = req["op"]
    if req.get("protocol") != PROTOCOL:
        raise Refusal("bad_request", f"protocol {req.get('protocol')!r} is not {PROTOCOL!r}")
    if op == "hello":
        hello = _run_hello()
        check = make_check(CHECK_NAMES[op], True, "OpenCV, NumPy and OpenImageIO load")
        return {**_envelope(req, "ok", None, check, None, None), "hello": hello}
    if op == "check":
        look = _run_check(*_validate_check(req))
        check = make_check(CHECK_NAMES[op], None if look["why"] else True,
                           f"inconclusive: {look['why']}" if look["why"] else f"answered {len(look['checks'])} questions")
        return {**_envelope(req, "ok", None, check, None, None), "look": look}
    if op == "sequence":
        run = _run_sequence(_validate_sequence(req))
        told = sum(row["status"] not in ("missing", "unread", "unclear") for row in run["frames"])
        check = make_check(CHECK_NAMES[op], True if told else None,
                           f"{told} of {len(run['frames'])} frames judged" if told else "inconclusive: no frame could be judged")
        return {**_envelope(req, "ok", None, check, None, None), "sequence": run}
    wanted = req.get("look", False)
    if not isinstance(wanted, bool):
        raise Refusal("bad_request", f"look {wanted!r} is not true or false")
    looked: Optional[Dict[str, Any]] = {} if wanted else None
    finding = _run_change(*_validate_change(req), looked)
    clear = finding["status"] != "unclear"
    check = make_check(CHECK_NAMES[op], True if clear else None,
                       f"compared: {finding['status']}" if clear else f"inconclusive: {finding['why']}")
    result = {**_envelope(req, "ok", None, check, None, None), "finding": finding}
    return {**result, "look": looked} if wanted else result


def _error_code(exc: BaseException) -> str:
    try:
        from retina.t1 import T1Unavailable
    except Exception:  # noqa: BLE001 - classification only
        T1Unavailable = ()  # type: ignore[assignment]
    if T1Unavailable and isinstance(exc, T1Unavailable):
        return "unavailable"
    if isinstance(exc, FileNotFoundError):
        return "not_found"
    if isinstance(exc, ValueError):
        return "unreadable"
    return "exception"


def _envelope(req: Dict[str, Any], status: str, code: Optional[str], check: Dict[str, Any],
              mask_path: Optional[str], now: Optional[str]) -> Dict[str, Any]:
    passed = check["pass"]
    product = req.get("product")
    op = req.get("op")
    claim = _CLAIMS.get(op) if isinstance(op, str) else None
    event = make_event(
        tier=1,
        claim=claim or (f"firefly scan of {product}" if isinstance(product, str) else "firefly scan"),
        checks=[check],
        proof=mask_path,
        now=now if isinstance(now, str) else None,  # type: ignore[arg-type]
    )
    return {
        "protocol": PROTOCOL,
        "request_id": req.get("request_id") if isinstance(req.get("request_id"), str) else None,
        "op": req.get("op") if isinstance(req.get("op"), str) else None,
        "status": status,
        "code": code,
        "pass": passed,
        "reason": None if passed is not None else str(check["detail"]),
        "check": check,
        "event": event,
        "mask_path": mask_path,
    }


def handle(request_path: str) -> Dict[str, Any]:
    """Process one request file; always return a result dict, never raise."""
    req: Dict[str, Any] = {}
    now: Optional[str] = None
    try:
        req = _read_request(request_path)
        rid = req.get("request_id")
        if not isinstance(rid, str) or not rid or len(rid) > _MAX_ID_LEN:
            raise Refusal("bad_request", f"request_id {rid!r} is not a non-empty string")
        if isinstance(req.get("op"), str) and req["op"] in SIGHT_OPS:
            return _handle_sight(req)
        product, subimage, mask, now = _validate(req)
        check, mask_path = _run_fireflies(product, subimage, mask)
        return _envelope(req, "ok", None, check, mask_path, now)
    except Refusal as exc:
        status, code, why = "refused", exc.code, f"refused: {exc}"
    except Exception as exc:  # noqa: BLE001 - every failure becomes a result
        status, code, why = "error", _error_code(exc), f"{type(exc).__name__}: {exc}"
    name = CHECK_NAMES.get(req.get("op"), "worker") if isinstance(req.get("op"), str) else "worker"
    check = make_check(name, None, f"inconclusive: {why}")
    return _envelope(req, status, code, check, None, now)


def write_result(result: Dict[str, Any], result_path: str) -> None:
    """Write ``result`` atomically: ``<path>.part`` then ``os.replace``."""
    part = result_path + ".part"
    with open(part, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, sort_keys=True, allow_nan=False)
    os.replace(part, result_path)


def main(argv: Optional[List[str]] = None) -> int:
    """Entry point. 0: a result was written. 2: bad command line. 3: result not written."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        sys.stderr.write("usage: python -m retina.worker_entrypoint <request.json>\n")
        return 2
    request_path = os.path.abspath(args[0])
    result = handle(request_path)
    result_path = result_path_for(request_path)
    try:
        try:
            write_result(result, result_path)
        except ValueError as exc:
            # A non-finite float in the scan's numbers (allow_nan=False): report it
            # as an error result rather than leave the host with no result at all.
            check = make_check(result["check"]["name"], None,
                               f"inconclusive: result not serialisable: {exc}")
            result.pop("finding", None)
            result.pop("hello", None)
            result.pop("look", None)
            write_result({**result, "status": "error", "code": "exception", "pass": None,
                          "reason": check["detail"], "check": check, "mask_path": None,
                          "event": make_event(tier=1, claim=result["event"]["claim"],
                                              checks=[check], proof=None,
                                              now=result["event"]["at"])},
                         result_path)
    except Exception as exc:  # noqa: BLE001 - reported on stderr, no result possible
        sys.stderr.write(f"could not write the result: {type(exc).__name__}: {exc}\n")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
