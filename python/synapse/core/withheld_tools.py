"""Tools this version does not offer, and what SYNAPSE says when one is asked for anyway.

Measured in Houdini 22.0.508: a pause cancels the work items that are cooking, a paused cook
can't be resumed (PDG's graph context has no call for it), and the frame sequence tool makes a
network without starting its cook. The multi-shot tool counts its work the same way. The four stay defined (PENDING_TOOL_DEFS) but are in no tool
list, and every command route answers with the line below. Imports no Houdini.
"""
from .errors import SynapseUserError

WITHHELD = {
    "tops_pause_cook": (
        "This version of SYNAPSE can't pause a TOP cook: in Houdini 22 a pause cancels the work that "
        "is running. Nothing was changed. To stop the cook, cancel it; to go on later, cook the "
        "network again."),
    "tops_resume_cook": (
        "This version of SYNAPSE can't resume a TOP cook. Nothing was changed. Cook the TOP network "
        "again in Houdini instead."),
    "tops_render_sequence": (
        "This version of SYNAPSE can't set up a frame range in TOPs with this tool. Nothing was "
        "changed. Use the panel's Render window, which takes a frame range."),
    "tops_multi_shot": (
        "This version of SYNAPSE can't render several shots through TOPs from one request. Nothing was "
        "changed. Render each shot from the panel's Render window."),
}


def refusal(command: str):
    """A command handler that changes nothing and answers with the reason."""
    def refuse(_payload):
        raise SynapseUserError(WITHHELD[command])
    return refuse
