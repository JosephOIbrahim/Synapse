"""A strict pretend Houdini for tests/dive. Read README.md for what it does and doesn't show."""
from ._strict import SYMBOLS
from .geometry import Geo
from .scene import CookError, ReadOnlyViolation, Scene
from .world import WORLDS, World

__all__ = ["SYMBOLS", "Geo", "CookError", "ReadOnlyViolation", "Scene", "WORLDS", "World"]
