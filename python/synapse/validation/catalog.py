"""Runtime node-schema catalog lookup (W5-PARMGATE, target 2).

Cheap, exact, embedding-free lookups over the build-keyed schema catalog that
W5-CATALOG dumps from the live Houdini build into ``rag/catalog/<build>/``.
Each ``<Category>.json`` (``Cop.json``, ``Dop.json``, ``Chop.json``,
``Vop.json``, ``Sop.json`` ...) carries ``types[<node_type>]["parms"]`` where
every parm has a ``name``. This module turns that data into two lookups the
Parm Gate needs:

    catalog.parms(category, node_type)     -> frozenset[str] | None
    catalog.signature(category, node_type) -> list[dict]      | None

Both are pure dict indexing over a lazily-loaded, per-category-cached JSON
file -- no embedding round-trips, no ``hou``. Category names map 1:1 to file
names via ``hou.NodeType.category().name()`` (``Cop`` -> ``Cop.json``), which
is exactly how the catalog was keyed.

Degrade-safe by construction: a missing catalog root, a missing category file,
a malformed file, or an absent node type each returns ``None`` rather than
raising. ``None`` means "no authority" -- the gate then degrades to a permissive
safe-set instead of a false rejection. This is what lets the gate ship on a
branch whose tree does not yet contain the (2.5M-line) catalog data: the data
arrives when W5-CATALOG merges; until then every lookup is honestly ``None``.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional


# The pick when the running build is unknown or has no catalog of its own. Such a
# catalog can still answer "what was this called"; the gate never rejects on it.
DEFAULT_BUILD = "h22.0.400"

# Env overrides (both optional):
#   SYNAPSE_PARM_CATALOG_ROOT  -> a build dir (.../rag/catalog/h22.0.400) OR its
#                                 parent (.../rag/catalog); either is accepted.
#   SYNAPSE_PARM_CATALOG_BUILD -> pick this build subdir under rag/catalog.
_ENV_ROOT = "SYNAPSE_PARM_CATALOG_ROOT"
_ENV_BUILD = "SYNAPSE_PARM_CATALOG_BUILD"


def _repo_rag_catalog() -> Optional[Path]:
    """``<repo>/rag/catalog`` located from this file, or ``None`` if absent.

    catalog.py lives at ``<repo>/python/synapse/validation/catalog.py`` so the
    repo root is ``parents[3]``. On a branch that has not merged W5-CATALOG this
    directory simply will not exist -- the caller degrades to ``None``.
    """
    try:
        root = Path(__file__).resolve().parents[3] / "rag" / "catalog"
    except Exception:  # noqa: BLE001 -- discovery is best-effort
        return None
    return root if root.is_dir() else None


def running_build() -> Optional[str]:
    """The running Houdini point release, or ``None`` (stock Python)."""
    from ..core.wiring import running_build as probe  # one shared probe
    return probe()


def _resolve_build_dir(rag_catalog: Path) -> Optional[Path]:
    """Choose the build subdir under a ``rag/catalog`` directory.

    Preference order: ``$SYNAPSE_PARM_CATALOG_BUILD`` -> the running build ->
    ``DEFAULT_BUILD`` ->
    the lexically-greatest ``h*`` subdir present. Returns ``None`` if nothing
    usable is there.
    """
    env_build = os.environ.get(_ENV_BUILD)
    if env_build:
        cand = rag_catalog / env_build
        return cand if cand.is_dir() else None
    running = running_build()
    for name in ("h%s" % running if running else None, DEFAULT_BUILD):
        if name and (rag_catalog / name).is_dir():
            return rag_catalog / name
    subs = sorted((p for p in rag_catalog.iterdir()
                   if p.is_dir() and p.name.startswith("h")),
                  key=lambda p: p.name)
    return subs[-1] if subs else None


def _default_root() -> Optional[Path]:
    """The build dir the default catalog reads (``.../rag/catalog/<build>``).

    Honors ``$SYNAPSE_PARM_CATALOG_ROOT`` first (accepting either a build dir or
    its parent), then falls back to in-repo discovery. ``None`` when no catalog
    data is reachable -- the honest "no authority" state.
    """
    env_root = os.environ.get(_ENV_ROOT)
    if env_root:
        p = Path(env_root)
        if not p.is_dir():
            return None
        # A build dir has category files directly; a parent has build subdirs.
        if (p / "Cop.json").is_file() or any(
                p.glob("*.json")):
            # If it also has build subdirs and no top-level category files,
            # treat it as a parent below; otherwise it's a build dir.
            if (p / "_manifest.json").is_file() or (p / "Cop.json").is_file():
                return p
        resolved = _resolve_build_dir(p)
        if resolved is not None:
            return resolved
        return p if p.is_dir() else None
    rag_catalog = _repo_rag_catalog()
    if rag_catalog is None:
        return None
    return _resolve_build_dir(rag_catalog)


@lru_cache(maxsize=64)
def _load_build(root_str: str) -> Optional[str]:
    """The build a catalog dir was dumped on: its manifest, else its name."""
    root = Path(root_str)
    try:
        build = json.loads((root / "_manifest.json").read_text(encoding="utf-8")).get("build")
        if isinstance(build, str) and build:
            return build
    except (OSError, ValueError, AttributeError):
        pass
    match = re.fullmatch(r"h(\d+\.\d+\.\d+)", root.name)
    return match.group(1) if match else None


@lru_cache(maxsize=64)
def _load_types(root_str: str, category: str) -> Optional[Dict[str, dict]]:
    """``types`` map for one category file, cached per (root, category).

    Returns ``None`` for a missing/malformed file or one without a ``types``
    object. Never raises.
    """
    try:
        path = Path(root_str) / f"{category}.json"
        if not path.is_file():
            return None
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    types = data.get("types") if isinstance(data, dict) else None
    return types if isinstance(types, dict) else None


class Catalog:
    """Exact node-schema lookups rooted at one build dir (or ``None``).

    A ``root`` of ``None`` (no catalog data) makes every lookup return ``None``,
    which the gate reads as "no authority -> permissive". Construct with an
    explicit ``root`` in tests to gate against a fixture catalog.
    """

    def __init__(self, root: Optional[os.PathLike | str] = None):
        self._root = Path(root) if root is not None else None

    @property
    def root(self) -> Optional[Path]:
        return self._root

    @property
    def available(self) -> bool:
        return self._root is not None and self._root.is_dir()

    @property
    def build(self) -> Optional[str]:
        """The Houdini build this catalog was dumped on, if it says."""
        return _load_build(str(self._root)) if self.available else None

    def other_build(self) -> Optional[str]:
        """This catalog's build when it is known to differ from the running one."""
        running = running_build()
        return self.build if running and self.build and self.build != running else None

    def _types(self, category: str) -> Optional[Dict[str, dict]]:
        if not self.available or not category:
            return None
        return _load_types(str(self._root), category)

    def signature(self, category: str, node_type: str) -> Optional[List[dict]]:
        """Full parm-schema list for a type, or ``None`` if uncatalogued.

        Each element is the raw catalog parm dict (``name``, ``type``,
        ``data_type``, ``default``, ``folder`` ...). ``None`` means the
        (category, node_type) pair is not in the catalog -- distinct from an
        empty list, which would mean a real type with zero parms.
        """
        types = self._types(category)
        if types is None:
            return None
        entry = types.get(node_type)
        if not isinstance(entry, dict):
            return None
        parms = entry.get("parms")
        return parms if isinstance(parms, list) else None

    def parms(self, category: str, node_type: str) -> Optional[FrozenSet[str]]:
        """Valid parm names for a type, or ``None`` if uncatalogued.

        The gate's authority: a name absent from this set (when the set exists)
        is a hallucinated parm. Folder/separator/label controls are included --
        the gate catches invented names, it does not police settability.
        """
        sig = self.signature(category, node_type)
        if sig is None:
            return None
        names = [p.get("name") for p in sig if isinstance(p, dict)]
        return frozenset(n for n in names if isinstance(n, str) and n)

    def has_type(self, category: str, node_type: str) -> bool:
        """True iff this (category, node_type) has a catalog signature."""
        return self.parms(category, node_type) is not None


# ── Module-level default catalog (repo-discovered, env-overridable) ─────────
_DEFAULT: Optional[Catalog] = None


def default_catalog() -> Catalog:
    """Process-wide default catalog for the running build (repo/env).

    The directory is re-resolved each call (a few stats), the files are cached.
    """
    global _DEFAULT
    root = _default_root()
    if _DEFAULT is None or _DEFAULT.root != root:
        _DEFAULT = Catalog(root)
    return _DEFAULT


def reset_default() -> None:
    """Drop the cached default catalog and the per-file cache (test hook)."""
    global _DEFAULT
    _DEFAULT = None
    _load_types.cache_clear()
    _load_build.cache_clear()


def parms(category: str, node_type: str) -> Optional[FrozenSet[str]]:
    """Valid parm names via the default catalog (``None`` if uncatalogued)."""
    return default_catalog().parms(category, node_type)


def signature(category: str, node_type: str) -> Optional[List[dict]]:
    """Full parm signature via the default catalog (``None`` if uncatalogued)."""
    return default_catalog().signature(category, node_type)
