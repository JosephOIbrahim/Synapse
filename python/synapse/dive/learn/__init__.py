"""What does each slider really move, and can a small trained model preview the branch?

The fast thing made here is a PREVIEW for scrubbing. It can never reach a final by itself:
it sits behind its own switch, which gives the original unless the artist ticks a box, and
always gives the original without a Houdini window. Why it is only that: a model is shaped on
some slider settings, and something confined to a narrow part of a slider can fall between
them. ``fit.ALWAYS_TRUE`` is the sentence that stays true then.

What a panel calls, in order, and what it shows (main thread for everything that takes ``hou``):

============================== ===================================== ==========================
call                           show                                  changes
============================== ===================================== ==========================
``job.plan(hou, node,          ``plan["text"]`` and ``notes``;       nothing
sliders, "learn" | "xray")``   ask for a yes
``job.start(hou, plan,         nothing; then ``running.poll()``      a second Houdini
yes=True)``                    every second, ``running.stop()``
``poll()`` when not running    ``claim`` (preview) or ``report``     nothing
                               (x-ray), else ``message``
``network.build(hou,           ``claim``; ``node`` is the switch     one undo step
running.folder)`` after a yes
``check_here(hou, node)``      ``text`` when ``needs_yes``, then     cooks; a line on the
then ``yes=True``              ``text`` again with the result        switch's comment
``improve(hou, folder)``       ``text``; after ``yes=True`` poll     a second Houdini
then ``yes=True``              ``answer["job"]`` like ``start``
``save_as_onnx(folder, path)`` the path written                      one file
============================== ===================================== ==========================

Off unless ``SYNAPSE_LEARN=1``: none of this has run in Houdini yet.
"""
from __future__ import annotations

import os

SWITCH = "SYNAPSE_LEARN"


def enabled() -> bool:
    return os.environ.get(SWITCH, "").strip() == "1"


def check_here(hou, folder_or_node, yes: bool = False) -> dict:
    """Is the preview right at the sliders as they are now? See :func:`check.check_here`."""
    from . import check
    return check.check_here(hou, folder_or_node, yes)


def improve(hou, folder: str, yes: bool = False, **start) -> dict:
    """Measure around the settings that were off and fit again. See :func:`check.improve`."""
    from . import check
    return check.improve(hou, folder, yes, **start)


def save_as_onnx(folder: str, path: str) -> str:
    """"Save as ONNX": the job's model as one file for other tools. Input ``controls`` (the
    sliders, in their own units), output ``offset`` (points x 3, to add to the shape in
    ``rest.bgeo.sc`` of the same folder). It is the same preview, with the same limits."""
    from . import fit, onnx_out
    model = fit.Model.load(os.path.join(folder, "model.npz"))
    onnx_out.export(model, path)
    return path
