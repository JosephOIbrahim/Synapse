"""What a build_graph parm miss should say, so the model needs no inspect round.

set_parm answers a wrong name with "Similar parameters: ...". build_graph's
``parms_missed`` named only the miss, and in baseline steps 2-5 (2026-12-09)
every miss was followed by inspect rounds to find the real name (focal,
aspectratio, horizontalaperture, lighttype=UsdLuxDomeLight, samplecount,
pixelaspectx). Each miss now carries, kept short for a 16k window:

- ``similar``: up to ``MAX_SIMILAR`` real parm names, each with its label,
  when the name does not exist on the node;
- ``menu``: up to ``MAX_MENU`` ``token=label`` pairs, when the parm exists
  and is a menu that refused the value;
- ``use_node``: a LOP type the value names (``UsdLuxDomeLight`` ->
  ``domelight``), when the menu has no such option but a node does.

hou-free: every Houdini call goes through the node passed in; the LOP-type
lookup is a callable the caller supplies.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

_log = logging.getLogger(__name__)

MAX_SIMILAR = 5
MAX_MENU = 8


def _label(node, name: str) -> str:
    try:
        parm = node.parm(name)
        tmpl = parm.parmTemplate() if parm is not None else node.parmTuple(name).parmTemplate()
        label = tmpl.label()
    except Exception as exc:  # noqa: BLE001 -- a label is a nicety
        _log.debug("parm_miss: %s", exc)
        return name
    return "%s (%s)" % (name, label) if isinstance(label, str) and label else name


def _menu(node, name: str) -> List[str]:
    try:
        parm = node.parm(name)
        if parm is None:
            return []
        tmpl = parm.parmTemplate()
        items = list(tmpl.menuItems()) if hasattr(tmpl, "menuItems") else []
        labels = list(tmpl.menuLabels()) if hasattr(tmpl, "menuLabels") else []
    except Exception as exc:  # noqa: BLE001
        _log.debug("parm_miss: %s", exc)
        return []
    out = []
    for index, token in enumerate(items[:MAX_MENU]):
        label = labels[index] if index < len(labels) else ""
        out.append("%s=%s" % (token, label) if label and label != token else str(token))
    if len(items) > MAX_MENU:
        out.append("... %d more" % (len(items) - MAX_MENU))
    return out


def _node_for_value(value, lop_type_exists: Optional[Callable[[str], bool]]) -> Optional[str]:
    if lop_type_exists is None or not isinstance(value, str) or not value:
        return None
    base = value.strip().lower()
    for prefix in ("usdlux", "usdgeom", "usd"):
        if base.startswith(prefix):
            base = base[len(prefix):]
            break
    for candidate in (base, base + "light" if not base.endswith("light") else None):
        if not candidate:
            continue
        try:
            if lop_type_exists(candidate):
                return candidate
        except Exception as exc:  # noqa: BLE001
            _log.debug("parm_miss: %s", exc)
    return None


def miss_hint(node, name: str, value: Any = None,
              lop_type_exists: Optional[Callable[[str], bool]] = None) -> Dict[str, Any]:
    """The extra keys for one ``parms_missed`` entry ({} when nothing helps)."""
    out: Dict[str, Any] = {}
    try:
        exists = node.parm(name) is not None or node.parmTuple(name) is not None
    except Exception as exc:  # noqa: BLE001
        _log.debug("parm_miss: %s", exc)
        return out
    if exists:
        menu = _menu(node, name)
        if menu:
            out["menu"] = menu
        use = _node_for_value(value, lop_type_exists)
        if use:
            out["use_node"] = ("no %r option here; create a '%s' LOP instead"
                               % (value, use))
        return out
    try:
        from ..core import parm_repair
        from ..core.aliases import USD_PARM_ALIASES
        names = [p.name() for p in node.parms()]
        names += [t.name() for t in node.parmTuples() if t.name() not in names]
        matches = parm_repair.similar(name, names, USD_PARM_ALIASES, MAX_SIMILAR)
    except Exception as exc:  # noqa: BLE001
        _log.debug("parm_miss: %s", exc)
        return out
    if matches:
        out["similar"] = [_label(node, m) for m in matches]
    return out
