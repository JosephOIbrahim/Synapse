"""What an engine must not bet on, each as a switch with every setting. The defaults are what Houdini 22.0.508
answered on 2026-12-26 without a window; the other settings stay for what a window or another build may do.

An engine that is right only in one of these worlds is betting on a guess. See ASSUMPTIONS.md.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import itertools


@dataclass(frozen=True)
class World:
    # "shared": a node that passes data through keeps its data id (what Houdini is thought to do).
    # "fresh": every cook hands out new data ids, so equal ids never happen across nodes.
    # "stale": ids are kept even when the values changed. Hostile. No engine can be right here by
    # ids alone, so it is not in WORLDS.
    data_ids: str = "shared"
    stage_rewinds: bool = True              # asking an upstream LOP for stage() moves the one in hand
    upstream_recooks: bool = False          # geometry() on a clean upstream node cooks it again
    time_dependent_needs_cook: bool = False  # needsToCook() is always True for time-dependent nodes
    merge_first_strongest: bool = False     # Merge LOP: the first input wins a clash
    # LOPs in a row edit one layer, with one identifier: activeLayer() holds the edits of nodes above too
    active_layer_accumulates: bool = True
    indirect_input_node: str = "outer"      # a wire from a subnet input: inputNode() is "outer"/"none"
    dependents_include_wires: bool = False  # dependents() also lists wired outputs
    error_geometry: str = "none"            # geometry() of a failed node: "none" or "raise"
    failed_needs_cook: bool = True          # a node that failed to cook still says needsToCook()
    manual_needs_cook: bool = True          # in Manual update mode needsToCook() stays True after a cook
    set_adds_key: bool = True               # parm.set() on an animated setting sets a key on this frame
    library_always_dirty: bool = True       # a Material Library says needsToCook() when it is cooked too
    script_lists_prims: bool = False        # lastModifiedPrims() of a Python LOP

    @property
    def name(self) -> str:
        base = World()
        parts = [f"{k}={v}" for k, v in self.__dict__.items() if v != getattr(base, k)]
        return ",".join(parts) or "default"


def _matrix():
    four = itertools.product(("shared", "fresh"), (True, False), (False, True), (False, True))
    worlds = [World(data_ids=a, stage_rewinds=b, upstream_recooks=c, time_dependent_needs_cook=d)
              for a, b, c, d in four]
    base = World()
    worlds += [replace(base, merge_first_strongest=True),
               replace(base, active_layer_accumulates=False),
               replace(base, active_layer_accumulates=False, stage_rewinds=False),
               replace(base, indirect_input_node="none"),
               replace(base, dependents_include_wires=True),
               replace(base, error_geometry="raise"),
               replace(base, failed_needs_cook=False, manual_needs_cook=False),
               replace(base, set_adds_key=False, script_lists_prims=True, library_always_dirty=False)]
    return tuple(worlds)


WORLDS = _matrix()
