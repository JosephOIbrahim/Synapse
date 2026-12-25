"""Sight on, off, and which Python it uses. No Qt, no hou.

One JSON file at ``<repo>/.synapse/sight.json``. ``on`` and ``python`` are the
artist's choice; ``checked`` is what that Python said when it was last started.
SYNAPSE never looks for a Python: the artist names it. Nothing here raises.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from ..core.file_lock import locked
from ..core.patient_write import patiently

logger = logging.getLogger(__name__)

PATH_ENV = "SYNAPSE_SIGHT_SETTINGS"      # tests point it at a scratch file
ON_ENV = "SYNAPSE_SIGHT"                 # "1" or "0" wins over the file

HOW = ("Sight compares pictures with OpenCV, in a Python of its own so nothing extra loads "
       "inside Houdini. Paste the full path to a python.exe that has OpenCV, NumPy and "
       "OpenImageIO. SYNAPSE does not search for one.")

_lock = threading.Lock()
_paused = False
_offs = 0               # times sight was switched off in this Houdini
_asked = threading.local()   # .offs: the count this thread's work was asked for under


def settings_path() -> Path:
    override = os.environ.get(PATH_ENV, "").strip()
    return Path(override) if override else Path(__file__).resolve().parents[3] / ".synapse" / "sight.json"


def saved_python() -> str:
    """The Python the artist named, or ""."""
    return _read()["python"]


def python_path() -> str:
    """The Python in use: the environment variable, else the saved one, else ""."""
    from ..host.retina_worker import ENV_VAR
    return os.environ.get(ENV_VAR, "").strip() or saved_python()


def is_on() -> bool:
    forced = os.environ.get(ON_ENV, "").strip()
    return forced == "1" if forced in ("0", "1") else _read()["on"]


def paused() -> bool:
    """True once viewport pictures proved too slow in this Houdini session."""
    return _paused


def off_count() -> int:
    """Goes up each time sight is switched off here. A look that began under an
    earlier count is dropped, also when sight was switched on again since."""
    return _offs


@contextmanager
def looking(offs: int):
    """Work on this thread that was asked for when ``off_count()`` read ``offs``."""
    was = getattr(_asked, "offs", None)
    _asked.offs = offs
    try:
        yield
    finally:
        _asked.offs = was


def asked_at() -> int:
    """The count of the work this thread is doing, else the count now."""
    offs = getattr(_asked, "offs", None)
    return _offs if offs is None else offs


def called_off() -> bool:
    """Inside ``looking``: sight was switched off or paused since. False elsewhere."""
    offs = getattr(_asked, "offs", None)
    return offs is not None and (_offs != offs or _paused or not is_on())


def pause_for_session() -> None:
    global _paused
    _paused = True


def status() -> dict:
    """``on``, ``python``, ``paused``, ``opencv``, ``gpu`` (None: not known),
    ``gpu_name``, and ``says``, one plain sentence."""
    python, on = python_path(), is_on()
    checked = _read()["checked"]
    known = bool(python) and checked.get("python") == python
    gpu = checked.get("gpu") if known else None
    name = checked.get("gpu_name", "") if known else ""
    if not python:
        text = "Sight is off. It needs a Python with OpenCV first."
    elif not on:
        text = "Sight is off."
    elif _paused:
        text = "Sight is on, but it stopped looking at the viewport for this session because pictures were slow."
    elif gpu is None:
        text = "Sight is on. Whether it can use the graphics card has not been checked."
    elif gpu:
        text = "Sight is on. When last checked, it could use the graphics card%s for large renders." % (
            " (%s)" % name if name else "")
    else:
        text = "Sight is on. When last checked, it could not use the graphics card, so it uses the processor."
    return {"on": on and bool(python), "python": python, "paused": _paused,
            "opencv": checked.get("opencv", "") if known else "", "gpu": gpu, "gpu_name": name, "says": text}


def turn_on(python: str = "") -> dict:
    """Turn sight on. Returns ``status()`` plus ``ok`` and a ``says`` for the artist.

    A Python that has not been checked yet is started once first, which can take
    some seconds: call this off the main thread. A bad one changes nothing."""
    global _paused
    from ..host.retina_worker import ENV_VAR
    offs = _offs
    named = str(python or "").strip().strip("\"'").strip()
    use = named or python_path()
    if not use:
        return {**status(), "ok": False, "says": HOW}
    data = _read()
    if named or data["checked"].get("python") != use:
        hello = _hello(use)
        if hello.get("ok") is not True:
            why = str(hello.get("why") or "it gave no reason").strip().rstrip(".")
            return {**status(), "ok": False,
                    "says": "Sight was not changed. That Python could not be used: %s." % why}
        checked = {"python": use, "opencv": str(hello.get("opencv") or ""),
                   "gpu": hello.get("gpu") is True, "gpu_name": str(hello.get("gpu_name") or "")}
    else:
        checked = data["checked"]
    change = {"on": True, "checked": checked}
    if named:
        change["python"] = named
    saved = _update(since=offs, **change)
    if saved is None:           # switched off since this began; the Off stands
        return {**status(), "ok": False, "says": "Sight stays off. It was switched off during the check."}
    if not saved:
        return {**status(), "ok": False, "says": "Sight was not changed. The setting could not be saved in %s."
                % settings_path()}
    _paused = False
    now = status()
    wins = os.environ.get(ENV_VAR, "").strip()
    if named and wins and wins != named:
        now["says"] += " %s is set and wins, so the Python you named is saved but not in use." % ENV_VAR
    if not now["on"]:
        now["says"] = "Saved, but %s=0 keeps sight off." % ON_ENV
    return {**now, "ok": now["on"]}


def turn_off() -> dict:
    """Turn sight off. The Python stays saved, and the firefly check still uses it."""
    global _offs
    _offs += 1              # first: a look in flight is dropped even if the save fails
    if not _update(on=False):
        return {**status(), "ok": False, "says": "Sight was not changed. The setting could not be saved in %s."
                % settings_path()}
    now = status()
    if now["on"]:
        now["says"] = "Saved, but %s=1 keeps sight on." % ON_ENV
    return {**now, "ok": not now["on"]}


def _hello(python: str) -> dict:
    try:
        from ..host.retina_worker import run_hello
        answer = run_hello(python)
        return answer if isinstance(answer, dict) else {}
    except Exception as exc:  # noqa: BLE001 -- said to the artist, never raised
        logger.warning("sight could not check %s: %s", python, exc)
        return {"why": "the check did not run (%s)" % (exc or type(exc).__name__)}


def _read() -> dict:
    out = {"on": False, "python": "", "checked": {}}
    try:
        with settings_path().open("rb") as stream:
            data = json.loads(stream.read(65536))
    except FileNotFoundError:
        return out
    except Exception as exc:  # noqa: BLE001 -- a damaged file reads as off
        logger.warning("sight settings could not be read: %s", exc)
        return out
    if isinstance(data, dict):
        out["on"] = data.get("on") is True
        if isinstance(data.get("python"), str):
            out["python"] = data["python"].strip()
        checked = data.get("checked")
        if isinstance(checked, dict) and isinstance(checked.get("python"), str):
            out["checked"] = {"python": checked["python"], "opencv": str(checked.get("opencv") or ""),
                              "gpu": checked.get("gpu") is True, "gpu_name": str(checked.get("gpu_name") or "")}
    return out


def _update(since: int | None = None, **change) -> bool | None:
    """Read, change, and replace the file in one turn: another Houdini may be changing
    it too. False when it was not saved, also after 2 s without a turn. None when
    ``since`` is given and sight was switched off here after that count: compared
    under the same lock as the save, so that Off is never written over."""
    target, tmp = settings_path(), None
    with _lock:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            with locked(target):
                if since is not None and _offs != since:
                    return None
                if target.exists():     # held, not damaged: saving over it would lose the Python
                    patiently(lambda: target.open("rb").close())
                data = {**_read(), **change}
                with tempfile.NamedTemporaryFile(prefix=".sight-", suffix=".tmp", dir=target.parent,
                                                 delete=False) as stream:
                    tmp = stream.name
                    stream.write(json.dumps(data, indent=2, sort_keys=True).encode("utf-8"))
                    stream.flush()
                    os.fsync(stream.fileno())
                patiently(lambda: os.replace(tmp, target))
            return True
        except Exception as exc:  # noqa: BLE001 -- a read-only disk is an answer, not a crash
            logger.warning("sight settings were not saved: %s", exc)
            if tmp is not None:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            return False
