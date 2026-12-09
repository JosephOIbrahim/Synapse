"""Deterministic repair of near-miss parm names (seat accuracy, 2026-12-08).

The seat model guesses parm names with a doubled or glued prefix, a space for an
underscore, or the OBJ spelling of a LOP parm: ``lightlight_type``,
``lightintensity``, ``light intensity``, ``focal``, or the USD attribute
name (``inputs:intensity``) of a parm the node holds encoded. In the 2026-12-08 base runs
36 of 131 values set named a parm the node does not have.

``resolve`` maps such a name to a real parm, and only when all of these hold:

- the name as given does NOT exist on the node (callers only ask after
  ``node.parm(name)`` and the USD alias lookup both came back empty), so a real
  parm is never renamed;
- the rewrite DOES exist on the node (the caller's ``exists`` predicate);
- when the rewrite is a menu parm, the value is one of its tokens or a valid
  index (the caller's ``menu_tokens`` lookup). A guessed name carrying a
  guessed value would otherwise turn a harmless error into a wrong write.

There is no fuzzy matching. Callers report the rewrite in their result
(``parm_requested`` plus a note), so it is never silent.

Pure: no Houdini import; the caller passes the predicates.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

# Spellings a model writes for a parm under another name. Each target is still
# checked on the node before use, and a target the USD alias table knows is
# also tried as its encoded parm ('intensity' -> 'xn__inputsintensity_i0a').
_RENAMES: Dict[str, Tuple[str, ...]] = {
    "focal": ("focalLength",),       # OBJ camera spelling of the LOP camera parm
    # Other renderers' names for a light's brightness (2026-12-08 A/B, task 7:
    # 'lightenergymultiplier'). Intensity, never exposure: exposure is a stop
    # scale, a guessed multiplier written there would be a wrong write.
    "energy": ("intensity", "light_intensity"),
    "energymultiplier": ("intensity", "light_intensity"),
    "intensitymultiplier": ("intensity", "light_intensity"),
}

_SEPARATORS = re.compile(r"[_\-\s]+")
_DOUBLED = re.compile(r"^(light)(?:[_\-\s]*light)+(?=[_\-\s]*[a-z])", re.IGNORECASE)
# One channel of a light's color, folded: 'lightcolorr', 'colorg', 'colourblue'
# (2026-12-08 A/B, task 7: 'lightcolorr', 'light_colorr').
_COMPONENT = re.compile(r"^(?:light)?colou?r(r|g|b|red|green|blue)$")
_CHANNEL = {"r": 0, "red": 0, "g": 1, "green": 1, "b": 2, "blue": 2}


def _component(flat: str, aliases: Dict[str, str]) -> List[str]:
    """The parm names one channel of the light's color may have on a node, for
    a folded name like 'lightcolorr'; [] when it is not such a name. A color
    tuple's channels are named by the tuple plus 'r'/'g'/'b', or '1'/'2'/'3'
    (Houdini's Base1 naming; there is no zero-based scheme)."""
    m = _COMPONENT.match(flat)
    if not m:
        return []
    i = _CHANNEL[m.group(1)]
    out: List[str] = []
    for base in (aliases.get("color"), "light_color", "color"):
        if base:
            out += [base + "rgb"[i], base + str(i + 1)]
    return out


# Parms a dropped 'light' prefix or 'light:'/'inputs:' namespace must never
# land on: an OBJ node's transform and display parms (and the one- and
# two-letter names, refused by length). A light has none of these as inputs.
_NOT_FROM_A_PREFIX = frozenset({
    "scale", "shear", "twist", "pivot", "pos", "lookat", "lookup", "display",
    "xord", "rord", "pre_xform", "keeppos", "childcomp", "constraints_on",
    "pathobj", "roll", "pathorient", "uparmtype", "constraints_path", "tdisplay",
})


_NOT_FROM_A_PREFIX_FLAT = frozenset(n.replace("_", "") for n in _NOT_FROM_A_PREFIX)


def _stripped_ok(rest: str) -> bool:
    flat = _SEPARATORS.sub("", rest.lower())
    return len(flat) >= 3 and flat not in _NOT_FROM_A_PREFIX_FLAT


def _forms(name: str, aliases: Dict[str, str]) -> List[str]:
    """Every rewrite to try for ``name``, in order, without ``name`` itself."""
    given = (name or "").strip()
    if not given:
        return []
    out: List[str] = []

    def add(candidate: Optional[str]) -> None:
        if candidate and candidate != given and candidate not in out:
            out.append(candidate)

    undoubled = _DOUBLED.sub(r"\1", given)  # lightlight_type -> light_type
    stems = [given, undoubled]
    # A light input's USD attribute name ('inputs:intensity',
    # 'light:inputs:intensity'): the name after a leading 'light:' and
    # 'inputs:', which the alias table and the node know. Only those two
    # namespaces are dropped, and only when one plain name is left: a nested
    # name ('inputs:shadow:color') or another namespace ('primvars:color')
    # keeps its meaning, so it is never cut down to a parm it does not name.
    if ":" in given:
        bare = given.strip()
        for ns in ("light:", "inputs:"):
            if bare.lower().startswith(ns):
                bare = bare[len(ns):]
        bare = bare.strip()
        # As for the glued prefix below: 'inputs:tx' or 'inputs:scale' must
        # not reach an OBJ transform (_stripped_ok).
        if bare != given and ":" not in bare and _stripped_ok(bare):
            stems += [bare, _DOUBLED.sub(r"\1", bare)]
    flat_aliases = {_SEPARATORS.sub("", k.lower()): v for k, v in aliases.items()}

    def renamed(form: str) -> None:
        for target in _RENAMES.get(form, ()):
            add(target)
            add(aliases.get(target))

    for stem in stems:
        low = stem.lower()
        snake = _SEPARATORS.sub("_", low)
        flat = _SEPARATORS.sub("", low)
        for form in (stem, snake, flat):
            add(form)
            renamed(form)
            add(aliases.get(form))
        add(flat_aliases.get(flat))
        for channel in _component(flat, aliases):
            add(channel)
        # 'light_type' / 'lighttype' -> the parm after a leading 'light'
        # The rest must not be a transform or display parm: 'lights' -> 's'
        # or 'lightscale' -> 'scale' would write the node, not the light.
        rest = flat[len("light"):] if flat.startswith("light") else ""
        if rest and _stripped_ok(rest):
            add(rest)
            renamed(rest)
            add(aliases.get(rest))
            add("light" + rest)
    return out


def _value_ok(value: Any, tokens: Sequence[str]) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return 0 <= value < len(tokens)
    return str(value) in tokens


def resolve(name: str, exists: Callable[[str], bool],
            aliases: Optional[Dict[str, str]] = None,
            menu_tokens: Optional[Callable[[str], Optional[Sequence[str]]]] = None,
            value: Any = None, check_value: bool = False) -> Optional[str]:
    """The first rewrite of ``name`` that ``exists`` on the node, or None.

    Call only after ``name`` itself (and its USD alias) was not found. With
    ``check_value`` (a write), a rewrite that lands on a menu parm is refused
    unless ``value`` is one of its tokens or an index. A predicate that raises
    counts as "does not exist" for that candidate.
    """
    for candidate in _forms(name, aliases or {}):
        try:
            if not exists(candidate):
                continue
        except (RuntimeError, TypeError, ValueError, AttributeError, LookupError):
            continue
        if check_value and menu_tokens is not None:
            try:
                tokens = menu_tokens(candidate)
            except (RuntimeError, TypeError, ValueError, AttributeError, LookupError):
                return None  # cannot read the menu: do not write a guess
            if tokens and not _value_ok(value, tokens):
                return None
        return candidate
    return None


_ENCODED = re.compile(r"^xn__(.+?)_[a-z0-9]{2,4}$", re.IGNORECASE)


def _key(name: str) -> str:
    """A parm name folded for comparison: lower case, no separators, and a
    punycode-encoded USD parm ('xn__inputsintensity_i0a') read as its plain
    attribute ('inputsintensity')."""
    low = (name or "").strip().lower()
    m = _ENCODED.match(low)
    if m:
        low = m.group(1)
    return _SEPARATORS.sub("", low.replace(":", ""))


def similar(name: str, names: Sequence[str], aliases: Optional[Dict[str, str]] = None,
            limit: int = 8) -> List[str]:
    """The node's parm names most like ``name``, best first, for a not-found
    hint. Uses the same rewrites as ``resolve`` and the alias table, then
    folded-name containment, then spelling. A name shorter than 3 letters is
    never offered on a mere substring ('ty' inside 'intensity')."""
    import difflib

    aliases = aliases or {}
    pool = list(dict.fromkeys(n for n in names if n))
    if not pool:
        return []
    forms = _forms(name, aliases)
    needles = {k for k in (_key(f) for f in [name] + forms) if k}
    if not needles:
        return []
    # An encoded parm is also known by the plain names the alias table maps
    # to it ('intensity' for 'xn__inputsintensity_i0a').
    known: Dict[str, List[str]] = {}
    for alias, target in aliases.items():
        known.setdefault(target, []).append(_key(alias))
    scored = []
    for n in pool:
        keys = [k for k in [_key(n)] + known.get(n, []) if k]
        if not keys:
            continue
        best = max(difflib.SequenceMatcher(None, k, s).ratio() for k in keys for s in needles)
        if n in forms:
            rank = 0
        elif any(k in needles for k in keys):
            rank = 1
        elif any(len(k) >= 3 and len(s) >= 4 and (k.endswith(s) or s.endswith(k))
                 for k in keys for s in needles):
            rank = 2
        elif any(len(k) >= 3 and len(s) >= 4 and (s in k or k in s) for k in keys for s in needles):
            rank = 3
        elif max(len(k) for k in keys) >= 3 and best >= 0.75:
            rank = 4
        else:
            continue
        scored.append((rank, -best, n))
    scored.sort()
    return [n for _, _, n in scored[:limit]]


def by_shared_words(name: str, names: Sequence[str],
                    labels: Optional[Dict[str, str]] = None, limit: int = 5) -> List[str]:
    """Parm names that share a word stem with ``name``, best first: the
    fallback when ``similar`` finds nothing.

    5.105.6 seat run, 2026-12-09: get_parm 'pathtracing_samplecount' on a Karma
    Render Settings LOP got no suggestion at all, because no real name is
    spelled like it. The real one shares its words ('pathtrac', 'sample'):
    each word of the asked name (split on separators and case, 4 letters or
    more) scores the longest run of letters it shares with a parm's folded name
    or label, counted when that run is 5 letters or more."""
    import difflib

    words = [w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", name or "")]
    if len(words) <= 1:
        words = [w for w in re.split(r"[^a-z0-9]+", (name or "").lower()) if w] or words
    words = [w for w in dict.fromkeys(words) if len(w) >= 4]
    if not words:
        return []
    scored = []
    for n in dict.fromkeys(x for x in names if x):
        targets = [_key(n)]
        label = (labels or {}).get(n)
        if label:
            targets.append(_key(label))
        score = 0
        for word in words:
            best = 0
            for target in targets:
                match = difflib.SequenceMatcher(None, word, target).find_longest_match(
                    0, len(word), 0, len(target))
                best = max(best, match.size)
            if best >= 5:
                score += best
        if score:
            scored.append((-score, len(n), n))
    scored.sort()
    return [n for _, _, n in scored[:limit]]


def resolution_note(given: str, resolved: str) -> str:
    """The sentence a result carries when a rewrite was used."""
    return "parm '%s' does not exist on this node; used '%s'" % (given, resolved)
