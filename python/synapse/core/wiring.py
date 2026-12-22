"""Label-resolved node wiring against the probe-verified connectivity catalog.

Utility-flywheel cycle U.1 (``harness/notes/spec-U1-wiring-flywheel.md``).
Input indices drift in memory (the vellumsolver/rbdbulletsolver miswires);
input LABELS are the surface artists see and the probe records. This module
resolves a label to its live input index from the committed catalog and wires
through ``node.setInput`` — so the code names the *intent* and the catalog
supplies the index.

The catalog is the packaged copy of the U.1 probe output
(``python/synapse/cognitive/tools/data/connectivity_<major>.json`` — the scout
symbol-table pattern: per-major committed authority, blake2b-stamped,
byte-identical to ``harness/notes/verified_connectivity_<build>.json``).
Resolution is keyed on the RUNNING Houdini (U.1-H22 fold, the validator half of
W.3): ``connectivity_<build>.json`` for the exact build when it is packaged,
else ``connectivity_<major>.json``; standalone
(stock python / CI) -> the H21 default, preserving the test-world truth. A
missing per-major catalog FAILS LOUD — never a silent cross-major fallback,
because a wrong-major catalog is exactly the miswire class this module exists
to kill (H22 renamed the set-dressing LOPs and moved Cop/light's inputs).

The packaged file's build stamp must equal the running build: another point
release's index is never used. ``wire_by_label`` therefore asks the live node
for its own input labels first (the runtime is the truth on every build) and
reads the file only when the node cannot answer.

Fail-loud by design (``ScoutError``-style): an unknown type or label raises
``WiringError`` — never a silent index guess. Index fallback exists ONLY via
the explicit ``allow_index=True`` escape hatch.

Zero ``hou`` import at module scope — the node/source arguments are duck-typed
(live ``hou.Node`` in production, fakes in tests). The major resolver does a
guarded LOCAL ``hou`` import (the doctor.py pattern), so importing this module
stays pure Python.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

CATALOG_SCHEMA = "verified_connectivity/v2"

# Committed package authority — travels to CI / headless / hython where the
# harness notes may be absent. Per-major naming like h21_symbol_table.json;
# _PKG_CATALOG is the STANDALONE default (no hou -> the H21 test-world truth),
# the running-major file is resolved by _pkg_catalog_path().
_PKG_CATALOG = (Path(__file__).resolve().parents[1] / "cognitive" / "tools"
                / "data" / "connectivity_21.json")

_VERSION_COMPONENT = re.compile(r"^[0-9][0-9.]*$")

_CATALOG_CACHE: dict = {}


class WiringError(RuntimeError):
    """Raised on any unresolvable wiring request (unknown type, unknown label,
    missing/corrupt catalog). A plain exception ON PURPOSE — callers surface it;
    nothing here degrades to a guessed input index."""


def _strip_version(full_name: str) -> str:
    parts = full_name.split("::")
    if len(parts) > 1 and _VERSION_COMPONENT.match(parts[-1]):
        return "::".join(parts[:-1])
    return full_name


def _running_houdini_major() -> Optional[int]:
    """The RUNNING Houdini major via ``hou.applicationVersion()[0]`` — the
    scout/doctor ``h<major>_symbol_table.json`` selection pattern. Guarded
    LOCAL import: the module stays zero-``hou`` at import time; standalone
    (stock python / CI) returns ``None``. Anything non-int (test fakes,
    residency-leaked MagicMocks) reads as unknown — never a guessed major."""
    try:
        import hou  # local + guarded on purpose (doctor.py pattern)
        major = hou.applicationVersion()[0]
    except Exception:
        return None
    return major if isinstance(major, int) else None


def _running_houdini_version() -> Optional[str]:
    """The RUNNING Houdini build string via ``hou.applicationVersionString()``
    (e.g. ``"22.0.400"``) — the point-release identity the per-build knowledge
    catalogs are stamped with. Same posture as :func:`_running_houdini_major`:
    guarded LOCAL import, ``None`` standalone, and anything non-str (test
    fakes, residency-leaked MagicMocks) reads as unknown — never a guessed
    build, so a caller's stamp check skips instead of refusing on fiction."""
    try:
        import hou  # local + guarded on purpose (doctor.py pattern)
        version = hou.applicationVersionString()
    except Exception:
        logger.debug("running Houdini version unavailable", exc_info=True)
        return None
    return version if isinstance(version, str) and version.strip() else None


def running_build() -> Optional[str]:
    """The running point release (``"22.0.400"``): from ``hou``, else the
    ``HOUDINI_VERSION`` variable Houdini exports; ``None`` when neither says."""
    for value in (_running_houdini_version(), os.environ.get("HOUDINI_VERSION")):
        if value and re.fullmatch(r"\d+\.\d+\.\d+", value.strip()):
            return value.strip()
    return None


def _pkg_catalog_path() -> Path:
    """The exact build's file (``connectivity_<build>.json``) when packaged, else
    the per-major committed authority ``connectivity_<major>.json``; no major known (standalone/tests) -> the H21 default,
    preserving the test-world truth. NO existence check and NO cross-major
    fallback here — a wrong-major catalog is the miswire class itself, so a
    missing per-major file must fail in the loader, loudly."""
    major = _running_houdini_major()
    if major is None:
        return _PKG_CATALOG
    build = _running_houdini_version()
    if build and re.fullmatch(r"\d+\.\d+\.\d+", build):
        exact = _PKG_CATALOG.with_name(f"connectivity_{build}.json")
        if exact.is_file():
            return exact
    return _PKG_CATALOG.with_name(f"connectivity_{major}.json")


def load_connectivity_catalog(path: Optional[Path] = None, *,
                              strict: bool = True) -> Optional[dict]:
    """Load + integrity-check the packaged catalog. ``strict=True`` raises
    :class:`WiringError` on any problem (the wire-time posture: a mutation
    must not proceed on a missing/corrupt catalog); ``strict=False`` returns
    ``None`` (the validator posture: no catalog -> the additive check skips,
    the oracle-backed checks still run).

    ``path=None`` resolves the packaged catalog for the RUNNING Houdini major
    (see :func:`_pkg_catalog_path`); an explicit ``path`` is honored verbatim,
    untouched by major resolution."""
    fp = Path(path) if path is not None else _pkg_catalog_path()
    key = str(fp)

    def _stamp_gate(data: Optional[dict]):
        """Refuse a packaged file measured on another build. Not cached: the
        verdict belongs to the (file, running build) pair."""
        running = _running_houdini_version() if path is None else None
        if data is None or running is None or data.get("houdini_version") == running:
            return data
        if strict:
            raise WiringError(
                f"connectivity catalog was measured on Houdini "
                f"{data.get('houdini_version')} but this session runs {running}; "
                f"its input numbers are not used here. Run "
                f"host/introspect_connectivity.py on {running} ({fp})")
        return None

    if key in _CATALOG_CACHE:
        cached = _CATALOG_CACHE[key]
        if cached is None and strict:
            raise WiringError(f"connectivity catalog unusable at {fp}")
        return _stamp_gate(cached)

    def _fail(reason: str):
        _CATALOG_CACHE[key] = None
        if strict:
            raise WiringError(f"connectivity catalog {reason} ({fp})")
        return None

    if not fp.is_file():
        if path is None:
            major = _running_houdini_major()
            if major is not None:
                # Rule (d) of the U.1-H22 fold: name the expected per-major
                # file and NEVER silently fall back across majors.
                return _fail(
                    f"missing for running Houdini major {major} — probe the "
                    f"build (host/introspect_connectivity.py) and package it "
                    f"as {fp.name}; wiring never falls back across majors")
        return _fail("missing")
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        return _fail(f"unreadable/malformed: {e}")
    if data.get("schema") != CATALOG_SCHEMA:
        return _fail(f"has schema {data.get('schema')!r}, expected {CATALOG_SCHEMA!r}")
    digest = hashlib.blake2b(
        json.dumps(data.get("entries", {}), sort_keys=True,
                   ensure_ascii=False).encode("utf-8"),
        digest_size=16,
    ).hexdigest()
    if digest != data.get("blake2b"):
        return _fail("checksum mismatch (corrupt or hand-edited)")
    _CATALOG_CACHE[key] = data
    return _stamp_gate(data)


def resolve_catalog_entry(catalog: dict, category: str,
                          type_name: str) -> Optional[dict]:
    """The catalog entry for (category, type_name), accepting the spellings
    ``createNode`` accepts: exact full name, version-elided, or bare name.
    Ambiguous bare-name matches within a category return ``None`` (conservative
    — no check beats a wrong check)."""
    entries = catalog.get("entries", {})
    exact = entries.get(f"{category}/{type_name}")
    if exact is not None:
        return exact
    hits = []
    for entry in entries.values():
        if entry["category"] != category:
            continue
        base = _strip_version(entry["type_name"])
        if base == type_name or (
                "::" not in type_name and base.split("::")[-1] == type_name):
            hits.append(entry)
    return hits[0] if len(hits) == 1 else None


def resolve_input_index(catalog: dict, category: str, type_name: str,
                        label: str) -> int:
    """The input index carrying ``label`` (case-insensitive EXACT match) on
    (category, type_name). Raises :class:`WiringError` when the type is not in
    the catalog, carries no probed labels, or has no such label."""
    entry = resolve_catalog_entry(catalog, category, type_name)
    if entry is None:
        raise WiringError(
            f"node type '{category}/{type_name}' is not in the connectivity "
            f"catalog — probe it (host/introspect_connectivity.py) before "
            f"wiring by label")
    labels = entry.get("input_labels")
    if not labels:
        raise WiringError(
            f"'{category}/{type_name}' has no probed input labels "
            f"(instantiated={entry.get('instantiated')}) — wire_by_label "
            f"cannot resolve '{label}'")
    wanted = label.strip().lower()
    for i, have in enumerate(labels):
        if str(have).strip().lower() == wanted:
            return i
    raise WiringError(
        f"'{category}/{type_name}' has no input labeled '{label}' — probe-"
        f"verified labels are {labels}")


def _live_input_labels(node) -> Optional[list]:
    """The node's own input labels (``hou.Node.inputLabels()``), or ``None``
    when it cannot say. Only a non-empty sequence of strings counts."""
    try:
        labels = node.inputLabels()
    except Exception:  # noqa: BLE001 -- unreadable means "ask the measured file"
        logger.debug("live input labels unavailable", exc_info=True)
        return None
    if isinstance(labels, (list, tuple)) and labels and all(isinstance(x, str) for x in labels):
        return list(labels)
    return None


def _resolve_live(labels: list, category: str, type_name: str, label: str) -> int:
    wanted = label.strip().lower()
    hits = [i for i, have in enumerate(labels) if have.strip().lower() == wanted]
    if len(hits) == 1:
        return hits[0]
    problem = "more than one input" if hits else "no input"
    raise WiringError(f"'{category}/{type_name}' has {problem} labeled '{label}' "
                      f"in this Houdini build; its inputs are {labels}")


def wire_by_label(node, label: str, source, catalog: Optional[dict] = None, *,
                  source_output: int = 0, index: Optional[int] = None,
                  allow_index: bool = False) -> int:
    """Wire ``source`` into ``node``'s input named ``label``; returns the index.

    The index comes from the live node's own labels, or, when it cannot report
    them, from the connectivity catalog measured on this exact build; never from
    memory or another build. An explicitly passed ``catalog`` is used as given. Unknown type/label FAILS LOUD with :class:`WiringError`; the ONLY
    escape hatch is ``allow_index=True`` + an explicit ``index``, for types the
    probe cannot label — and that fallback is a recorded decision at the call
    site, not a silent default.
    """
    nt = node.type()
    type_name = nt.name()
    category = nt.category().name()
    try:
        live = _live_input_labels(node) if catalog is None else None
        if live is not None:
            resolved = _resolve_live(live, category, type_name, label)
        else:
            if catalog is None:
                catalog = load_connectivity_catalog(strict=True)
            resolved = resolve_input_index(catalog, category, type_name, label)
    except WiringError:
        if allow_index and index is not None:
            node.setInput(index, source, source_output)
            return index
        raise
    node.setInput(resolved, source, source_output)
    return resolved
