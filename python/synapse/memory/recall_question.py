"""What a recall question asks for besides its subject: a day, or an older or
newer decision. Also the shot-number spelling the question and record share.

Pure Python. ``store.SynapseMemory.recall`` matches the words; this reads the
part of a question that no record repeats ("before we changed it", "on
October 14", "the first decision").
"""
from __future__ import annotations

import calendar
import re
import time
from datetime import date, timedelta
from typing import NamedTuple, Optional, Tuple

NEWEST, OLDEST, PREVIOUS = "newest", "oldest", "previous"

_MONTHS = {name.lower(): n for n, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.lower(): n for n, name in enumerate(calendar.month_abbr) if name})
_MONTHS["sept"] = 9
_DAYS = {name.lower(): n for n, name in enumerate(calendar.day_name)}
_MONTH = "(%s)\\.?" % "|".join(sorted(_MONTHS, key=len, reverse=True))
_YEAR = r"(?:,?\s+(\d{4}))?"

_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_MONTH_DAY = re.compile(r"\b%s\s+(\d{1,2})(?:st|nd|rd|th)?\b%s" % (_MONTH, _YEAR), re.I)
_DAY_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?%s(?!\w)%s" % (_MONTH, _YEAR), re.I)
_WEEKDAY = re.compile(r"\b(?:last|on|this|past)\s+(%s)\b" % "|".join(_DAYS), re.I)
_RELATIVE = re.compile(r"\b(today|yesterday|this week|last week)\b", re.I)

_OLDEST = re.compile(r"\b(first|original|originally|initial|initially|earliest)\b", re.I)
_PREVIOUS = re.compile(
    r"\bprevious(?:ly)?\b(?!\s+(?:decid|agree|settle|cho))|\bused to be\b"
    r"|\bbefore(?=\s*(?:[?.!]*$|(?:we|i|you|it|that|this|the change)\b))", re.I)
_NEWEST = re.compile(r"\b(latest|newest|most recent(?:ly)?|last)\b", re.I)

_SHOT = re.compile(r"\b(?:shot|sh)[ \t_-]*0*(\d+)\b", re.I)


class Asked(NamedTuple):
    text: str                                 # the question without its day
    days: Optional[Tuple[date, date]]         # first and last local day, or None
    order: Optional[str]                      # NEWEST, OLDEST, PREVIOUS or None


def shots(text: str) -> str:
    """``text`` with shot numbers spelt one way: "shot 10" and "sh010" agree."""
    return _SHOT.sub(lambda m: "sh" + m.group(1), text)


def local_day(created_at: str) -> Optional[date]:
    """The artist's calendar day of a record's UTC timestamp."""
    try:
        stamp = calendar.timegm(time.strptime(created_at[:19], "%Y-%m-%dT%H:%M:%S"))
        return date(*time.localtime(stamp)[:3])
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _date(year, month, day, today: date) -> Optional[date]:
    try:
        if year:
            return date(int(year), int(month), int(day))
        found = date(today.year, int(month), int(day))
        # With no year the past one is meant: December, asked about in January.
        return found if found <= today else date(today.year - 1, int(month), int(day))
    except ValueError:
        return None


def _days(query: str, today: date):
    """(span, match) of the first day the question names, else (None, None)."""
    m = _ISO.search(query)
    if m:
        day = _date(m[1], m[2], m[3], today)
        return ((day, day), m) if day else (None, None)
    for pattern, month, number in ((_MONTH_DAY, 1, 2), (_DAY_MONTH, 2, 1)):
        m = pattern.search(query)
        day = _date(m[3], _MONTHS[m[month].lower()], m[number], today) if m else None
        if day:
            return (day, day), m
    m = _WEEKDAY.search(query)
    if m:
        back = (today.weekday() - _DAYS[m[1].lower()]) % 7
        if m[0].lower().startswith(("last", "past")):
            back = back or 7
        day = today - timedelta(days=back)
        return (day, day), m
    m = _RELATIVE.search(query)
    if m:
        word, monday = m[1].lower(), today - timedelta(days=today.weekday())
        return {"today": (today, today),
                "yesterday": (today - timedelta(days=1),) * 2,
                "this week": (monday, today),
                "last week": (monday - timedelta(days=7), monday - timedelta(days=1))}[word], m
    return None, None


def read(query: str, today: Optional[date] = None) -> Asked:
    today = today or date(*time.localtime()[:3])
    days, match = _days(query, today)
    text = query[:match.start()] + " " + query[match.end():] if match else query
    order = (OLDEST if _OLDEST.search(text) else PREVIOUS if _PREVIOUS.search(text)
             else NEWEST if _NEWEST.search(text) else None)
    return Asked(shots(text), days, order)
