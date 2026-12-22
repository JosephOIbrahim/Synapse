"""Which way SYNAPSE lays out networks: top to bottom, or left to right.

One remembered choice for every network type. Vertical unless the artist picks
horizontal. It lives beside the panel settings, never in the scene. Reading
never raises: a missing or damaged file means vertical.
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


def current_direction(path=None) -> str:
    """The remembered direction, or vertical."""
    try:
        with Path(path or direction_path()).open("rb") as stream:
            data = json.loads(stream.read(4096))
    except (OSError, ValueError, ImportError):
        return DEFAULT_DIRECTION
    value = data.get("direction") if isinstance(data, dict) else None
    return value if value in DIRECTIONS else DEFAULT_DIRECTION


def set_direction(direction: str, path=None) -> bool:
    """Remember *direction*. False when the disk refuses; the old choice stands."""
    if direction not in DIRECTIONS:
        raise ValueError("direction must be one of: " + ", ".join(DIRECTIONS))
    tmp = None
    try:
        target = Path(path or direction_path())
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(prefix=".layout-direction-", suffix=".tmp",
                                         dir=target.parent, delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(json.dumps({"direction": direction}).encode("utf-8"))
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
