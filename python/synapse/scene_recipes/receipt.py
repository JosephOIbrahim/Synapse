"""Write the closing message of a turn from what was read. No hou, no pxr.

``for_*`` turn results into a ``Receipt``; ``render_text`` words it. The model
has no part in either. Its own words go through ``render_note``, labelled.

Node names, prim paths and error text come from the scene and are not trusted:
``_safe`` keeps each one on its line and stops it reading as our own markup.
"""
from __future__ import annotations

import re
import unicodedata

from .contract import MET, NOT_MET, UNKNOWN, BuildPlan, CheckResult, Receipt

LINES = 12           # listed under one heading before "and N more"
CHECKED_LINES = 6
CLIP = 240
NOTE_CHARS = 2000

UNDO_BUILD = "One Ctrl+Z takes the build back."
#: The engine gives no label when the build sits inside a wider undo step, as in the panel.
UNDO_SHARED = "One Ctrl+Z takes the build back, with anything else done in the same step."
UNDO_OFF = ("Undo is turned off in Houdini, so Ctrl+Z will not take the build back. "
            "Delete the new nodes to remove it.")
UNDO_REFUSED = "Nothing was written, so there is nothing to undo."
UNDO_CLEANED = "The network is as it was. Ctrl+Z may step through one empty entry."
UNDO_LEFT = "Part of the build is still in the scene. Delete those nodes before trying again."
UNDO_UNSURE = ("Whether the clean-up finished could not be confirmed. Check the network for leftover "
               "nodes before trying again.")
UNDO_TURN = "Ctrl+Z steps back through these changes. It may take more than one."
ROP_NOTE = "The render node was not run, so problems that only show at render time are not known"
ELSEWHERE_NONE = "Nothing else changed in /stage, /obj or /out."
ELSEWHERE_UNREAD = "The rest of /stage, /obj and /out was not read in full, so other changes there are not known."
PART_ONLY = "Only part of the scene could be read, so there may be other changes"


# -- builders ----------------------------------------------------------------

def for_build(plan: BuildPlan, build_result, results, display=None, changes=None) -> Receipt:
    """A finished build. A check with no result counts as not confirmed. ``changes`` is
    everything ``reader.diff`` saw change around the build, None when that was not read."""
    if build_result.get("ok") is not True:
        return for_failure(plan, build_result)
    results = tuple(results)
    results += tuple(CheckResult(c, UNKNOWN, "was not read") for c in plan.checks
                     if not any(r.check == c for r in results))
    missing = {r.check.params["path"] for r in results
               if r.check.kind == "node" and r.status == NOT_MET}
    still_open = tuple(plan.still_open)
    if any(re.search(r"_rop(::[\d.]+)?$", str(n.get("type", ""))) and not n.get("existing")
           for n in plan.nodes):
        still_open += (ROP_NOTE,)
    if changes is not None:
        own = _made(build_result)
        changes = tuple(c for c in changes if not any(c.path == p or c.path.startswith(p + "/") for p in own))
    return Receipt(
        elsewhere=changes,
        outcome="built" if results and all(r.status == MET for r in results) else "partial",
        title=plan.title, made=tuple(p for p in _made(build_result) if p not in missing),
        display=display, results=results, still_open=still_open, chosen=tuple(plan.chosen),
        undo=UNDO_OFF if build_result.get("undo_off") else
        UNDO_BUILD if build_result.get("undo_label") else UNDO_SHARED)


def for_refusal(plan_or_title, refusal) -> Receipt:
    title = plan_or_title if isinstance(plan_or_title, str) else getattr(plan_or_title, "title", None)
    return Receipt(outcome="refused", title=str(title or "Recipe"), why=refusal.why,
                   next_step=refusal.next_step, undo=UNDO_REFUSED)


def for_failure(plan: BuildPlan, build_result) -> Receipt:
    """A build that did not finish. ``made`` is listed only when it may remain."""
    cleaned = build_result.get("cleaned")
    undo = UNDO_CLEANED if cleaned is True else UNDO_LEFT if cleaned is False else UNDO_UNSURE
    return Receipt(outcome="failed", title=plan.title,
                   made=() if cleaned is True else _made(build_result),
                   why=str(build_result.get("error") or "none was given"), undo=undo,
                   may_remain=cleaned is not True)


def for_lost(title: str, parent: str) -> Receipt:
    """SYNAPSE stopped waiting. The build may have finished, or may still."""
    return Receipt(outcome="failed", title=title, may_remain=True, undo=UNDO_UNSURE,
                   why="SYNAPSE lost track of the build in %s" % parent)


def for_turn(changes, complete, roots=("/stage", "/obj", "/out")) -> Receipt:
    """A turn without a recipe, from ``reader.diff``. ``complete`` is true only
    when both snapshots were; ``roots`` are the networks they covered."""
    changes = tuple(changes)
    return Receipt(outcome="changed" if changes else "unchanged",
                   title="Changes this turn in " + ", ".join(roots[:-1]) + " and " * (len(roots) > 1) + roots[-1], changes=changes,
                   still_open=() if complete is True else (PART_ONLY,),
                   undo=UNDO_TURN if changes else "")


def _made(build_result) -> tuple:
    made = build_result.get("made") or ()
    return tuple(made.values() if isinstance(made, dict) else made)


# -- text --------------------------------------------------------------------

def render_text(receipt: Receipt) -> str:
    """Markdown for the panel's narrow column: short lines, no table, no bold."""
    r = receipt
    blocks = ["### %s\n%s" % (_safe(r.title), _headline(r))]
    bad = [x for x in r.results if x.status == NOT_MET]
    unsure = [x for x in r.results if x.status not in (MET, NOT_MET)]
    blocks.append(_list("Not met", map(_result, bad)))
    blocks.append(_list("Not confirmed", map(_result, unsure)))
    if r.outcome == "failed":
        blocks.append(_list("May still be in the scene", map(_safe, r.made)))
    elif r.outcome in ("built", "partial"):
        blocks.append(_list("Made", map(_safe, r.made)))
        if r.display:
            blocks.append("The display flag is on %s" % _safe(r.display))
    if r.outcome == "built":
        # What reached the stage says more than "this node exists", so it is listed first.
        ranked = sorted(r.results, key=lambda x: x.check.kind in ("node", "wire", "parm"))
        blocks.append(_list("Checked", (_safe(x.check.says) for x in ranked), CHECKED_LINES))
        blocks.append(ELSEWHERE_NONE if r.elsewhere == () else "" if r.elsewhere else ELSEWHERE_UNREAD)
    blocks.append(_list("Also changed, and not part of this build", map(_change, r.elsewhere or ())))
    blocks.append(_list("Changed", map(_change, r.changes), LINES * 2))
    blocks.append(r.undo)
    if r.next_step:
        blocks.append("Next: " + _safe(r.next_step))
    blocks.append(_list("SYNAPSE chose", map(_safe, r.chosen)))
    blocks.append(_list("Still open", map(_safe, r.still_open)))
    return "\n\n".join(b for b in blocks if b)


def render_note(model_text) -> str:
    """The model's own words, quoted line by line so none reads as the receipt."""
    text = _clean(model_text, keep_lines=True).strip()
    if not text:
        return ""
    if len(text) > NOTE_CHARS:
        text = text[:NOTE_CHARS] + "…"
    text = text.replace("```", "'''")        # a fence would run on into the next block
    return "Model's note, not checked\n\n" + "\n".join(
        ("> " + line.strip()).rstrip() for line in text.splitlines())


def _headline(r: Receipt) -> str:
    if r.outcome == "refused":
        return "Not built. " + _safe(r.why)
    if r.outcome == "failed":
        return ("Not confirmed as built" if r.may_remain else "Not built") + ". Reason: " + _safe(r.why, quote=True)
    if r.outcome in ("changed", "unchanged"):
        part = " in the part that was read" if r.still_open else ""
        count = len(r.changes)
        if not count:
            return "No change found%s." % (part or " to nodes, wires, flags or parameters")
        return "%d change%s read from the scene%s." % (count, "s"[:count != 1], part and "," + part)
    total = len(r.results)
    if not total:
        return "Built, but nothing was checked."
    of = "of %d check%s" % (total, "s"[:total != 1])
    bad = sum(x.status == NOT_MET for x in r.results)
    unsure = total - bad - r.met
    if bad:
        return "Built, %d %s not met%s." % (bad, of, ", %d not confirmed" % unsure if unsure else "")
    if unsure:
        return "Built, %d %s not confirmed." % (unsure, of)
    return "Built, %d %s met. They cover the setup, not how it looks." % (total, of)


def _result(result: CheckResult) -> str:
    return _safe(result.check.says) + (": " + _safe(result.found) if result.found else "")


_VERBS = {"added": "Added", "removed": "Removed", "rewired": "Rewired", "retyped": "Changed type of",
          "parm": "Parameter on", "display": "Display:", "flag": "Flag:"}


def _change(change) -> str:
    verb = _VERBS.get(change.kind, "Changed")
    if change.kind == "added" and change.detail.startswith("renamed from "):
        verb = "Renamed"
    gap = " " if change.kind in ("display", "flag") else ": "
    return "%s %s%s" % (verb, _safe(change.path), gap + _safe(change.detail) if change.detail else "")


def _list(heading: str, lines, limit: int = LINES) -> str:
    lines = list(lines)
    if not lines:
        return ""
    shown = lines[:limit]
    if len(lines) > limit:
        shown.append("and %d more" % (len(lines) - limit))
    return heading + "\n" + "\n".join("- " + line for line in shown)


# -- untrusted text ----------------------------------------------------------

_PLAIN = re.compile(r"[\w\s.,:;/()'\"+=%$@?!…-]*")
# What the panel (or any Markdown reader) would take as emphasis, a list, a
# heading or a link even though every character is ordinary.
_READS_AS_MARKUP = re.compile(r"^\s*(?:[-+]|\d+[.)])\s|(?<!\w)_|_(?!\w)|://")


def _clean(text, keep_lines: bool = False) -> str:
    """Drop control and direction-changing characters; one line unless asked."""
    text = str(text if text is not None else "")
    text = "\n".join(text.splitlines()) if keep_lines else " ".join(text.split())
    return "".join(c for c in text if c == "\n" or unicodedata.category(c) not in ("Cc", "Cf", "Cs"))


def _safe(text, quote: bool = False) -> str:
    """Plain text as it is; anything that could act as markup as a code span."""
    text = _clean(text)
    if len(text) > CLIP:
        text = text[:CLIP - 1] + "…"
    if not quote and _PLAIN.fullmatch(text) and not _READS_AS_MARKUP.search(text):
        return text
    return "`%s`" % (text.replace("`", "'") or " ")
