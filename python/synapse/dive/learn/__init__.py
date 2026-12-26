"""What does each slider really move, and can a small trained model stand in for the branch?

The way through, from the artist's session:

* ``job.plan(hou, node, sliders, mode)``  says what it would take. Reads only.
* ``job.start(hou, plan, yes=True)``      measures in a second Houdini; ``poll``/``stop`` it.
* ``network.build(hou, job.folder)``      after a second yes, adds the fast copy.
* ``network.status(hou, fast_copy)``      has the original changed since?

``mode`` is ``"xray"`` (what does each slider move) or ``"learn"`` (also try a fast copy).
Off unless ``SYNAPSE_LEARN=1``: none of this has run in Houdini yet.
"""
from __future__ import annotations

import os

SWITCH = "SYNAPSE_LEARN"


def enabled() -> bool:
    return os.environ.get(SWITCH, "").strip() == "1"
