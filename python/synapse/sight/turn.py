"""One turn of sight: a look before the first change, a look after, one comparison.

The panel calls ``TurnSight``, on the turn's own thread. It never raises: a part
that fails becomes a note saying the pictures could not be compared.
"""
from __future__ import annotations

import atexit
import logging
import os
import re
import shutil
import tempfile
import threading
import time
import weakref
from collections import Counter
from dataclasses import replace

from . import settings, words
from .contract import CHANGED, NOT_LOOKED, RECEIPT_LINES, UNCHANGED, UNCLEAR, Finding, SightNote

logger = logging.getLogger(__name__)

PAIR_WAIT = 0.25          # seconds between the two pictures of a pair
SETTLE_WAIT = 1.0         # before the one retry when the viewer was still loading
SLOW_MS = 1500.0          # of Houdini's main thread, for one turn
SLOW_TURNS = 2
MAIN_THREAD = "SYNAPSE was working on Houdini's main thread, where a look would freeze it"
STOPPED = "the look at the viewport stopped early because of a problem in SYNAPSE"
SLOW = "Taking pictures of the viewport was slow twice, so SYNAPSE stops looking for this session."

_LOADING = re.compile(r"\bstill\b|\bsettl", re.I)

_lock = threading.Lock()
_last: SightNote | None = None
_root = ""
_slow_turns = 0


def last_note() -> SightNote | None:
    """The newest note, for "what changed in the picture?"."""
    return _last


class TurnSight:
    """``viewport`` has take, comparable, shows and names_at; ``compare`` is
    ``run_change``. Both are swapped in tests."""

    def __init__(self, viewport=None, compare=None, sleep=None, clock=None):
        self._viewport, self._compare = viewport, compare
        self._sleep, self._clock = sleep or time.sleep, clock or time.perf_counter
        self._asked = self._active = False
        self._why = ""              # already known that there will be no comparison
        self._status = NOT_LOOKED
        self._before: list = []
        self._folder = self._clean = None
        self._shots_ms = {"before_ms": 0.0, "after_ms": 0.0}

    def before(self) -> None:
        """Ahead of each call that can change the scene. Works once."""
        if self._asked:
            return
        self._asked = True
        try:
            if settings.paused() or not settings.is_on() or not settings.python_path():
                return
            self._active = True
            if _on_main_thread():
                self._why = MAIN_THREAD
                return
            self._folder = tempfile.mkdtemp(prefix="turn-", dir=_session_folder())
            # Also runs when the turn is dropped without closing, and on exit.
            self._clean = weakref.finalize(self, shutil.rmtree, self._folder, True)
            self._before = self._pair("before", None)
        except Exception:  # noqa: BLE001 -- the change itself must go ahead
            logger.warning("sight could not look before the change", exc_info=True)
            self._status, self._why = UNCLEAR, STOPPED

    def closing(self, changed=(), removed=(), cancelled=False, added=()) -> SightNote | None:
        """The turn's note, or None when nothing was looked at or the artist stopped.

        ``changed``, ``removed`` and ``added`` are node paths. With none of them a
        name is only said to be visible now, never to be what changed."""
        if not self._active:
            return None
        self._active = False
        try:
            if cancelled:
                return None
            started, finding, extra, timing = self._clock(), None, {}, {}
            try:
                finding, extra = self._look(tuple(changed or ()), tuple(removed or ()), tuple(added or ()), timing)
            except Exception:  # noqa: BLE001 -- "could not tell" is the answer
                logger.warning("sight could not compare the viewport", exc_info=True)
                finding = Finding(UNCLEAR, STOPPED)
            return self._note(finding, extra, {**timing, "closing_ms": self._ms(started)})
        except Exception:  # noqa: BLE001
            logger.warning("sight could not write its note", exc_info=True)
            return SightNote(UNCLEAR, words.viewport_lines(Finding(UNCLEAR, STOPPED)))
        finally:
            if self._clean is not None:
                self._clean()

    # -- steps ---------------------------------------------------------------

    def _look(self, changed, removed, added, timing) -> tuple:
        if self._why:
            return Finding(self._status, self._why), {}
        if _on_main_thread():
            return Finding(NOT_LOOKED, MAIN_THREAD), {}
        stop = _refusal(self._before)
        if stop:
            return stop, {}
        view, eyes = self._before[0].view, self._eyes()
        after = self._pair("after", view)
        stop = _refusal(after) or self._mismatch(view, self._before + after)
        if stop:
            return stop, {}
        # The node on show may have moved during the turn. The later one is what is seen.
        view = after[-1].view
        shows = eyes.shows(view, changed + added) if changed or added else None
        if shows is False:
            return Finding(NOT_LOOKED, "the viewer shows %s, which does not include this change"
                           % (view.shown or view.network)), {}

        finding = self._run(after, timing)
        if finding.status == UNCLEAR and not finding.tiny and _LOADING.search(finding.why):
            self._sleep(SETTLE_WAIT)
            after = self._pair("again", view)
            stop = _refusal(after) or self._mismatch(view, after)
            if stop:
                return stop, {}
            finding = self._run(after, timing)
        if finding.status == CHANGED:
            started = self._clock()
            finding = self._named(finding, view, removed)
            timing["names_ms"] = self._ms(started)
        return finding, {"now_only": bool(removed or added or not changed), "may_not_show": shows is not True}

    def _eyes(self):
        if self._viewport is None:
            from . import viewport
            self._viewport = viewport
        return self._viewport

    def _pair(self, tag, like) -> list:
        """Two pictures a moment apart, or the one that was refused."""
        shots = []
        for number in (1, 2):
            if shots:
                self._sleep(PAIR_WAIT)
            shot = self._eyes().take(self._folder, "%s%d" % (tag, number), like=like or
                                     (shots[0].view if shots else None))
            self._shots_ms["before_ms" if tag == "before" else "after_ms"] += shot.took_ms
            shots.append(shot)
            if not shot.path:
                break
        return shots

    def _mismatch(self, view, shots) -> Finding | None:
        for shot in shots:
            why = self._eyes().comparable(view, shot.view)
            if why:
                return Finding(UNCLEAR, why)
        return None

    def _run(self, after, timing) -> Finding:
        compare = self._compare
        if compare is None:
            from ..host.retina_worker import run_change as compare
        started = self._clock()
        finding = compare([s.path for s in self._before], [s.path for s in after], roots=[self._folder],
                          mode="viewport", picture=os.path.join(self._folder, "comparison.png"))
        timing["compare_ms"] = timing.get("compare_ms", 0.0) + self._ms(started)
        return finding

    def _named(self, finding, view, removed) -> Finding:
        """A name where most of an area's points agree. A failed read leaves it out."""
        points = [p for r in finding.regions for p in r.points]
        try:
            names = list(self._eyes().names_at(view, points)) if points else []
        except Exception:  # noqa: BLE001 -- the comparison itself still stands
            logger.warning("sight could not name what changed", exc_info=True)
            names = []
        if len(names) != len(points):
            names = [""] * len(points)
        regions = []
        for region in finding.regions:
            mine, names = names[:len(region.points)], names[len(region.points):]
            name, votes = Counter(mine).most_common(1)[0] if mine else ("", 0)
            if votes * 2 <= len(mine) or _at_or_below(name, removed):
                name = ""
            regions.append(replace(region, name=name))
        return replace(finding, regions=tuple(regions))

    def _note(self, finding, extra, timing) -> SightNote:
        timing = {**self._shots_ms, **timing, "ran_on": finding.ran_on}
        slow = _count_slow(sum(self._shots_ms.values()))
        lines = words.viewport_lines(finding, limit=RECEIPT_LINES - slow, **extra) + (SLOW,) * slow
        note = SightNote(finding.status, lines, _keep_picture(finding), timing)
        global _last
        _last = note
        return note

    def _ms(self, started) -> float:
        return round((self._clock() - started) * 1000., 1)


def _on_main_thread() -> bool:
    return threading.current_thread() is threading.main_thread()


def _refusal(shots) -> Finding | None:
    for shot in shots:
        if not shot.path or shot.view is None:
            return Finding(NOT_LOOKED, shot.why or "the picture was not taken")
    return None


def _at_or_below(name, paths) -> bool:
    return any(name == p or name.startswith(p.rstrip("/") + "/") for p in paths)


def _count_slow(ms) -> bool:
    """True once: on the turn that turns sight off for the session."""
    global _slow_turns
    if ms <= SLOW_MS:
        return False
    with _lock:
        _slow_turns += 1
        if _slow_turns < SLOW_TURNS:
            return False
        _slow_turns = 0             # turning sight on again starts a new count
    settings.pause_for_session()
    logger.warning("sight took %.0f ms of Houdini's main thread and is off for this session", ms)
    return True


def _session_folder() -> str:
    global _root
    with _lock:
        if not _root or not os.path.isdir(_root):
            _root = tempfile.mkdtemp(prefix="synapse-sight-")
            atexit.register(shutil.rmtree, _root, True)
        return _root


def _keep_picture(finding) -> str:
    """Move the comparison out of the turn's folder. It replaces the one before."""
    if finding.status not in (CHANGED, UNCHANGED, UNCLEAR) or not finding.picture \
            or not os.path.isfile(finding.picture):
        return ""
    kept = os.path.join(_session_folder(), "last-comparison" + os.path.splitext(finding.picture)[1])
    try:
        os.replace(finding.picture, kept)
    except OSError as exc:          # still open in a viewer
        logger.warning("the comparison picture was not kept: %s", exc)
        return ""
    return kept
