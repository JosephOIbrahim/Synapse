"""Which light a Light LOP really makes, said in words when its name promises another one.

A Light LOP called "blue_sky" is a small ball of light until its type is changed, and a menu
number says nothing: in a real shot a "sky" was a sphere light and a reply called it a dome.
A note for the model, never a refusal: an artist may name a light as they like.
Runs on Houdini's main thread.
"""
from __future__ import annotations

import functools
import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

_SAYS = {"UsdLuxCylinderLight": "a cylinder light", "UsdLuxDistantLight": "a distant light (a sun)", "UsdLuxDiskLight": "a disk light",
         "point": "a point light", "UsdLuxRectLight": "a rectangular area light", "UsdLuxSphereLight": "a sphere light"}
#: What a name promises: the words in it, the lighttypes that keep the promise, and how to get it.
_PROMISES = (
    (re.compile(r"(?:^|_)(?:sky|dome|skydome|hdri?|environment|env)(?:_|light|\d|$)"), (), "For a sky, use a domelight node"),
    (re.compile(r"(?:^|_)(?:sun|sunlight|distant|moon|moonlight)(?:_|light|\d|$)"), ("UsdLuxDistantLight",), "For a sun, set lighttype to UsdLuxDistantLight"),
    (re.compile(r"(?:^|_)(?:rect|area|softbox)(?:_|light|\d|$)"), ("UsdLuxRectLight", "UsdLuxDiskLight"), "For an area light, set lighttype to UsdLuxRectLight"),
)


def _type(node: Any) -> Optional[str]:
    """The ``lighttype`` token of a Light LOP, or None for any other node."""
    if node is None or node.type().category().name() != "Lop" or node.type().name().split("::")[0] != "light":
        return None
    parm = node.parm("lighttype")
    return parm.evalAsString() if parm is not None else None


def says(node: Any) -> str:
    """"a sphere light", or "" when it isn't a Light LOP or couldn't be read."""
    try:
        return _SAYS.get(_type(node) or "", "")
    except Exception:  # noqa: BLE001 -- a note only: the change itself stands
        logger.debug("light type not read", exc_info=True)
        return ""


def note(node: Any) -> Optional[str]:
    """What to tell the model about a light whose name says another kind, else None."""
    said = says(node)
    if not said:
        return None
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", node.name()).lower()
    for words, kinds, way in _PROMISES:
        if words.search(name):
            return None if _type(node) in kinds else "%s is %s, whatever its name says. %s." % (node.name(), said, way)
    return None


def names_the_type(payload: Any) -> bool:
    """Whether a set_parm call writes a light's type."""
    parms = payload.get("parms")
    return payload.get("parm", payload.get("parameter")) == "lighttype" or isinstance(parms, dict) and "lighttype" in parms


def told(write):
    """Around set_parm: its answer also says which light a change of ``lighttype`` made."""
    @functools.wraps(write)
    def _write(self, payload):
        result = write(self, payload)
        if isinstance(payload, dict) and names_the_type(payload):
            import hou
            from .main_thread import run_on_main
            result = run_on_main(lambda: after_write(hou, payload, result), label="parm:light_kind")
        return result
    return _write


def after_write(hou: Any, payload: Any, result: Any) -> Any:
    """set_parm's answer, with the light it now is. A menu number says nothing about that."""
    if isinstance(result, dict):
        try:
            node = hou.node(payload.get("node") or payload.get("node_path") or payload.get("path"))
            said = says(node)
            if said:
                result = {**result, "light_is": note(node) or "%s is now %s." % (node.name(), said)}
        except Exception:  # noqa: BLE001 -- a note only
            logger.debug("light type not read", exc_info=True)
    return result
