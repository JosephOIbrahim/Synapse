"""One parameter write for the set_parm handlers: open a locked render size,
write, and say which menu entry the parameter ended up on.

Two things a model could not see before:

- **A menu value is a bare number.** ``eval()`` on a menu gives a position, so
  0 on a wrangle's Run Over read as a number like any other. :func:`choice`
  names the entry: ``"detail (Detail (only once))"``.
- **A locked parameter only said "permission error".** Karma's height is
  computed from the camera and stays locked until the resolution menu is on
  Set Width and Height *and its callback has run* (22.0.508; a plain set runs
  no callback). Asking for a size is asking for that, so the write does both
  and the receipt names the menu. Any other locked parameter is refused before
  anything is written, by name.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..touched import capture

_log = logging.getLogger(__name__)

#: Menu entries a read lists before it says how many more there are.
MAX_CHOICES = 12

#: node type -> (menu, the entry that frees them, the parameters it locks).
_SIZE_LOCKS = {
    "karmarendersettings": ("res_mode", "manual", ("resolutionx", "resolutiony")),
}

_UNREAD = object()
_ERRORS = (RuntimeError, AttributeError, TypeError, ValueError, LookupError)


def _menu(parm) -> List[tuple]:
    """[(token, label)] of a menu or string-with-menu parameter, else [].

    Int parameters that carry a menu are left out: their value can be a token
    or a position, and naming the wrong entry is worse than naming none."""
    template = parm.parmTemplate()
    kind = template.type()
    kind = kind.name() if hasattr(kind, "name") else ""
    if kind not in ("Menu", "String") or not hasattr(template, "menuItems"):
        return []
    tokens, labels = list(template.menuItems()), list(template.menuLabels())
    if not tokens and kind == "Menu":     # a menu built by a script
        tokens, labels = list(parm.menuItems()), list(parm.menuLabels())
    if not all(isinstance(t, str) for t in tokens):
        return []
    labels += [""] * (len(tokens) - len(labels))
    return list(zip(tokens, labels))


def _entry(token: str, label: str) -> str:
    return "%s (%s)" % (token, label) if label and label != token else token


def choice(parm, listed: bool = False) -> Dict[str, Any]:
    """``{"choice": "token (Label)"}`` for a menu parameter, ``{}`` otherwise.
    With ``listed``, ``choices`` holds the entries too."""
    try:
        menu = _menu(parm)
        held = parm.evalAsString() if menu else None
    except Exception as exc:  # noqa: BLE001 -- the value itself still stands
        _log.debug("menu choice unavailable: %s", exc)
        return {}
    out: Dict[str, Any] = {}
    for token, label in menu:
        if token == held:
            out["choice"] = _entry(token, label)
            break
    if listed and out:
        out["choices"] = [_entry(*pair) for pair in menu[:MAX_CHOICES]]
        if len(menu) > MAX_CHOICES:
            out["choices"].append("... %d more" % (len(menu) - MAX_CHOICES))
    return out


def _locked(parms) -> List[Any]:
    return [p for p in parms if getattr(p, "isLocked", lambda: False)() is True]


def _open_size(node, parms, values) -> Optional[Dict[str, Any]]:
    """Free a locked render size. Returns what was changed, or None."""
    try:
        kind = node.type().name().split("::")[0]
    except _ERRORS:
        return None
    menu_name, entry, sizes = _SIZE_LOCKS.get(kind, (None, None, ()))
    menu = node.parm(menu_name) if menu_name else None
    if menu is None:
        return None
    # Each mode but "manual" locks one side of the size. Any other lock is the artist's.
    before = menu.evalAsString()
    side = {entry: None, "autoheight": "resolutiony"}.get(before, "resolutionx")
    locked = _locked(parms + [p for p in map(node.parm, sizes) if p is not None and p not in parms])
    if any(p.name() != side for p in locked):
        return None
    for parm, value in zip(parms, values):
        if parm.name() == menu_name and value != entry:
            return None         # the same call asks for another mode
    menu.set(entry)
    menu.pressButton()
    return {"menu": menu, "before": before, "entry": entry}


def _hou():
    try:
        import hou
        return hou
    except ImportError:
        return None


def _size_menu(node, parms):
    """The menu a locked render size may make the write flip, or None."""
    try:
        if not _locked(parms):
            return None
        lock = _SIZE_LOCKS.get(node.type().name().split("::")[0])
        return node.parm(lock[0]) if lock else None
    except _ERRORS:
        return None


def links_stay(payload) -> bool:
    """True when the panel request behind this call has no word about taking a link off."""
    from ..core.request_scope import SCOPE_ARG, from_payload
    if SCOPE_ARG not in payload:
        return False
    scope = from_payload(payload)
    return scope is None or not scope.links_may_go


def write(node, parms, values, mode: str = "refuse", **kwargs) -> Dict[str, Any]:
    """``author_parm_write`` with the two additions above. Call it inside the
    undo group: the menu change belongs to the same step as the size."""
    from .parm_authored import author_parm_write, write_refusal

    wrong = _wrong_entry(parms, values)
    if wrong:
        raise write_refusal(
            wrong, code="parm.menu_entry", request=kwargs.get("request"), mode=mode, values=values,
            frame=kwargs.get("frame"), queued=bool(kwargs.get("queued")), expect=kwargs.get("expect"))
    hou = _hou()
    before = [_held(p) for p in parms]
    token = None if hou is None else capture.before(parms, hou, mode=mode, menu=_size_menu(node, parms))
    opened = None
    if _locked(parms):
        opened = _open_size(node, list(parms), values)
        still = [p.name() for p in _locked(parms)]
        if still:
            _put_back(opened)
            lock = _SIZE_LOCKS.get(node.type().name().split("::")[0])
            first = (" Set %s to %s first." % lock[:2] if lock and set(still) <= set(lock[2])
                     and node.parm(lock[0]).evalAsString() != lock[1]
                     else " Another setting on the node, or whoever locked it, decides its value: "
                          "change that one, or ask the artist to unlock it.")
            raise write_refusal(
                "%s on %s is locked.%s Nothing was written." % (" and ".join(still), node.path(), first),
                code="parm.locked", request=kwargs.get("request"), mode=mode, values=values,
                frame=kwargs.get("frame"), queued=bool(kwargs.get("queued")),
                expect=kwargs.get("expect"))
    try:
        applied = author_parm_write(parms, values, mode, **kwargs)
    except Exception:
        _put_back(opened)
        raise
    if opened is not None and opened["before"] != opened["entry"]:
        applied["also_set"] = {opened["menu"].name(): choice(opened["menu"]).get("choice", opened["entry"])}
        applied.pop("unchanged", None)          # the menu is another one now
    applied.update(_value_before(parms, before, kwargs.get("parm_tuple") is not None))
    capture.after(token, "set_parm", hou)
    named = {p.name(): c["choice"] for p, c in ((p, choice(p)) for p in parms) if c}
    if len(parms) == 1 and named:
        applied["choice"] = next(iter(named.values()))
    elif named:
        applied["choice"] = named
    return applied


def _held(parm) -> Any:
    """What a setting holds, in words a later write could use to put it back."""
    from .parm_authored import inspection, link_text
    try:
        link = link_text(parm)
        if link is not None:
            return "linked: %s" % link
        keys = inspection(parm).get("keyframe_count") or 0
        if keys:
            return "%d keyframe%s" % (keys, "s"[:keys != 1])
        kind = getattr(parm.parmTemplate(), "type", lambda: None)()
        return parm.evalAsString() if getattr(kind, "name", lambda: "")() == "Menu" else parm.eval()  # noqa: S307
    except _ERRORS as exc:
        _log.debug("the value before a write was not read: %s", exc)
        return _UNREAD


def _value_before(parms, before, vector) -> Dict[str, Any]:
    """``{"value_before": ...}`` for a write that changed something and was read, else ``{}``.
    "Not that one, the other" needs it: nothing else tells the model what to put back."""
    if _UNREAD in before or before == [_held(p) for p in parms]:
        return {}
    if vector:
        return {"value_before": before}
    return {"value_before": before[0] if len(parms) == 1 else {p.name(): v for p, v in zip(parms, before)}}


def _wrong_entry(parms, values) -> Optional[str]:
    """What to say when a value is no entry of a menu, or None. Houdini only says
    "Invalid menu item"; the entries let the next call be right. A string parameter
    with a menu takes any text, so it is left alone, and so are numbers and expressions."""
    for parm, value in zip(parms, values):
        if not isinstance(value, str) or not value or value[0] in "$`" or value.lstrip("-").isdigit():
            continue
        try:
            kind = parm.parmTemplate().type()
            menu = _menu(parm) if getattr(kind, "name", lambda: "")() == "Menu" else []
            if len(parms) > 1 and not parm.parmTemplate().menuItems():
                continue        # a scripted menu may change with the values written before it
            if not menu or value in [name for pair in menu for name in pair]:
                continue
        except Exception as exc:  # noqa: BLE001 -- unreadable menu: let Houdini judge
            _log.debug("menu entries unavailable: %s", exc)
            continue
        shown = ", ".join(_entry(*pair) for pair in menu[:MAX_CHOICES])
        more = " and %d more" % (len(menu) - MAX_CHOICES) if len(menu) > MAX_CHOICES else ""
        return "'%s' is not an entry of %s. Its entries: %s%s. Nothing was written." % (
            value, parm.name(), shown, more)
    return None


def _put_back(opened) -> None:
    if opened is None or opened["before"] == opened["entry"]:
        return
    try:
        opened["menu"].set(opened["before"])
        opened["menu"].pressButton()
    except Exception as exc:  # noqa: BLE001 -- the write's own failure is the one to report
        _log.warning("could not put %s back: %s", opened["menu"].name(), exc)
