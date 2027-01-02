"""Plan and run one background write of one File Cache or Vellum I/O SOP (2.0 or later).

Vellum I/O 2.0 has every path and range parameter of File Cache 2.0 under the same names,
so one plan and one job serve both.

:func:`plan` looks and changes nothing in the scene: it cooks no node, sets no parm and
writes no file. :class:`CacheJob` does the write, only after ``cache_control`` has the
artist's yes (or the node is set to automatic and nothing would be overwritten).

How it writes: a ROP Fetch TOP beside the cache points at it, all frames in one batch,
out of process, cooked with ``cookWorkItems(block=False)``, so the panel and Houdini
stay free and the job can be watched and stopped. The other process loads a ``.hip``
from disk, so it gets the backup copy ``hou.hipFile.saveAsBackup()`` writes. The
artist's own file is never saved. ``hou.hipFile.save(file_name=...)`` is not used: it
can rename the session and clear its unsaved-changes flag.

Files: with versioning on, a run always goes to a version folder that holds no files.
With versioning off, or an explicit path, a run can replace files; the plan counts them
in ``overwrites`` and the caller must have asked about exactly that number.

``tests/assay_h22_sim_cache.py`` is the check to run in Houdini after a change here.
"""
from __future__ import annotations

import contextlib
import logging
import os
import re
import shutil
import time
from typing import Dict, Iterator, List, Optional, Tuple

from ..core import undo_record
from ..server.node_placement import place_node

logger = logging.getLogger(__name__)

SIZE_SAFETY = 2.0            # a sim grows after the frame we can measure
DISK_HEADROOM = 1.2          # free disk must be at least estimate x this
#: Houdini's cook is still closing for up to a second after the last item reports done. Make a
#: wedge in that gap, and also delete their network, clear the scene or quit in it, and Houdini
#: 22.0.508 hangs. So a job isn't over until the cook is, or until this long has passed.
SETTLE_SECONDS = 30.0
IDLE_GRACE_SECONDS = 60.0    # a cook that is not running and has no result after this failed
WRITE_FILES_LABEL = "Write Files"
_ATTR_BYTES = {"float": 4, "int": 4, "string": 16, "dict": 64}
_VERSION_DIR = re.compile(r"^v(\d+)$")
_HIP_VAR = re.compile(r"\$(?:\{(HIPFILE|HIPNAME|HIP)\}|(HIPFILE|HIPNAME|HIP)(?![A-Za-z0-9_]))")


class CacheRefusal(Exception):
    """This cache cannot be written as it stands. The text is for the artist."""


# ------------------------------------------------------------------ small hou helpers


def split_type_name(name: str) -> Tuple[str, str, Tuple[int, ...]]:
    """``[namespace::]base[::version]`` -> (namespace, base, version)."""
    parts = name.split("::")
    version: Tuple[int, ...] = ()
    if len(parts) > 1 and re.match(r"^\d+(\.\d+)*$", parts[-1]):
        version = tuple(int(x) for x in parts.pop().split("."))
    return "::".join(parts[:-1]), parts[-1], version


def is_file_cache(node) -> bool:
    """A File Cache or Vellum I/O SOP, version 2.0 or later."""
    ns, base, version = split_type_name(node.type().name())
    return (not ns and base in ("filecache", "vellumio") and version >= (2,)
            and node.type().category().name() == "Sop")


def set_parm(node, name: str, value) -> None:
    """Set a parm, or a parm tuple for a list. A missing parm is an error, never skipped."""
    target = node.parmTuple(name) if isinstance(value, (list, tuple)) else node.parm(name)
    if target is None:
        raise CacheRefusal(f"{node.path()} has no parameter named {name} in this Houdini.")
    target.set(tuple(value) if isinstance(value, (list, tuple)) else value)


def set_menu(node, name: str, token: str) -> None:
    """Pick a menu entry by its token. By position is wrong on some menus: where the tokens
    are numbers, Houdini takes an integer as the token."""
    parm = node.parm(name)
    if parm is None or token not in parm.menuItems():
        raise CacheRefusal(f"{node.path()} has no {name} choice {token!r} in this Houdini.")
    parm.set(token)


def undo_group(hou, label: str):
    undos = getattr(hou, "undos", None)
    return undos.group(label) if undos is not None else contextlib.nullcontext()


def human_bytes(n: float) -> str:
    size = float(n)
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1000:
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1000.0
    return f"{size:.1f} TB"


def display_path(path: str, hip: str) -> str:
    """``$HIP/...`` for a path under the scene's folder, else the path as it is."""
    p, h = path.replace("\\", "/").rstrip("/"), (hip or "").replace("\\", "/").rstrip("/")
    if h and (p.lower() == h.lower() or p.lower().startswith(h.lower() + "/")):
        return "$HIP" + p[len(h):]
    return p


def _names(folder: str) -> List[str]:
    try:
        return os.listdir(folder)
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError as exc:
        # Not knowing is not the same as empty: an unreadable folder may hold files.
        raise CacheRefusal(f"I can't read the cache folder ({exc.strerror}).") from None


Stamp = Dict[str, Tuple[int, int]]


def _stamp(paths: List[str]) -> Stamp:
    """path -> (modified, size) for each path that is a file."""
    out: Stamp = {}
    for p in paths:
        try:
            st = os.stat(p)
        except OSError:
            continue
        if not os.path.isdir(p):
            out[p] = (st.st_mtime_ns, st.st_size)
    return out


# ------------------------------------------------------------------ the plan


class Plan:
    """What a run would write. Plain data; nothing was changed to make it."""

    def __init__(self) -> None:
        self.node_path = ""
        self.frames: List[int] = []
        self.step = 1
        self.version: Optional[int] = None      # set when versioning is on
        self.folder = ""                        # absolute
        self.shown_folder = ""                  # $HIP/... when it can be
        self.explicit: List[str] = []           # explicit mode: each frame's path
        self.static = False                     # one file for every frame
        self.basename = ""
        self.overwrites = 0
        self.kept = 0                           # files already there that this run keeps
        self.bytes: Optional[int] = None
        self.bytes_basis = ""
        self.device_note = ""                   # set when the simulation comes out wrong on this device

    def files(self) -> Stamp:
        """The cache files on disk now, at this plan's target."""
        if self.explicit:
            return _stamp(self.explicit)
        names = _names(self.folder)
        if self.version is None:                # a folder other caches may share
            names = [n for n in names if n.startswith(self.basename + ".")]
        return _stamp([os.path.join(self.folder, n) for n in names])

    def signature(self) -> tuple:
        """What the artist says yes to. A different one needs a new question."""
        return (self.node_path, self.folder, tuple(self.frames), self.overwrites)


def _frames(node, hou) -> Tuple[List[int], int]:
    if not node.parm("timedependent").eval() or node.parm("trange").evalAsString() == "off":
        return [int(hou.frame())], 1
    start, end, inc = (float(v) for v in node.parmTuple("f").eval())
    if int(node.parm("substeps").eval()) > 1 or inc != int(inc) or start != int(start):
        raise CacheRefusal(f"{node.path()} saves in-between frames, which I can't start or "
                           f"count yet. Press Save to Disk in Background on the node.")
    step = max(1, int(inc))
    frames = list(range(int(start), int(end) + 1, step))
    if not frames:
        raise CacheRefusal(f"The frame range on {node.path()} is empty.")
    return frames, step


def plan(node, hou) -> Plan:
    """Read the node and the disk. Raises :class:`CacheRefusal` when it can't be written."""
    if not is_file_cache(node):
        raise CacheRefusal(f"{node.path()} is a {node.type().name()} node. I can only cache "
                           f"File Cache SOPs and Vellum I/O SOPs (version 2.0 or later).")
    p = Plan()
    p.node_path = node.path()
    hip = hou.text.expandString("$HIP")
    if hou.hipFile.isNewFile() or not hip:
        raise CacheRefusal("Save the scene once first. A new scene has no folder for the cache.")
    if not node.inputs() or node.inputs()[0] is None:
        raise CacheRefusal(f"{p.node_path} has nothing wired into it to cache.")
    p.frames, p.step = _frames(node, hou)
    p.static = not node.parm("timedependent").eval()
    previous: List[str] = []

    if node.parm("filemethod").evalAsString() == "explicit":
        p.explicit = [node.parm("file").evalAsStringAtFrame(f) for f in p.frames]
        if not p.explicit[0].strip():
            raise CacheRefusal(f"{p.node_path} has no file path set.")
        if len(set(p.explicit)) < len(p.frames):
            raise CacheRefusal(f"Every frame of {p.node_path} would write the same file. "
                               f"Add $F to its file path.")
        p.folder = os.path.dirname(p.explicit[0])
    else:
        p.basename = node.parm("basename").evalAsString()
        p.folder = node.parm("cachedir").evalAsString().rstrip("/\\")
        if node.parm("enableversion").eval():
            current = int(node.parm("version").eval())
            root, leaf = os.path.split(p.folder)
            if leaf != f"v{current}":
                raise CacheRefusal(f"The version folder of {p.node_path} has a name I don't "
                                   f"recognize, so I can't pick a free one.")
            p.version = current
            if _names(p.folder):
                taken = [int(m.group(1)) for m in map(_VERSION_DIR.match, _names(root)) if m]
                p.version = max(taken + [current]) + 1
                previous = [os.path.join(p.folder, n) for n in _names(p.folder)]
                p.folder = os.path.join(root, f"v{p.version}")
    p.shown_folder = display_path(p.folder, hip)
    now = p.files()
    p.overwrites = len(now)
    _estimate(p, node, hou, _stamp(previous) or now)
    return p


def _estimate(p: Plan, node, hou, on_disk: Stamp) -> None:
    """Bytes, only when they can be known without cooking anything."""
    sizes = [size for _t, size in on_disk.values() if size > 0]
    if sizes:
        p.bytes = int(sum(sizes) / len(sizes) * len(p.frames))
        p.bytes_basis = "the last cache"
    else:
        per_frame = frame_bytes(node, hou)
        if per_frame:
            p.bytes = int(per_frame * SIZE_SAFETY * len(p.frames))
            p.bytes_basis = "the frame that is cooked now"
    if p.bytes is None:
        return
    probe = p.folder
    while probe and not os.path.isdir(probe) and os.path.dirname(probe) != probe:
        probe = os.path.dirname(probe)
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        return
    if free < p.bytes * DISK_HEADROOM:
        raise CacheRefusal(f"Not enough disk space. This needs about {human_bytes(p.bytes)} "
                           f"and {human_bytes(free)} is free at {p.shown_folder}.")


def frame_bytes(node, hou) -> Optional[int]:
    """One frame's rough size for a cache node, over every input it writes. None when any
    of them is unknown: a part is not the size."""
    storage = node.parm("storage")
    if storage is None or storage.evalAsString() != "packed":
        return _geometry_bytes(node.inputs()[0], hou)
    # Vellum I/O writes geometry and constraints. Its third input passes through unwritten.
    sizes = [_geometry_bytes(c.inputNode(), hou, c.outputIndex())
             for c in node.inputConnections() if c.inputIndex() < 2]
    return None if None in sizes else sum(sizes)


def _geometry_bytes(source, hou, output: int = 0) -> Optional[int]:
    """One frame's rough size from geometry that is already cooked. Never cooks: a sim's
    first frame can take minutes. Volumes are left unknown, not guessed."""
    try:
        if source.needsToCook():
            return None
        geo = source.geometry(output) if output else source.geometry()
        if geo is None or any(geo.containsPrimType(t)
                              for t in (hou.primType.VDB, hou.primType.Volume)):
            return None

        def width(attribs) -> int:
            return sum(a.size() * _ATTR_BYTES.get(a.dataType().name().lower(), 8)
                       for a in attribs)

        points = geo.intrinsicValue("pointcount")
        if not points:
            return None
        return int(points * width(geo.pointAttribs())
                   + geo.intrinsicValue("vertexcount") * (4 + width(geo.vertexAttribs()))
                   + geo.intrinsicValue("primitivecount") * (8 + width(geo.primAttribs())))
    except Exception:  # noqa: BLE001 -- an unknown size is said to be unknown
        logger.debug("cache size not known", exc_info=True)
        return None


# ------------------------------------------------------------------ the job


class CacheJob:
    """One background write. ``state``: running, complete, failed, stopped or lost."""

    def __init__(self, node, the_plan: Plan, hou, clock=time.monotonic) -> None:
        self.node, self.plan, self.hou, self._clock = node, the_plan, hou, clock
        self.node_path = the_plan.node_path
        self.expected = len(the_plan.frames)
        self.state = "planned"
        self.error = ""
        self._before: Stamp = {}
        self._written = 0
        self._fetch = None
        self._copy: Optional[str] = None
        self._t0 = 0.0
        self.stopping = False
        self.told = False                       # its ending was said (cache_control.news)
        self._settling: Optional[float] = None

    # -- start

    def start(self) -> None:
        """Set the version, copy the scene, start the cook. Raises CacheRefusal when it
        could not start; the version parm is then put back and no cache file was written."""
        version_parm = self.node.parm("version")
        old_version: Optional[int] = None
        try:
            with undo_record.writes(getattr(self.hou, "undos", None)), undo_group(self.hou, undo_record.START_CACHE):
                if self.plan.version is not None and version_parm.eval() != self.plan.version:
                    if version_parm.keyframes():
                        raise CacheRefusal(f"The version on {self.node_path} is driven by an "
                                           f"expression. Point it at a free version first.")
                    old_version = version_parm.eval()
                    version_parm.set(self.plan.version)
                    folder = self.node.parm("cachedir").evalAsString().rstrip("/\\")
                    if os.path.normpath(folder) != os.path.normpath(self.plan.folder):
                        raise CacheRefusal("The new version folder is not where I expected it.")
                self._fetch = self._fetch_node()
                self._write_copy()
                set_parm(self._fetch, "externalhip", self._copy)
                set_parm(self._fetch, "useexternalhip", 1)
                set_parm(self._fetch, "sethip", 1)
            self._before = self.plan.files()
            if len(self._before) > self.plan.overwrites + self.plan.kept:
                raise CacheRefusal("New files appeared in the cache folder just now. Ask again.")
            self._fetch.dirtyAllWorkItems(False)      # forget the last run; keep its files
            self._t0 = self._clock()
            self._fetch.cookWorkItems(block=False)
        except Exception as exc:  # noqa: BLE001
            self.state = "failed"
            self._clean_up()
            if old_version is not None:
                version_parm.set(old_version)
            if isinstance(exc, CacheRefusal):
                raise
            raise CacheRefusal(f"The cache did not start ({type(exc).__name__}: {exc}).") from exc
        self.state = "running"

    def _fetch_node(self):
        """The ROP Fetch in ``<cache>_synapse_cache``, a TOP network beside the cache."""
        parent = self.node.parent()
        name = f"{self.node.name()}_synapse_cache"
        net = parent.node(name)
        if net is None:
            net = parent.createNode("topnet", name)
            place_node(net)
        kids = {split_type_name(c.type().name())[1]: c for c in net.children()}
        scheduler = kids.get("localscheduler") or net.createNode("localscheduler")
        fetch = kids.get("ropfetch") or net.createNode("ropfetch", "write_cache")
        set_parm(net, "topscheduler", scheduler.path())
        frames = self.plan.frames
        set_parm(fetch, "roppath", self.node_path)
        set_menu(fetch, "framegeneration", "1")                       # Frame Range
        for part in fetch.parmTuple("range"):
            part.deleteAllKeyframes()       # a new node holds $FSTART and $FEND, which set() keeps
        set_parm(fetch, "range", [float(frames[0]), float(frames[-1]), float(self.plan.step)])
        set_parm(fetch, "batchall", 1)                                # one job: sims stay in memory
        set_menu(fetch, "pdg_cooktype", "2")                          # Out-of-Process
        # Automatic would count files already there as done and write nothing. The menu is
        # generated, so its tokens are not in the catalogue: pick it by label.
        mode = fetch.parm("pdg_cachemode")
        labels = list(mode.menuLabels()) if mode is not None else []
        if WRITE_FILES_LABEL in labels:
            mode.set(mode.menuItems()[labels.index(WRITE_FILES_LABEL)])
        elif self.plan.overwrites:
            raise CacheRefusal("This Houdini gives me no way to replace the old cache files. "
                               "Turn on versioning, or press Save to Disk on the node.")
        return fetch

    @contextlib.contextmanager
    def _pinned_paths(self) -> Iterator[None]:
        """While the copy is written, the cache's paths hold the real $HIP: the copy can sit
        in another folder and must still write to the artist's."""
        hou, put_back = self.hou, []
        try:
            for name in ("basedir", "basename", "file"):
                parm = self.node.parm(name)
                if parm.keyframes():
                    continue                # an expression; sethip=1 is what covers it
                raw = parm.unexpandedString()
                pinned = _HIP_VAR.sub(
                    lambda m: hou.text.expandString(f"${m.group(1) or m.group(2)}"), raw)
                if pinned != raw:
                    put_back.append((parm, raw))
                    parm.set(pinned)
            yield
        finally:
            for parm, raw in put_back:
                parm.set(raw)

    def _write_copy(self) -> None:
        hip_file = self.hou.hipFile
        scene = hip_file.path()
        backups = os.path.join(os.path.dirname(scene), "backup")
        before = _stamp([os.path.join(backups, n) for n in _names(backups)])
        with self._pinned_paths():
            returned = hip_file.saveAsBackup()
        if isinstance(returned, str) and os.path.isfile(returned):
            copy = returned
        else:                               # it may return nothing: find what it wrote
            after = _stamp([os.path.join(backups, n) for n in _names(backups)])
            fresh = [p for p, s in after.items() if before.get(p) != s]
            copy = fresh[0] if len(fresh) == 1 else None
        if copy is None or os.path.normpath(copy) == os.path.normpath(scene):
            raise CacheRefusal("I could not write a backup copy of the scene for the "
                               "background job. Press Save to Disk on the node instead.")
        self._copy = copy
        if hip_file.path() != scene:
            hip_file.setName(scene)
            raise CacheRefusal("Writing a backup copy renamed the scene, so I put the name "
                               "back and stopped. Press Save to Disk on the node instead.")

    # -- watch and stop

    def written(self) -> int:
        """Frames this run has written: files that are new or changed since it started."""
        try:
            now = self.plan.files()
        except CacheRefusal:
            return self._written
        fresh = sum(1 for p, s in now.items() if s[1] > 0 and self._before.get(p) != s)
        self._written = min(fresh, self.expected)
        return self._written

    def poll(self) -> str:
        """Read the job's state without waiting."""
        if self.state != "running":
            return self.state
        try:
            top = self._fetch.getPDGNode()
            # One item for each frame. The batch that holds them is not in this list.
            states = [str(w.state).rsplit(".", 1)[-1] for w in top.workItems] if top else []
            context = self._fetch.getPDGGraphContext()
            cooking = bool(context.cooking) if context is not None else False
        except Exception as exc:  # noqa: BLE001
            logger.warning("cache job on %s: state not read", self.node_path, exc_info=True)
            if type(exc).__name__ == "ObjectWasDeleted":
                self._end("lost", "The cache's TOP network was deleted, so I can't follow it.")
            return self.state               # anything else: try again on the next look
        done = bool(states) and all(s in ("CookedSuccess", "CookedCache") for s in states)
        if cooking and (done or self.stopping or "CookedFail" in states or "CookedCancel" in states):
            if self._settling is None:
                self._settling = self._clock()
            if self._clock() - self._settling < SETTLE_SECONDS:
                return self.state           # see SETTLE_SECONDS
        if "CookedFail" in states:
            self._end("failed", "The background job reported an error.")
        elif "CookedCancel" in states or (self.stopping and not done):
            self._end("stopped")
        elif done:
            if self.written() >= self.expected:
                self._end("complete")
            else:
                self._end("failed", "The job ended but some frames are missing.")
        elif not cooking and self._clock() - self._t0 > IDLE_GRACE_SECONDS:
            self._end("failed", "The background job is no longer running.")
        return self.state

    def stop(self) -> bool:
        """Cancel the cook. False when Houdini did not take the cancel. The job stays
        "running", with ``stopping`` set, until the cook has closed."""
        if self.poll() != "running" or self.stopping:
            return True
        try:
            context = self._fetch.getPDGGraphContext()
            (context if context is not None else self._fetch).cancelCook()
        except Exception as exc:  # noqa: BLE001
            logger.warning("cache job on %s: stop failed", self.node_path, exc_info=True)
            self.error = f"Houdini did not take the stop ({type(exc).__name__})."
            return False
        self.stopping = True
        self.poll()
        return True

    def _end(self, state: str, error: str = "") -> None:
        self.written()
        self.state, self.error = state, error
        self._clean_up()

    def _clean_up(self) -> None:
        """Delete our copy of the scene and stop pointing at it."""
        copy, self._copy = self._copy, None
        if copy is None:
            return
        with contextlib.suppress(OSError):
            os.remove(copy)
        undos = getattr(self.hou, "undos", None)
        # Housekeeping, off the undo list: this can run while the artist is working.
        with contextlib.suppress(Exception), undo_record.writes(undos), \
                (undos.disabler() if undos is not None else contextlib.nullcontext()):
            set_parm(self._fetch, "useexternalhip", 0)
            set_parm(self._fetch, "externalhip", "")
