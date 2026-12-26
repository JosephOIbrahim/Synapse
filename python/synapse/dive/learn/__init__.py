"""What does each slider really move, and can a small trained model stand in for the branch?

Off unless ``SYNAPSE_LEARN=1``: none of this has run in Houdini yet.
"""
from __future__ import annotations

import os

SWITCH = "SYNAPSE_LEARN"


def enabled() -> bool:
    return os.environ.get(SWITCH, "").strip() == "1"
