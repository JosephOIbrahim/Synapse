"""The things nobody has measured in Houdini yet, each as a switch with every setting.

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
    merge_first_strongest: bool = True      # Merge LOP: the first input wins a clash
    active_layer_accumulates: bool = False  # activeLayer() also holds the edits of nodes above
    indirect_input_node: str = "outer"      # a wire from a subnet input: inputNode() is "outer"/"none"
    dependents_include_wires: bool = False  # dependents() also lists wired outputs
    error_geometry: str = "none"            # geometry() of a failed node: "none" or "raise"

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
    worlds += [replace(base, merge_first_strongest=False),
               replace(base, active_layer_accumulates=True),
               replace(base, indirect_input_node="none"),
               replace(base, dependents_include_wires=True),
               replace(base, error_geometry="raise")]
    return tuple(worlds)


WORLDS = _matrix()
