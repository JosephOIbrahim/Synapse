"""A ``Finding`` in plain words. No hou, no Qt.

Lines say what the pictures show and never why. Names and reasons come from the
scene: they are put on one line here, and whoever shows them escapes them.
"""
from __future__ import annotations

import math

from .contract import CHANGED, NOT_LOOKED, RECEIPT_LINES, UNCHANGED, Finding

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
