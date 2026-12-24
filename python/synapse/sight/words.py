"""A ``Finding`` in plain words. No hou, no Qt.

Lines say what the pictures show and never why. Names and reasons come from the
scene: they are put on one line here, and whoever shows them escapes them.
"""
from __future__ import annotations

import math

from .contract import CHANGED, FAULT, NOT_LOOKED, OK, RECEIPT_LINES, UNCHANGED, Finding

VIEWPORT = "In the viewport, not a render"
MAY_NOT_SHOW = "The viewer may not show what was changed."
CLIP = 240

_KINDS = {"brighter": "brighter", "darker": "darker", "color": "a different color",
          "shape": "a different shape or position"}


def viewport_lines(finding: Finding, *, now_only: bool = False, may_not_show: bool = False,
                   limit: int = RECEIPT_LINES) -> tuple:
    """``now_only``: a name is only known to be visible now, not to have been
    there before. ``may_not_show``: nobody could tell if the viewer shows the change."""
    if finding.status == CHANGED:
        return _changed(finding, VIEWPORT, "Also in the viewport", now_only, limit)
    if finding.status == UNCHANGED:
        return (VIEWPORT + ": no visible change in this view."
                + (" " + MAY_NOT_SHOW if may_not_show else ""),)
    if finding.status == NOT_LOOKED:
        return ("The viewport was not compared: %s." % _why(finding),)
    if finding.tiny:
        return (VIEWPORT + ": something small may be different, too small to be sure.",)
    return ("Could not tell if the picture in the viewport changed: %s." % _why(finding),)


def render_lines(finding: Finding, earlier: str, *, limit: int = RECEIPT_LINES) -> tuple:
    """``earlier`` names the render it was compared with: "beauty.0001.exr from 2:32 PM"."""
    earlier = _one_line(earlier)
    lead = "In the render, compared with " + earlier
    ran = {"gpu": " Compared on the GPU.", "cpu": " Compared on the CPU."}.get(finding.ran_on, "")
    if finding.status == CHANGED:
        first, *rest = _changed(finding, lead, "Also in the render", True, limit, stops=True)
        return (first + ran, *rest)
    if finding.status == UNCHANGED:
        return (lead + ": no visible change." + ran,)
    if finding.status == NOT_LOOKED:
        return ("The render was not compared with %s: %s." % (earlier, _why(finding)),)
    if finding.tiny:
        return (lead + ": something small may be different, too small to be sure." + ran,)
    return ("Could not tell if the render changed from %s: %s." % (earlier, _why(finding)),)


def _changed(finding, lead, also, now_only, limit, stops=False) -> tuple:
    regions = sorted(finding.regions, key=lambda r: -r.share)
    if finding.whole_picture or not regions:
        kinds = {r.kind for r in regions}
        kind = _KINDS.get(kinds.pop()) if len(kinds) == 1 else None
        what = "the whole picture" if finding.whole_picture else "part of the picture"
        says = "%s %s%s (%s of it)" % (what, "is " + kind if kind in ("brighter", "darker") else
                                       "shows " + kind if kind else "is different",
                                       _stops(regions[0]) if stops and len(regions) == 1 else "",
                                       _share(finding.share))
        return ("%s: %s." % (lead, says),)
    total = len(regions) + max(0, finding.more_regions)
    shown = regions[:limit if total <= limit else limit - 1]
    lines = ["%s: %s." % (lead if i == 0 else also, _region(r, now_only, stops)) for i, r in enumerate(shown)]
    left = total - len(shown)
    if left:
        lines.append("%s: %d smaller area%s." % (also, left, "s"[:left != 1]))
    elif len(shown) == 1:
        lines[0] += " No other visible change."
    return tuple(lines)


def _region(region, now_only, stops) -> str:
    says = _KINDS.get(region.kind, "different") + (_stops(region) if stops else "")
    name = _one_line(region.name)
    if name:
        # A new shape may be a different prim, so only what is there now is known.
        says += (" where %s is visible now" if now_only or region.kind == "shape" else " on %s") % name
    return "%s, %s (%s of it)" % (says, position(region.box), _share(region.share))


def position(box) -> str:
    """Where a box sits, from its center: "top left of the picture"."""
    x0, y0, x1, y1 = box
    if x1 - x0 > .8 and y1 - y0 > .8:
        return "across the picture"
    third = lambda v, low, high: low if v < 1 / 3 else high if v > 2 / 3 else ""  # noqa: E731
    where = " ".join(filter(None, (third((y0 + y1) / 2, "top", "bottom"),
                                   third((x0 + x1) / 2, "left", "right"))))
    return (where or "middle") + " of the picture"


def _share(share) -> str:
    percent = share * 100
    if percent < 1:
        return "under 1%"
    return "over 99%" if 99 < percent < 100 else "%d%%" % round(percent)


def _stops(region) -> str:
    stops = region.stops
    if region.kind not in ("brighter", "darker") or stops is None or not math.isfinite(stops):
        return ""
    size = abs(stops)
    if size < .1:
        return " by under 0.1 stops"
    text = ("%.1f" % size).removesuffix(".0")
    return " by about %s stop%s" % (text, "" if text == "1" else "s")


def _why(finding) -> str:
    why = _one_line(finding.why).rstrip(". ") or "no reason was given"
    # It follows a colon, so "The timeline is playing" loses its capital.
    return why[0].lower() + why[1:] if why.split()[0] in ("A", "An", "No", "The") else why


def _one_line(text) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= CLIP else text[:CLIP - 1] + "…"


# -- a run of frames -----------------------------------------------------------------

def sequence_lines(frames, *, name: str = "", limit: int = RECEIPT_LINES) -> tuple:
    """A ``Frames`` in a few lines: when it starts to differ, where most, and which
    frames nobody could judge. ``name`` says what the frames are, such as "the sand"."""
    what = _one_line(name) or "the frames"
    if frames.why or not frames.rows:
        return (_fit("%s were not checked: %s." % (
            _capital(what) if not name else "Frames of " + what,
            _one_line(frames.why).rstrip(". ") or "there were none")),)
    rows = frames.rows
    by = {}
    for row in rows:
        by.setdefault(row["status"], []).append(row)
    ran = {"gpu": " On the GPU.", "cpu": " On the CPU.", "both": " On the GPU and the CPU."}.get(frames.ran_on, "")
    judged = len(rows) - sum(len(by.get(s, ())) for s in ("missing", "unread", "unclear"))
    lines = []
    if frames.job == "fireflies":
        hit = by.get("fireflies", ())
        if hit:
            worst = max(hit, key=lambda r: r["count"])
            lines.append("Fireflies in %d of %d frames of %s. Most in frame %d: %d.%s" % (
                len(hit), judged, what, worst["frame"], worst["count"], ran))
        elif judged:
            lines.append("No fireflies in %d frames of %s.%s" % (judged, what, ran))
    else:
        hit = by.get(CHANGED, ())
        if hit:
            most = max(hit, key=lambda r: r["share"])
            first = hit[0]["frame"]
            lines.append("%s differ%s from frame %d on: %d of %d frames.%s" % (
                _capital(what), "s" if name else "", first, len(hit), judged, ran) if len(hit) > 1 else
                "Only frame %d of %s differs, of %d.%s" % (first, what, judged, ran))
            area = max(most["regions"], key=lambda r: r["share"], default=None)
            says = _KINDS.get(area["kind"], "different") if area else "different"
            where = "across the picture" if most.get("whole_picture") or area is None else position(area["box"])
            lines.append("Most in frame %d: %s, %s (%s of it)." % (most["frame"], says, where, _share(most["share"])))
        elif judged:
            lines.append("No visible change in %d frames of %s.%s" % (judged, what, ran))
    for status, says in (("missing", "missing"), ("unread", "could not be read"), ("unclear", "could not be judged")):
        if status in by:
            lines.append("%s: %s." % (says.capitalize(), _runs([r["frame"] for r in by[status]])))
    return tuple(_fit(line) for line in lines[:limit])


def _runs(numbers) -> str:
    """[1, 2, 3, 7] as "frames 1 to 3 and 7"."""
    runs = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    says = [str(a) if a == b else "%d to %d" % (a, b) for a, b in runs]
    if len(says) > 5:
        says = says[:4] + ["%d more" % (len(numbers) - sum(b - a + 1 for a, b in runs[:4]))]
    text = says[0] if len(says) == 1 else ", ".join(says[:-1]) + " and " + says[-1]
    return ("frame " if len(numbers) == 1 else "frames ") + text


# -- checks on one picture and its scene -------------------------------------------

LINE = 160
#: A fault first, then what could not be told; within each, the most useful first.
_ORDER = ("camera", "picture", "clipping", "in_view", "empty", "subject", "dark", "bright", "noise", "materials", "lights")


def check_lines(checks, *, where: str = "the picture", limit: int = RECEIPT_LINES) -> tuple:
    """One line per ``Check`` that is not OK, most useful first; one line that says what
    was checked when all are. () for none. ``where`` is "the render" or "the viewport"."""
    checks = tuple(checks)
    bad = [c for c in checks if c.answer != OK]
    if not bad:
        return ("Checked %s: %s." % (where, _all_well(checks)),) if checks else ()
    names = {c.name for c in bad if c.answer == FAULT}
    # One cause, one line: a picture with nothing in it is not also dark and bare.
    if names & {"clipping", "in_view", "empty"}:
        bad = [c for c in bad if c.name != "subject"]
    if "empty" in names and "dark" in names:
        bad = [c for c in bad if c.name != "empty"]
    bad.sort(key=lambda c: (c.answer != FAULT, _ORDER.index(c.name) if c.name in _ORDER else len(_ORDER)))
    lines = [_fit(_check_line(c, where)) for c in bad]
    if len(lines) > limit:
        left = len(lines) - limit + 1
        lines = lines[:limit - 1] + ["%d more things to look at in %s." % (left, where)]
    return tuple(lines)


def _all_well(checks) -> str:
    names = {c.name for c in checks}
    says = []
    seen = next((c.facts.get("object") for c in checks if c.name in ("in_view", "clipping")), "")
    if "in_view" in names:
        says.append("%s is in the camera's view" % (_short(seen) if seen else "the camera sees something"))
    if "in_view" in names and not seen:
        says[-1] = "the camera sees something"
    if "empty" in names:
        says.append("it is not empty")
    if {"dark", "bright"} <= names:
        says.append("not too dark or blown out")
    if "noise" in names:
        says.append("not noisy")
    return ", ".join(says) or "nothing stood out"


def _check_line(check, where) -> str:
    facts, sure = check.facts, check.answer == FAULT
    why = _one_line(facts.get("why"))
    if check.name == "picture":
        return "%s was not checked: %s." % (_capital(where), why.rstrip(". ") or "no reason was given")
    if why:
        return "Could not tell what the camera sees: %s." % why
    camera, thing = _short(facts.get("camera")), _short(facts.get("object"))
    if check.name == "camera":
        return "There is no camera at %s." % camera if facts.get("camera") else "No camera is set."
    if check.name in ("in_view", "clipping"):
        return _view_line(facts, sure, camera, thing)
    if check.name == "empty":
        return ("Nothing can be seen in %s but a plain background." if sure
                else "Could not tell if %s shows anything but background.") % where
    if check.name == "subject":
        return ("Nothing stands out in %s where the subject should be." if sure
                else "Could not tell if the subject shows in %s.") % where
    if check.name == "dark":
        return ("%s is too dark to make anything out." if sure
                else "%s is very dark. That may be meant.") % _capital(where)
    if check.name == "bright":
        return "%s of %s is blown out to white%s." % (_capital(_share(facts["share"])), where,
                                                      "" if sure else ", which may be meant")
    if check.name == "noise":
        if sure:
            return "%s is noisy over %s of its lit parts." % (_capital(where), _share(facts["share"]))
        return "Could not tell if %s is noisy%s." % (where, " or has a fine texture" if facts["share"] else
                                                     ": too little of it is lit")
    if check.name == "lights":
        if not facts["count"]:
            return "There is no light in the scene."
        return "%s still at default brightness, which may be meant." % (
            "The light is" if facts["count"] == 1 else "All %d lights are" % facts["count"])
    if check.name == "materials":
        if sure:
            return "%s material." % ("The only object has no" if facts["count"] == 1
                                        else "None of the %d objects has a" % facts["count"])
        return "%d of %d objects have no material, such as %s." % (facts["bare"], facts["count"], thing)
    return "Something may be wrong with %s: %s." % (where, check.name)


def _view_line(facts, sure, camera, thing) -> str:
    where = facts.get("where")
    if where is None:
        return ("There is nothing in the scene for %s to see." % camera if not facts["count"]
                else "%s sees none of the %d objects in the scene." % (camera, facts["count"]))
    if where == "nothing":
        return "%s has nothing in it that %s could see." % (thing, camera)
    also = " %d more too." % facts["more"] if facts.get("more") else ""
    part = "" if where in ("too_near", "too_far") else "part of " if sure else "maybe part of "
    if where in ("too_near", "cut_near", "too_far", "cut_far"):
        near = where.endswith("near")
        return "%s cuts away %s%s: it is %s to %s away and %s clipping is at %s.%s" % (
            camera, part, thing, _number(facts["nearest"]), _number(facts["farthest"]),
            "near" if near else "far", _number(facts["near" if near else "far"]), also)
    if where == "behind":
        return "%s is behind %s." % (thing, camera)
    sides = " and ".join(facts.get("sides") or ()) or "side"
    if where == "outside":
        return "%s is out of view of %s, past the %s edge." % (thing, camera, sides)
    if len(facts.get("sides") or ()) == 4:
        return "%s fills more than the whole view of %s." % (thing, camera)
    return "%s %s cut off at the %s of the view of %s." % (thing, "is" if sure else "may be", sides, camera)


def _number(value) -> str:
    return "%.3g" % value


def _capital(text) -> str:
    return text[:1].upper() + text[1:]


def _short(path, room: int = 44) -> str:
    """A scene path that fits a line: its end is what tells two apart."""
    text = _one_line(path)
    return text if len(text) <= room else "…" + text[-(room - 1):]


def _fit(line) -> str:
    return line if len(line) <= LINE else line[:LINE - 1] + "…"
