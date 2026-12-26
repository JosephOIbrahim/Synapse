"""What an answer may rest on. Nothing is called proven on a guess about Houdini.

A finding names its ground: ``READ`` when two things in this scene were read and compared, ``MEANS``
when it follows from what the thing is by Houdini's own help (a locked setting can't be typed in), or
the id of a rule in tests/dive/ASSUMPTIONS.md. A rule counts only once scripts/dive_probe.py or
scripts/dive_probe_model.py has seen it hold in a real Houdini. Until then the finding is still told,
as a place to look and never as the reason.
"""
from __future__ import annotations

READ, MEANS = "read", "means"
BUILD = "22.0.508"

# Rules seen to hold in Houdini 22.0.508, 2026-12-26. An id goes in here only from a probe's result.
MEASURED = frozenset((
    "M01", "M03", "M04", "M06", "M09", "M11", "M15",
    "R05", "T20", "T23",
    "W01", "W02", "W03", "W05", "W08", "W10", "W11", "W25",
))
UNSURE = f"SYNAPSE hasn't seen that rule hold in Houdini {BUILD} yet, so take it as a place to look."


def holds(ground: str) -> bool:
    return ground in (READ, MEANS) or ground in MEASURED
