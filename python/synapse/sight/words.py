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
BLACK = 0.0003            # linear; at or under this a pixel shows as 0 of 255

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
        lines[0] += " No other clear change, specks aside."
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


CLOSING = "In the closing picture of the viewport, not a render"
CLOSING_LINES = 2


def closing_lines(checks, *, limit: int = CLOSING_LINES) -> tuple:
    """What the checks on the closing picture alone found: nothing when all is well.

    The "empty" answer is left out: "nothing stands out" was false too often to say
    (docs/SIGHT.md, "In the closing picture")."""
    bad = tuple(c for c in checks if c.answer != OK and c.name != "empty")
    if not bad:
        return ()
    lines = []
    for i, check in enumerate(_ranked(bad)[:limit]):
        if check.name == "picture":          # nothing was looked at, so there is nothing to lead with
            lines.append(_fit(_check_line(check, "the closing picture")))
            continue
        says = _check_line(check, "the picture")
        lead = CLOSING if i == 0 else "Also in" + CLOSING[2:]
        lines.append(_fit("%s: %s" % (lead, says[:1].lower() + says[1:])))
    return tuple(lines)


def moved_lines(finding: Finding, closing: tuple) -> tuple:
    """The view changed, so there is no comparison; ``closing`` may still say something."""
    return ("The view changed, so the pictures were not compared: %s." % _why(finding), *closing)


# -- the shot as it stands ----------------------------------------------------------

def shot_lines(shot) -> tuple:
    """What the scene holds, in the same order every time: objects and materials, the
    camera, the lights, stand-ins. Facts only: many are what the artist meant."""
    if shot.why:
        return ("The shot was not read: %s." % _one_line(shot.why).rstrip(". "),)
    names = _names([t.path for t in shot.things] + [l.path for l in shot.lights] + [p for p, _ in shot.stand_ins])
    camera = [_camera_line(shot, names, 3)]
    if len(camera[0]) > LINE:          # two lines before any name is lost
        camera = [_fitting(lambda *how: _sentences([_sees(shot)] + _clipping(*how)), shot, names),
                  _fitting(lambda *how: _sentences(map(_capital, _out_of_view(*how))), shot, names)]
    lines = [_fitting(_materials_line, shot, names), *camera, _fitting(_lights_line, shot, names)]
    how = {"box": "as a box", "unloaded": "not loaded", "proxy": "only a proxy"}
    if shot.stand_ins:
        lines.append("Not the real asset: %s." % _some(["%s (%s)" % (names[p], how[h]) for p, h in shot.stand_ins]))
    return tuple(_fit(line) for line in lines if line)


def _fitting(line, shot, names) -> str:
    """The line with as many names as fit, so that what it says is never cut off."""
    for most in (3, 2, 1):
        text = line(shot, names, most)
        if len(text) <= LINE:
            return text
    return line(shot, names, 0)


def shot_headline(shot) -> str:
    """One short line for under the turn's change count: what stands out, or the counts."""
    if shot.why:
        return "The shot was not read: %s" % _one_line(shot.why).rstrip(". ")
    if not shot.things:
        return "In the scene now: " + (_count(len(shot.stand_ins), "stand-in") + " and no real objects" if shot.stand_ins
                                       else "no objects to see")
    total, says = len(shot.things), []
    bare = sum(t.material in ("bare", "broken") for t in shot.things)
    says.append("%d without a working material" % bare if bare else
                "some parts without a material" if any(t.material == "some" for t in shot.things)
                else "materials not all known" if any(not t.material for t in shot.things) else "with a material" if total == 1 else "all with a material")
    if shot.camera:
        says.append("%s in view" % _seen(shot))
        gone = sum(t.view == "clipped" and t.sure and t.whole for t in shot.things)
        cut, maybe = (sum(t.view == "clipped" and t.sure == sure for t in shot.things) for sure in (True, False))
        says += ["%d removed by clipping" % gone] if gone else []
        says += ["%d cut by clipping" % (cut - gone)] if cut > gone else []
        says += ["%d maybe cut by clipping" % maybe] if maybe else []
    else:
        says.append(("no camera loaded" if _unloaded(shot) else "no camera") if not shot.cameras else "camera missing" if shot.lost_camera else "no camera chosen")
    astray = sum(l.misses and not l.off for l in shot.lights)
    off = sum(l.off for l in shot.lights)
    says += ["lights only inside copies" if shot.copied_lights else "no light loaded" if _unloaded(shot) else "no light"] if not shot.lights else ["%s off" % _count(off, "light")] if off else []
    says += ["%s facing away" % _count(astray, "light")] if astray else []
    says += ["%s" % _count(len(shot.stand_ins), "stand-in")] if shot.stand_ins else []
    left = _unchecked(shot)
    return _fit("In the scene now: %s%s %s" % (_count(total + left, "object"), ", %d checked:" % total if left else ",",
                                               ", ".join(says)))


def _materials_line(shot, names, most) -> str:
    total = len(shot.things)
    if not total:
        return ("There is nothing in the scene but stand-ins." if shot.stand_ins else
                "There are no objects in the scene, or they are hidden.")
    by = {}
    for t in shot.things:
        by.setdefault(t.material, []).append(names[t.path])
    left = _unchecked(shot)
    head = _count(total + left, "object")
    if left:
        head += ", %d checked" % total
    if len(by.get("bound", ())) == total:
        good = "with a material" if total == 1 else "all with a material"
        return "%s%s %s." % (head, ":" if left else ",", good)
    says = ["%s %s" % (what, _some(by[key], most)) for key, what in (
        ("bare", "no material on"), ("broken", "a material that does not work on"),
        ("some", "a material on some parts only:"), ("", "could not tell the material of")) if key in by]
    return "%s. %s." % (head, _capital("; ".join(says)))


def _unchecked(shot) -> int:
    """Stand-ins with nothing to look at: not loaded, or only a proxy. A box is an object."""
    seen = {t.path for t in shot.things}
    return len({path for path, _ in shot.stand_ins} - seen)


def _unloaded(shot, path="") -> bool:
    """Some asset isn't loaded (and holds ``path``), so what it brings can't be seen."""
    return any(how == "unloaded" and (path + "/").startswith(at + "/" if path else "") for at, how in shot.stand_ins)


def _in_view(thing) -> bool:
    return thing.view in ("in", "partly") or thing.view == "clipped" and not thing.whole


def _camera_line(shot, names, most) -> str:
    if shot.lost_camera and _unloaded(shot, shot.lost_camera):
        return "The camera to look through, %s, is in an asset that is not loaded." % _short(shot.lost_camera)
    if shot.lost_camera:
        return "The camera to look through, %s, is missing or is not a camera." % _short(shot.lost_camera)
    if not shot.camera:
        return ("There is no camera%s." % (" in what is loaded" if _unloaded(shot) else "") if not shot.cameras else
                "%d cameras, and no render settings name one." % len(shot.cameras))
    if not shot.things:
        return ""
    return _sentences([_sees(shot)] + _clipping(shot, names, most) + _out_of_view(shot, names, most))


def _seen(shot) -> str:
    """How many are in view: "2", or "2 to 3" when one of them could not be told."""
    least = sum(_in_view(t) and t.sure for t in shot.things)
    most = least + sum(not t.sure and t.view != "empty" for t in shot.things)
    return str(least) if least == most else "%d to %d" % (least, most)


def _sees(shot) -> str:
    total = len(shot.things)
    return "%s sees %s of %s" % (_short(shot.camera), _seen(shot), "the %d checked" % total if _unchecked(shot) else total)


def _sentences(says) -> str:
    return "".join(_capital(s) + ". " if i else s + ". " for i, s in enumerate(says)).rstrip()


def _clipping(shot, names, most) -> list:
    says = []
    for sure in (True, False):
        for whole, what in ((True, "removed whole"), (False, "cut")):
            for cut in ("near", "far"):
                hit = [names[t.path] for t in shot.things
                       if t.view == "clipped" and (t.cut, t.sure, t.whole) == (cut, sure, whole)]
                says += ["%s%s by %s clipping: %s" % ("" if sure else "maybe ", what, cut, _some(hit, most))] if hit else []
    return says


def _out_of_view(shot, names, most) -> list:
    says = []
    for view, sure, what in (("out", True, "out of view"), ("out", False, "maybe out of view"), ("partly", True, "partly in view"),
                             ("partly", False, "maybe partly in view"), ("empty", False, "without a size")):
        hit = [names[t.path] for t in shot.things if t.view == view and t.sure == sure]
        says += ["%s: %s" % (what, _some(hit, most))] if hit else []
    return says


def _lights_line(shot, names, most) -> str:
    lights = shot.lights
    if not lights:
        return ("The only lights are inside copies, which were not looked at." if shot.copied_lights else
                "There is no light in what is loaded, or it is hidden." if _unloaded(shot) else
                "There is no light, or it is hidden.")
    # Stand-ins with nothing to look at may be right in front of the light.
    every, no = ("every checked object", "no checked object") if _unchecked(shot) else ("every object", "no object")
    on = [l for l in lights if not l.off]
    plain = [l for l in on if not l.misses]
    # What an artist has to act on comes first.
    kinds = (([l for l in lights if l.off], "off", lambda l: "%s is off, at intensity 0" % names[l.path]),
             ([l for l in on if l.misses], "facing away from " + every,
              lambda l: "%s faces away from %s" % (names[l.path], every)),
             ([l for l in lights if l.in_front], "standing in front of an object", lambda l: "%s stands in front of %s" % (
                 names[l.path], _some([names[p] for p in l.in_front], most))),
             ([l for l in plain if l.aims], "pointing at an object",
              lambda l: "%s %s %s" % (names[l.path], "points at" if l.sure else "may point at", names[l.aims])),
             ([l for l in plain if l.directed and not l.aims], "whose center line meets " + no,
              lambda l: "the center line of %s meets %s" % (names[l.path], no)),
             ([l for l in on if l.kind == "DistantLight"], "shining one way across the whole scene",
              lambda l: "%s shines one way across the whole scene" % names[l.path]))
    says = []
    for some, what, line in kinds:
        says += list(map(line, some)) if len(some) <= most else ["%d %s" % (len(some), what)]
    same = sum(l.untouched for l in lights)
    if same:
        says.append("%s at default brightness" % ("all" if same == len(lights) > 1 else "it is" if len(lights) == 1 else same))
    return _count(len(lights), "light") + (": " + "; ".join(says) if says else "") + "." + (
        " Lights inside copies were not looked at." if shot.copied_lights else "")


def _names(paths) -> dict:
    """The last part of each path, or more of it where two would read the same, in quotes:
    a prim can be named "nothing" or "and"."""
    paths, out = list(dict.fromkeys(paths)), {}
    split = {path: path.strip("/").split("/") for path in paths}
    same = {}                      # how many paths end the same way
    for parts in split.values():
        for size in range(1, len(parts) + 1):
            end = tuple(parts[-size:])
            same[end] = same.get(end, 0) + 1
    for path, parts in split.items():
        size = next((n for n in range(1, len(parts)) if same[tuple(parts[-n:])] == 1), len(parts))
        name = "/".join(parts[-size:])
        if len(name) > ROOM and size > 1:      # the first part shown is what tells them apart
            first = parts[-size]
            name = "%s/…%s" % (first if len(first) <= ROOM // 2 else "…" + first[1 - ROOM // 2:], name[-(ROOM // 2 - 2):])
        out[path] = _short(name, ROOM)
    seen = {}
    for name in out.values():
        seen[name] = seen.get(name, 0) + 1
    return {path: '"%s"' % (name if seen[name] == 1 else _one_line(path)) for path, name in out.items()}


def _some(names, most=3, join=", ") -> str:
    """``most`` names and how many more; with 0, how many objects."""
    names = list(names)
    if not most:
        return _count(len(names), "object")
    return join.join(names if len(names) <= most else names[:most] + ["and %d more" % (len(names) - most)])


def _count(n, word) -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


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
    lines = []
    if frames.job == "fireflies":
        hit = by.get("fireflies", ())
        if hit:
            worst = max(hit, key=lambda r: r["count"])
            lines.append("Fireflies in %d of %d frames of %s. Most in frame %d: %d.%s" % (
                len(hit), len(rows), what, worst["frame"], worst["count"], ran))
        elif "clean" in by:
            lines.append("No fireflies in %s of %s.%s" % (_count(len(by["clean"]), "frame"), what, ran))
    else:
        hit = by.get(CHANGED, ())
        if hit:
            most = max(hit, key=lambda r: r["share"])
            first = hit[0]["frame"]
            lasts = all(r["status"] == CHANGED for r in rows if r["frame"] > first)
            alone = len(by.get(UNCHANGED, ())) == len(rows) - 1        # the others were all compared
            when = "from frame %d on" % first if lasts else "in " + _runs([r["frame"] for r in hit])
            lines.append("%s differ%s %s: %d of %d frames.%s" % (
                _capital(what), "s" if name else "", when, len(hit), len(rows), ran) if len(hit) > 1 else
                "%s %d of %s differs, of %d.%s" % ("Only frame" if alone else "Frame", first, what, len(rows), ran))
            area = max(most["regions"], key=lambda r: r["share"], default=None)
            says = _KINDS.get(area["kind"], "different") if area else "different"
            where = "across the picture" if most.get("whole_picture") or area is None else position(area["box"])
            lines.append("Most in frame %d: %s, %s (%s of it)." % (most["frame"], says, where, _share(most["share"])))
        elif UNCHANGED in by:
            lines.append("No visible change in %s of %s.%s" % (_count(len(by[UNCHANGED]), "frame"), what, ran))
    rest = ["%s: %s." % (says, _runs([r["frame"] for r in by[status]])) for status, says in (
        ("broken", "Broken pixels, which hold no number"), ("missing", "Missing"), ("unread", "Could not be read"),
        ("unclear", "Could not be judged")) if status in by]
    room = max(1, limit - len(lines))
    lines += rest if len(rest) <= room else rest[:room - 1] + [" ".join(rest[room - 1:])]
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
        return "frames %s (and %d more)" % (", ".join(says[:4]), len(numbers) - sum(b - a + 1 for a, b in runs[:4]))
    text = says[0] if len(says) == 1 else ", ".join(says[:-1]) + " and " + says[-1]
    return ("frame " if len(numbers) == 1 else "frames ") + text


# -- checks on one picture and its scene -------------------------------------------

LINE = 160
ROOM = 32                  # for one name in a line about the shot
#: A fault first, then what could not be told; within each, the most useful first.
_ORDER = ("camera", "picture", "clipping", "in_view", "empty", "subject", "dark", "bright", "noise", "materials", "lights")


def check_lines(checks, *, where: str = "the picture", limit: int = RECEIPT_LINES) -> tuple:
    """One line per ``Check`` that is not OK, most useful first; one line that says what
    was checked when all are. () for none. ``where`` is "the render" or "the viewport"."""
    checks = tuple(checks)
    bad = [c for c in checks if c.answer != OK]
    if not bad:
        return ("Checked %s: %s." % (where, _all_well(checks)),) if checks else ()
    lines = [_fit(_check_line(c, where)) for c in _ranked(bad)]
    if len(lines) > limit:
        left = len(lines) - limit + 1
        lines = lines[:limit - 1] + ["%d more things to look at in %s." % (left, where)]
    return tuple(lines)


def _ranked(bad) -> list:
    """One cause, one line, most useful first. ``bad`` are the checks that are not OK."""
    names = {c.name for c in bad if c.answer == FAULT}
    # A picture with nothing in it is not also bare where the subject should be.
    if names & {"clipping", "in_view", "empty"}:
        bad = [c for c in bad if c.name != "subject"]
    # In a picture this dark, whether anything stands out is the same question.
    if "dark" in names:
        bad = [c for c in bad if c.name != "empty"]
    return sorted(bad, key=lambda c: (c.answer != FAULT, _ORDER.index(c.name) if c.name in _ORDER else len(_ORDER)))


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
        return ("Nothing stands out from the background in %s." if sure
                else "Could not tell if anything stands out from the background in %s.") % where
    if check.name == "subject":
        return ("Nothing stands out in %s where the subject should be." if sure
                else "Could not tell if the subject shows in %s.") % where
    if check.name == "dark":
        if not sure:
            return "No part of %s is brighter than a dark gray. Could not tell if things can be made out." % where
        if facts.get("top", 1.0) <= BLACK:
            return "%s is all black." % _capital(where)
        return "No part of %s is brighter than a very dark gray." % where
    if check.name == "bright":
        if sure:
            return "%s of %s is pure white or close to it." % (_capital(_share(facts["share"])), where)
        return "Could not tell if %s is blown out: %s of it is pure white or close to it." % (where, _share(facts["share"]))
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
    return "Could not tell what the %s check of %s found." % (check.name, where)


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
