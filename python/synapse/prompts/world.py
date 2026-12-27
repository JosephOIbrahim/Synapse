"""The facts a prompt is read against. Filled by the panel, or by a test."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from synapse.scene_recipes.names import Known


@dataclass(frozen=True)
class World:
    """``things`` is every named prim and node. None of the rest is ever guessed:
    an empty tuple means there is none, and ``read`` False means nobody looked."""
    things: tuple[Known, ...] = ()
    network: str = "/stage"
    selection: tuple[str, ...] = ()
    cameras: tuple[str, ...] = ()               # camera prims
    lights: tuple[str, ...] = ()                # light prims
    bound: Mapping[str, str] = field(default_factory=dict)       # prim -> material it has
    render_settings: bool = False
    caches: tuple[str, ...] = ()                # file cache nodes
    running: tuple[str, ...] = ()               # the ones writing now
    faults: Mapping[str, str] = field(default_factory=dict)      # texture node -> what is wrong
    read: bool = True
    recipes: bool = True                        # the setups are switched on
    saved: Mapping[str, tuple[str, int]] = field(default_factory=dict)     # saved network -> (id, newest version)
    models: Mapping[str, tuple[str, str]] = field(default_factory=dict)    # name shown -> (provider, id)
    cache_news: bool = False                    # one is writing, or ended and nobody was told
    #: Selected nodes that have the setting a "why" line names, and those called what it names.
    holds: tuple[str, ...] = ()
    called: tuple[str, ...] = ()
    #: Some insides of locked or unloaded assets are not in ``things``. The rest is all there.
    unlisted: bool = False
    #: Per node the line could mean: its settings by name and label, spelled without spaces, and the
    #: attributes and groups its geometry holds. Read only for a line that may ask about them.
    panes: Mapping[str, frozenset] = field(default_factory=dict)
    carries: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: False: ``network`` is a stand-by, not where the artist is looking.
    network_known: bool = True
    cloths: tuple[str, ...] = ()                # objects that hold a cloth SYNAPSE built
    local_model: bool = True            # the chat model runs on this machine; a simulation without a setup isn't left to it
    smokes: Mapping[str, str] = field(default_factory=dict)     # the same for smoke -> the object it comes from, or ""
    fires: Mapping[str, str] = field(default_factory=dict)      # and for fire

    @property
    def on_stage(self) -> bool:
        return self.network == "/stage" or self.network.startswith("/stage/")
