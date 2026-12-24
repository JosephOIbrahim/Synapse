"""Which way SYNAPSE lays out networks, and whether Flow draws smooth wires.

One remembered choice each for every network type: vertical unless the artist picks
horizontal, smooth wires unless the artist turns them off. They live beside the panel
settings, never in the scene. Reading never raises: a missing or damaged file means
vertical and smooth.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

DIRECTIONS = ("vertical", "horizontal")
DEFAULT_DIRECTION = "vertical"
PATH_ENV = "SYNAPSE_LAYOUT_DIRECTION_FILE"


def direction_path() -> Path:
    override = os.environ.get(PATH_ENV, "").strip()
    if override:
        return Path(override)
    from synapse.panel.settings import settings_path
    return settings_path().parent / "layout_direction.json"


def _read(path) -> dict:
    try:
        with Path(path or direction_path()).open("rb") as stream:
            data = json.loads(stream.read(4096))
    except (OSError, ValueError, ImportError):
        return {}
    return data if isinstance(data, dict) else {}


def current_direction(path=None) -> str:
    """The remembered direction, or vertical."""
    value = _read(path).get("direction")
    return value if value in DIRECTIONS else DEFAULT_DIRECTION


def smooth_wires(path=None) -> bool:
    """Whether Flow sets a network's wires to Houdini's rounded style. Yes unless turned off."""
    return _read(path).get("smooth_wires") is not False


def set_direction(direction: str, path=None) -> bool:
    """Remember *direction*. False when the disk refuses; the old choice stands."""
    if direction not in DIRECTIONS:
        raise ValueError("direction must be one of: " + ", ".join(DIRECTIONS))
    return _save(path, direction=direction)


def set_smooth_wires(smooth: bool, path=None) -> bool:
    """Remember the wire choice. False when the disk refuses; the old choice stands."""
    return _save(path, smooth_wires=bool(smooth))


def _save(path, **choice) -> bool:
    data = {"direction": current_direction(path), "smooth_wires": smooth_wires(path), **choice}
    tmp = None
    try:
        target = Path(path or direction_path())
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(prefix=".layout-direction-", suffix=".tmp",
                                         dir=target.parent, delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(json.dumps(data).encode("utf-8"))
        os.replace(tmp, target)
        tmp = None
        return True
    except OSError as exc:
        logger.debug("layout direction not saved: %s", exc)
        return False
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError as exc:
                logger.debug("layout direction temp file left behind: %s", exc)
