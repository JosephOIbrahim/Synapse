"""Compact node-type answers for a small context window.

The full ``knowledge_lookup`` node answer lists every parameter: 52 KB for
sopcreate and 82 KB for karmarendersettings. A local model with a 16,384-token
window that already carries about 9,000 tokens of prompt and tools cannot read
that. This module answers the same question in about 1,500 characters.

Given a node type and the artist's words ("root prim path", "xpu"), it returns
only the parameters those words match, each with its label, internal name, parm
type, menu items and a one-line note. With no words, or no match, it returns a
names-only index under the same cap, and a hint to ask again with words.

Where each fact comes from:
  * names, labels, parm types, menu tokens and labels, and short help: the live
    node catalogue ``rag/catalog/<build>/<Category>.json``, dumped from the
    running build. It is the authority on names.
  * the longer doc notes: the H22 node corpus ``rag/corpus/h22_nodes.json``
    (help pages). Its ids are not trusted for names: they are missing for
    assignmaterial and stale for domelight::3.0. A note is joined to a parm by
    an id the catalogue also has, or else by a label that is unique on both sides.

A bare type name resolves the way ``createNode`` does: to the newest version
when versioned types exist (``domelight`` -> ``domelight::3.0``). The reply says
which version it describes and names the others.

The serialized reply is capped at COMPACT_CAP characters. This path never
returns the full parameter list.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .knowledge import SENTENCE_WORDS, is_a_sentence, plain_names

logger = logging.getLogger(__name__)

# The whole serialized reply (json.dumps of the returned dict) stays under this.
COMPACT_CAP = 1500
# A verified workflow recipe carries one build_graph payload the model copies
# whole; cut, it would be broken JSON. The three shipped recipes render at
# 1,598 to 1,835 characters, so they get this cap instead.
RECIPE_CAP = 2400

# Catalogue file (category) for each context id, and back.
_CTX_TO_CATEGORY = {
    "sop": "Sop", "lop": "Lop", "cop": "Cop", "cop2": "Cop2", "obj": "Object",
    "out": "Driver", "rop": "Driver", "top": "Top", "dop": "Dop", "vop": "Vop",
    "chop": "Chop", "shop": "Shop",
}
_CATEGORY_TO_CTX = {
    "Sop": "sop", "Lop": "lop", "Cop": "cop", "Cop2": "cop2", "Object": "obj",
    "Driver": "out", "Top": "top", "Dop": "dop", "Vop": "vop", "Chop": "chop",
    "Shop": "shop",
}
# Order a type found in several contexts is listed in: current contexts first.
_CATEGORY_ORDER = ("Lop", "Sop", "Cop", "Object", "Driver", "Top", "Dop",
                   "Vop", "Chop", "Cop2", "Shop")
# Artist words for a context ("solaris" -> lop).
_CONTEXT_WORDS = {
    "sop": "sop", "sops": "sop", "lop": "lop", "lops": "lop", "solaris": "lop",
    "cop": "cop", "cops": "cop", "copernicus": "cop", "cop2": "cop2",
    "obj": "obj", "object": "obj", "out": "out", "rop": "out", "rops": "out",
    "top": "top", "tops": "top", "dop": "dop", "dops": "dop", "vop": "vop",
    "vops": "vop", "chop": "chop", "chops": "chop", "shop": "shop",
}

# Words that say nothing about which parameter is meant.
_STOP = frozenset({
    "a", "an", "the", "of", "on", "in", "to", "for", "and", "or", "is", "are",
    "what", "which", "how", "do", "does", "can", "i", "it", "its", "my", "me",
    "set", "change", "use", "using", "with", "this", "that", "node", "nodes",
    "parm", "parms", "parameter", "parameters", "setting", "settings", "name",
    "names", "called", "where", "find", "about", "value", "control",
})

# Artist shorthand -> the word Houdini's labels use.
_SHORTHAND = {
    "prim": "primitive", "prims": "primitive", "xform": "transform",
    "geo": "geometry", "mat": "material", "mtl": "material", "attrib": "attribute",
    "attr": "attribute", "res": "resolution", "cam": "camera", "tex": "texture",
    "hdri": "texture", "spp": "samples", "env": "environment",
}

_TYPE_KEY_RE = re.compile(r'^  "([^"]+)": \{', re.MULTILINE)
_VERSION_RE = re.compile(r"^(.*)::(\d+(?:\.\d+)*)$")
_WORD_RE = re.compile(r"[a-z0-9]+")
# A LOP USD attribute's companion menu (set / block / none ...).
_CONTROL_RE = re.compile(r"_control(?:_[a-z0-9]+)?$")

# Process cache: catalogue root -> {type name -> [categories]}.
_TYPE_INDEX: Dict[str, Dict[str, List[str]]] = {}


def _stem(word: str) -> str:
    """A crude stem, enough for "samples" == "sample", "textures" == "texture"."""
    w = word.lower()
    for suf, rep in (("ies", "y"), ("ing", ""), ("es", ""), ("ed", ""), ("s", "")):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: len(w) - len(suf)] + rep
    return w


def _words(text: str) -> List[str]:
    return _WORD_RE.findall(str(text or "").lower())


def catalog_root(rag_root: Optional[Path], build: Optional[str]) -> Optional[Path]:
    """The running build's catalogue, else ``<rag>/catalog/h<build>`` (the
    corpus build), else the default validation catalogue root."""
    try:
        from ..validation.catalog import _resolve_build_dir, default_catalog, running_build
        if rag_root is not None:
            base = Path(rag_root) / "catalog"
            for name in (running_build(), build):
                if name and (base / ("h%s" % name)).is_dir():
                    return base / ("h%s" % name)
            if base.is_dir():
                found = _resolve_build_dir(base)
                if found is not None:
                    return found
        return default_catalog().root
    except Exception as exc:  # noqa: BLE001 - no catalogue is an honest "not found"
        logger.debug("compact lookup: no default catalogue: %s", exc)
        return None


def _builds(root: Optional[Path], corpus_build: str) -> Tuple[str, Optional[str]]:
    """(the build the names come from, the running build when it differs)."""
    try:
        from ..validation.catalog import Catalog, running_build
        source = Catalog(root).build or corpus_build
        running = running_build()
    except Exception as exc:  # noqa: BLE001 - the label is best-effort
        logger.debug("compact lookup: build unknown: %s", exc)
        return corpus_build, None
    return source, running if running and running != source else None


def _type_index(root: Path) -> Dict[str, List[str]]:
    """Every type name in the catalogue -> the categories that hold it.

    Read from the files' text (the type keys sit at a fixed indent), so finding
    a type's context does not load every category's parameters."""
    key = str(root)
    cached = _TYPE_INDEX.get(key)
    if cached is not None:
        return cached
    index: Dict[str, List[str]] = {}
    for category in _CATEGORY_ORDER:
        path = root / ("%s.json" % category)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for name in _TYPE_KEY_RE.findall(text):
            index.setdefault(name.lower(), []).append(category)
    _TYPE_INDEX[key] = index
    return index


def _signature(root: Path, category: str, ntype: str) -> Optional[List[dict]]:
    try:
        from ..validation.catalog import Catalog
    except ImportError as exc:
        logger.debug("compact lookup: catalogue reader unavailable: %s", exc)
        return None
    return Catalog(root).signature(category, ntype)


def _type_label(root: Path, category: str, ntype: str) -> str:
    try:
        from ..validation.catalog import _load_types
        entry = (_load_types(str(root), category) or {}).get(ntype) or {}
        return str(entry.get("label") or "")
    except (ImportError, AttributeError, TypeError) as exc:
        logger.debug("compact lookup: no label for %s/%s: %s", category, ntype, exc)
        return ""


def _versions(index: Dict[str, List[str]], base: str, category: str) -> List[str]:
    """``base`` and every ``base::<version>`` in ``category``, oldest first."""
    found = []
    for name, cats in index.items():
        if category not in cats:
            continue
        if name == base:
            found.append((( -1,), name))
        else:
            m = _VERSION_RE.match(name)
            if m and m.group(1) == base:
                found.append((tuple(int(x) for x in m.group(2).split(".")), name))
    return [n for _, n in sorted(found)]


def _resolve(index, token: str, ctx: Optional[str]):
    """(category, type, other_versions) for one token, a list of contexts when
    the token names a type in several, or None."""
    token = token.lower()
    m = _VERSION_RE.match(token)
    base = m.group(1) if m else token
    cats = set(index.get(token, []))
    for name, ncats in index.items():
        vm = _VERSION_RE.match(name)
        if vm and vm.group(1) == base:
            cats.update(ncats)
    if ctx:
        category = _CTX_TO_CATEGORY.get(ctx)
        cats = {category} if category in cats else set()
    if not cats:
        return None
    ordered = [c for c in _CATEGORY_ORDER if c in cats]
    if len(ordered) > 1:
        return [_CATEGORY_TO_CTX.get(c, c.lower()) for c in ordered]
    category = ordered[0]
    versions = _versions(index, base, category)
    if m and token in versions:
        chosen = token                       # an explicit version is honoured
    else:
        chosen = versions[-1] if versions else token   # createNode: newest
    others = [v for v in versions if v != chosen]
    return category, chosen, others


def _note(text: str, limit: int = 110) -> str:
    """The first sentence of a doc note, trimmed to ``limit`` characters."""
    t = " ".join(str(text or "").split())
    t = re.sub(r"Smallicon:\S+\s*", "", t)
    m = re.match(r"(.+?[.!?])(\s|$)", t)
    if m:
        t = m.group(1)
    if len(t) > limit:
        t = t[: limit - 3].rstrip() + "..."
    return t


def _corpus_docs(entry: Optional[dict], parms: List[dict]) -> Dict[str, str]:
    """Catalogue parm name -> the corpus entry's full doc text for it."""
    if not entry:
        return {}
    names = {p.get("name") for p in parms}
    label_count: Dict[str, int] = {}
    for p in parms:
        lab = str(p.get("label") or "").lower()
        label_count[lab] = label_count.get(lab, 0) + 1
    by_label = {str(p.get("label") or "").lower(): p.get("name") for p in parms}
    corpus_labels: Dict[str, int] = {}
    for cp in entry.get("parameters") or []:
        lab = str(cp.get("label") or "").lower()
        corpus_labels[lab] = corpus_labels.get(lab, 0) + 1
    notes: Dict[str, str] = {}
    for cp in entry.get("parameters") or []:
        desc = cp.get("description")
        if not desc:
            continue
        target = next((i for i in (cp.get("ids") or []) if i in names), None)
        lab = str(cp.get("label") or "").lower()
        if target is None and label_count.get(lab) == 1 and corpus_labels.get(lab) == 1:
            target = by_label.get(lab)
        if target and target not in notes:
            notes[target] = " ".join(str(desc).split())
    return notes


def _settable_name(name: str) -> str:
    """A multiparm template name (``matspecmethod#``) as the first instance."""
    return name.replace("#", "1")


#: Names Houdini gives a tab by itself. A list's count has a name of its own.
_TAB_NAME = re.compile(r"(?:folder|stdswitcher|sepparm)[\d_]*", re.I)

#: The catalogue doesn't tell a count from a tab with a name of its own ("custom_volume"),
#: so only one that says it counts, or starts above zero, is called a count.
_SAYS_COUNT = re.compile(r"\bnumber of\b|\bcount\b|^#|^(?:num|n_)|_?count$", re.I)


def _count_names(parms: List[dict]) -> Dict[str, str]:
    """``{"nummaterials": "primpattern#"}``: each parm that says how many numbered
    entries a node has, with one of them. The catalogue files these as folders,
    like tabs, so they were left out, and a model told the artist that ``nummaterials``
    doesn't exist. The entries sit in the folder that carries the count's label."""
    folders: Dict[str, List[str]] = {}
    for p in parms:
        name = str(p.get("name") or "")
        if p.get("type") == "Folder" and p.get("data_type") == "Int" and "#" not in name and (
                p.get("default") or _SAYS_COUNT.search(name) or _SAYS_COUNT.search(str(p.get("label") or ""))):
            folders.setdefault(str(p.get("label") or ""), []).append(name)
    toggles = {str(p.get("name") or ""): p.get("type") == "Toggle" for p in parms}
    out: Dict[str, str] = {}
    for p in parms:
        name = str(p.get("name") or "")
        if name.count("#") != 1 or p.get("type") in ("Folder", "FolderSet", "Separator", "Label"):
            continue
        # The innermost folder that isn't itself numbered.
        for label in reversed(p.get("folder") or []):
            named = folders.get(str(label))
            if named:
                if len(named) == 1 and not _TAB_NAME.fullmatch(named[0]):
                    held = out.setdefault(named[0], name)
                    if toggles.get(held) and not toggles.get(name):
                        out[named[0]] = name        # "enable#" says less than "primpattern#"
                break
    return out


def _visible_parms(parms: List[dict]) -> Tuple[List[dict], int]:
    """Parms worth naming: no folders, no USD ``_control`` companions whose
    value parm shares their label. Returns (parms, companions_skipped)."""
    value_labels = {}
    for p in parms:
        if not _CONTROL_RE.search(str(p.get("name") or "")):
            value_labels.setdefault(str(p.get("label") or ""), True)
    out, skipped = [], 0
    counts = _count_names(parms)
    for p in parms:
        ptype = str(p.get("type") or "")
        if p.get("name") in counts:
            out.append(dict(p, type="Count", counts=counts[p["name"]]))
            continue
        if ptype in ("Folder", "FolderSet", "Separator", "Label"):
            continue
        name = str(p.get("name") or "")
        if not name:
            continue
        if _CONTROL_RE.search(name) and str(p.get("label") or "") in value_labels:
            skipped += 1
            continue
        out.append(p)
    return out, skipped


# Notes for parms verified by hand on 2026-12-09, where the catalogue has no
# help and the corpus note's first sentence misses the point. Each is a
# paraphrase of the SideFX node page in the docs snapshot
# D:/Houdini_AI_Reference/upstream_sidefx/snapshot-2026-10-04/docs/nodes/lop/.
# They are shown, and searched, ahead of any other note for the parm.
CURATED_NOTES = {
    # sopcreate.md:105-106; the reference block (:73-:106) applies "only when
    # Load As Reference is on" (:74, :89).
    ("sopcreate", "primpath"):
        "Prim path the referenced geometry attaches to; used only in Load As "
        "Reference mode.",
    # sopcreate.md:31, :130-:133 (default /$OS, a root prim named after the node).
    ("sopcreate", "pathprefix"):
        "Root prim path for imported geometry that has no absolute path "
        "attribute; default /$OS.",
    # karmarendersettings.md:57-58.
    ("karmarendersettings", "samplesperpixel"):
        "Pixel samples when Engine Settings is CPU.",
    # karmarendersettings.md:63-64.
    ("karmarendersettings", "pathtracedsamples"):
        "Pixel samples when Engine Settings is XPU (path-traced convergence).",
    # assignmaterial.md:107-118.
    ("assignmaterial", "matspecmethod#"):
        "path: set Material Path to the material prim; vexpr or cvex compute it.",
}

# A match ranks by, in order: the artist's words as a phrase in the label;
# every word in the label; the words (two or more) as a phrase in the doc
# note; then how many words are in the label, fewer unmatched label words,
# how many are in the internal name or menu, how many in the doc text. Ties
# keep catalogue order. A word found only in the doc text still matches, last.
MAX_MATCHES = 8


def _stems_of(text) -> List[str]:
    return [_stem(w) for w in _words(text)]


def _rank(p: dict, stems: List[List[str]], doc: str):
    """A sort key (larger is better) for one parm, or None for no match. Each
    item of ``stems`` is one artist word: its stem plus any shorthand form."""
    label_seq = _stems_of(p.get("label"))
    label_set = set(label_seq)
    name = str(p.get("name") or "").lower()
    name_set = set(_stem(w) for w in re.split(r"[^a-z0-9]+", name) if w)
    for item in list(p.get("menu_tokens") or []) + list(p.get("menu_labels") or []):
        name_set.update(_stems_of(item))
    doc_set = set(_stems_of(doc))

    def in_label(forms):
        return any(f in label_set for f in forms)

    def in_name(forms):
        return any(f in name_set or (len(f) >= 3 and f in name) for f in forms)

    def in_doc(forms):
        return any(f in doc_set for f in forms)

    label_hits = sum(1 for f in stems if in_label(f))
    name_hits = sum(1 for f in stems if in_name(f))
    doc_hits = sum(1 for f in stems if in_doc(f))
    if not (label_hits or name_hits or doc_hits):
        return None
    n = len(stems)

    def phrase_in(seq):
        return any(all(seq[i + j] in stems[j] for j in range(n))
                   for i in range(len(seq) - n + 1))

    all_in_label = label_hits == n
    doc_phrase = n > 1 and phrase_in(_stems_of(doc))
    label_extra = len(label_seq) - label_hits
    return (phrase_in(label_seq), all_in_label, doc_phrase, label_hits,
            -label_extra, name_hits, doc_hits)


def _parm_line(p: dict, note: str, with_type: bool, with_note: bool,
               menu_items: int) -> str:
    name = str(p.get("name") or "")
    line = "%s -> %s" % (p.get("label") or "(no label)", _settable_name(name))
    if "#" in name:
        line += " (multiparm, 1 = first)"
    if p.get("counts"):
        line += " (how many there are; set it in the same call as its entries, %s)" % p["counts"]
    if with_type:
        line += " [%s]" % (p.get("type") or p.get("data_type") or "?")
    tokens = list(p.get("menu_tokens") or [])
    if tokens and menu_items:
        labels = list(p.get("menu_labels") or [])
        items = []
        for i, tok in enumerate(tokens[:menu_items]):
            lab = labels[i] if i < len(labels) else ""
            items.append("%s=%s" % (tok, lab) if lab and lab != tok else str(tok))
        more = "" if len(tokens) <= menu_items else ", +%d" % (len(tokens) - menu_items)
        line += " menu: %s%s" % (", ".join(items), more)
    if with_note and note:
        line += " - " + note
    return line


def _fit(header: List[str], lines: List[str], footer: List[str],
         total: int, unit: str) -> str:
    """Header + as many lines as fit + footer, under COMPACT_CAP once wrapped
    in the reply JSON. Says how many lines were left out."""
    def render(n):
        body = header + lines[:n]
        if n < total:
            body = body + ["+%d more %s; ask with narrower words." % (total - n, unit)]
        return "\n".join(body + footer)

    n = len(lines)
    while n > 0 and len(_wrap(render(n), True)) > COMPACT_CAP:
        n -= 1
    return render(n)


def _wrap(answer: str, found: bool) -> str:
    return json.dumps({"found": found, "compact": True, "answer": answer},
                      ensure_ascii=False)


def _reply(answer: str, found: bool, cap: int = COMPACT_CAP) -> Dict[str, Any]:
    if len(_wrap(answer, found)) > cap:
        # Last resort for text this module did not shape (prose, recipes).
        marker = "\n[cut to fit a small window]"
        lo, hi = 0, len(answer)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if len(_wrap(answer[:mid] + marker, found)) <= cap:
                lo = mid
            else:
                hi = mid - 1
        answer = answer[:lo] + marker
    return {"found": found, "compact": True, "answer": answer}


#: Labels Houdini gives an input or output nobody named. They say nothing.
_UNNAMED = re.compile(r"(?:sub-network )?(?:input|output) #?\d+|unused", re.I)
_LABEL_CAP = 48
_MOST_ENDS = 6


def _ends(labels: Any, most: Any) -> str:
    """``"0 = Geometry, 1 = Constraints"``, or "" unless at least two have a name of their own."""
    named = []
    for n, label in enumerate(labels or []):
        text = " ".join(str(label).strip().split("\n")[0].split())
        if text and not _UNNAMED.fullmatch(text):
            named.append((n, text if len(text) <= _LABEL_CAP else text[:_LABEL_CAP - 1].rstrip() + "\u2026"))
    if not isinstance(most, int) or most < 2 or len({text for _, text in named}) < 2:
        return ""
    left_out = len(named) - _MOST_ENDS
    return ", ".join("%d = %s" % end for end in named[:_MOST_ENDS]) + (", and %d more" % left_out if left_out > 0 else "")


def _wires_line(category: str, ntype: str, build: str) -> str:
    """Which input takes what, as read from a real node in ``build``, or "" when that was never read.

    The parameter list doesn't say it, and a model that guesses swaps a solver's constraints and colliders.
    Numbers count from 0, as ``target_input`` and ``setInput`` do. Another build's list is never used.
    """
    try:
        from ..core import wiring
        # The first build of a major has the major's number only: connectivity_22.json is 22.0.400.
        files = [wiring._PKG_CATALOG.with_name("connectivity_%s.json" % name) for name in (build, build.split(".")[0])]
        lists = [wiring.load_connectivity_catalog(path, strict=False) for path in files if path.is_file()]
    except (ImportError, OSError) as exc:
        logger.debug("compact lookup: no input names: %s", exc)
        return ""
    measured = next((m for m in lists if m and m.get("houdini_version") == build), None)
    if measured is None:
        return ""
    node = measured["entries"].get("%s/%s" % (category, ntype)) or {}
    inputs = _ends(node.get("input_labels"), node.get("max_inputs"))
    # Some DOPs report four outputs and name one, so a short list isn't trusted.
    names = node.get("output_labels") or []
    outputs = _ends(names, node.get("output_count")) if len(names) == node.get("output_count") else ""
    parts = ["Inputs: %s." % inputs] if inputs else []
    if outputs:
        parts.append("Outputs: the same." if outputs == inputs else "Outputs: %s." % outputs)
    return " ".join(parts)


def node_answer(root: Path, category: str, ntype: str, others: List[str],
                words: str, corpus_entry: Optional[dict], build: str,
                running: Optional[str] = None,
                notes_build: Optional[str] = None, lead_in: str = "") -> Dict[str, Any]:
    """The compact answer for one resolved node type, after ``lead_in``. ``build`` is where the names
    come from, ``notes_build`` where the explanations do."""
    parms = _signature(root, category, ntype) or []
    ctx = _CATEGORY_TO_CTX.get(category, category.lower())
    visible, companions = _visible_parms(parms)
    label = _type_label(root, category, ntype)
    basis = ("%s names; this is %s, check on the node" % (build, running)
             if running else "%s, verified names (catalogue)" % build)
    head = lead_in + "%s/%s%s, Houdini %s." % (ctx, ntype, (" (%s)" % label) if label else "", basis)
    header = [head]
    if others:
        header.append("Also: %s. A new node gets %s." % (", ".join(others), ntype))
    wires = _wires_line(category, ntype, build)
    if wires:
        header.append(wires)
    footer = []
    if companions:
        footer.append("A USD parm X also has X_control (set/none/block); "
                      "'set' authors X.")

    stems = [[_stem(w)] + ([_stem(_SHORTHAND[w])] if w in _SHORTHAND else [])
             for w in _words(words) if w not in _STOP]
    docs: Dict[str, str] = {}
    if stems:
        try:
            docs = _corpus_docs(corpus_entry, visible)
        except Exception as exc:  # noqa: BLE001 - notes are a bonus, never a failure
            logger.debug("compact lookup: corpus notes for %s skipped: %s", ntype, exc)
            docs = {}
    curated = {pname: text for (t, pname), text in CURATED_NOTES.items()
               if t == ntype}

    def doc_of(p):
        pname = p.get("name")
        return " ".join(x for x in (curated.get(pname), p.get("help"),
                                    docs.get(pname)) if x)

    scored = []
    if stems:
        for i, p in enumerate(visible):
            key = _rank(p, stems, doc_of(p))
            if key is not None:
                scored.append((key, -i, p))
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)

    if not scored:
        lines = ["%s -> %s" % (p.get("label") or "(no label)",
                               _settable_name(str(p.get("name"))))
                 for p in visible]
        lead = ("No parm matches '%s'. " % words) if stems else ""
        header.append("%sParameters (%d), label -> name:" % (lead, len(visible)))
        footer = footer + ["Ask again with parm=<the artist's words> for types, "
                           "menus and notes."]
        return _reply(_fit(header, lines, footer, len(lines), "parms"), True)

    notes = {}
    for p in visible:
        pname = p.get("name")
        text = curated.get(pname) or p.get("help") or docs.get(pname)
        if text:
            notes[pname] = curated.get(pname) or _note(text)
    if notes and notes_build and notes_build != build:
        footer.append("Explanations come from Houdini %s." % notes_build)
    total = len(scored)
    matched = [p for _, _, p in scored[:MAX_MATCHES]]
    header.append("Parms matching '%s', best first, label -> name [type]:" % words)
    more = (["+%d more matches; ask with narrower words." % (total - len(matched))]
            if total > len(matched) else [])

    # Richest form first; shed notes (lowest ranked first), then long menus,
    # then types, then lines.
    for noted, menu_items, with_type in ((MAX_MATCHES, 8, True), (3, 8, True),
                                         (0, 8, True), (0, 4, True), (0, 4, False)):
        lines = [_parm_line(p, notes.get(p.get("name"), ""), with_type,
                            i < noted, menu_items) for i, p in enumerate(matched)]
        text = "\n".join(header + lines + more + footer)
        if len(_wrap(text, True)) <= COMPACT_CAP:
            return _reply(text, True)
    return _reply(_fit(header, lines, footer, total, "matches"), True)


# Words an artist uses for a simulation. Several are node types as well (Fire, Smoke, Ocean are VOPs).
_SIM_WORDS = frozenset(
    "vellum cloth fabric grains balloon pyro smoke fire flame flames flip fluid water splash whitewater ocean "
    "waves rbd fracture debris mpm snow rope cable wire sim simulation".split())


def _asks_about_a_simulation(index_obj, tokens: List[str]) -> bool:
    """A plain question ("the fire makes no smoke") and not a node type with a few words after it.

    Without this, the first word that is also a node type wins, and the question gets the Fire VOP's
    parameters. A simulation node's own name (pyrosolver) keeps its parameter list.
    """
    plain = {t.strip("?!.,;:'\"") for t in tokens}
    if index_obj is None or not plain & _SIM_WORDS or len(index_obj._tokenize(" ".join(tokens))) < 3:
        return False
    return not any(t not in _SIM_WORDS and any(t.startswith(w) or t.endswith("solver") for w in _SIM_WORDS)
                   for t in plain)


#: These say "a node of this kind" also in the middle of a sentence. "On top of the table" and "out" don't.
_KIND_WORDS = frozenset(w for w in _CONTEXT_WORDS if w not in ("top", "out", "object", "shop", "chop")) | {"node", "nodes"}


def _has_a_page(index_obj, query: str) -> bool:
    try:
        found = index_obj.lookup(query) if index_obj is not None else None
    except Exception as exc:  # noqa: BLE001 - as the lookup below: no answer is not-found
        logger.debug("compact lookup: no page for %r: %s", query, exc)
        return False
    return any(str(source).startswith("semantic_index:") for source in getattr(found, "sources", None) or ())


#: Geometry nodes too, but an order that begins with one of these is about something else as often as not.
_ANY_ORDER = frozenset("add each cache color copy fill file name delete normal output switch time object".split())
#: Contexts whose nodes an artist places by hand. "Glass" and "pass" are only shader nodes.
_PLACED = frozenset({"Sop", "Lop", "Object", "Dop", "Cop"})


def _categories(index, word: str) -> set:
    return {c for name, cats in index.items() if name == word or name.startswith(word + "::") for c in cats}


def _a_page_fits_better(index_obj, tokens: List[str], at: int) -> bool:
    """Whether to answer a sentence from a page and not with the node that one of its ordinary words names.

    "Scatter points on a grid" is about the Scatter node, since nothing else in it leads to a page.
    """
    from .knowledge import an_artist_says
    rest = tokens if an_artist_says(tokens[at]) else tokens[:at] + ["the"] + tokens[at + 1:]        # still a sentence
    return _has_a_page(index_obj, " ".join(rest))


def _type_in_a_sentence(root: Path, index, tokens: List[str], ctx: Optional[str]):
    """(position of the node type that the sentence names, whether it is certain), or None.

    Certain: "the scatter node", an order that begins with a geometry node ("fuse the corners"), or a name
    nobody says otherwise, like sopcreate. A type whose name is an ordinary word, like fuse or glass, is a
    guess: the label it carries holds that same word. A guess has to be a node an artist places in a scene.
    """
    from .knowledge import an_artist_says
    guess = None
    for i, tok in enumerate(tokens):
        hit = None if tok in _STOP or tok in SENTENCE_WORDS or tok in _KIND_WORDS else _resolve(index, tok, ctx)
        if hit is None:
            continue
        if i + 1 < len(tokens) and tokens[i + 1] in _KIND_WORDS:
            return i, True
        category, name = hit[:2] if isinstance(hit, tuple) else _resolve(index, tok, hit[0])[:2]
        if tok not in _words(_type_label(root, category, name)):
            return i, True
        placed = _categories(index, tok)
        if i == 0 and "Sop" in placed and tok not in _ANY_ORDER and not an_artist_says(tok):
            return i, True
        if guess is None and placed & _PLACED:
            guess = i
    return None if guess is None else (guess, False)


def _look_answer(root: Path, build: str, query: str) -> str:
    """The settings that answer a request about light, camera, material or render, or "" when no row fits.

    A page about the subject seldom names the setting, and a model that isn't handed one makes a name up.
    """
    from .look_settings import is_asked, rows_for
    if not is_asked(query):
        return ""
    index, parts = _type_index(root), []
    for row in rows_for(query):
        lines = []
        for setting in row.settings.split(", "):
            node, name = setting.split(" ")
            ctx, base = node.split("/")
            category = _CTX_TO_CATEGORY[ctx]
            versions = _versions(index, base, category)
            ntype = versions[-1] if versions else base
            label = next((str(p.get("label") or "") for p in _signature(root, category, ntype) or () if p["name"] == name), None)
            if label is not None:
                lines.append("%s %s%s" % (node, name, " (%s)" % label.strip() if label.strip() else ""))
        if lines:
            parts.append("\n".join(lines) + "\n" + row.how)
    if not parts:
        return ""
    more = " Closest first." if len(parts) > 1 else ""
    return ("Settings that fit, Houdini %s, node then parameter.%s\n\n%s\n\nRead the scene first. If the light, camera or material is there already, change it, and don't add another. A Light Mixer, "
            "an Edit Properties or a reference further down may hold the value.\nA USD parameter X takes effect when X's control is \"set\"."
            % (build, more, "\n\n".join(parts)))


def compact_lookup(index_obj, query: str, context: Optional[str] = None,
                   words: Optional[str] = None) -> Dict[str, Any]:
    """The compact reply for ``knowledge_lookup``: a node type's matching parms,
    a names-only index, a short disambiguation, or the ordinary lookup's answer
    cut to the cap. ``index_obj`` is the KnowledgeIndex (for the corpus notes and
    the fallback lookup); it may be None."""
    query = str(query or "").strip()
    words = str(words or "").strip()
    if not query:
        return _reply("Give a node type, e.g. query='sopcreate', and the "
                      "artist's words in parm.", False)

    rag_root = getattr(index_obj, "_rag_root", None)
    build = str(getattr(index_obj, "_corpus_build", None) or "22.0.400")
    root = catalog_root(rag_root, build)
    notes_build = build
    build, running = _builds(root, build)

    if root is not None and root.is_dir():
        types = _type_index(root)
        query, kind = plain_names(query, lambda name: _resolve(types, name, None) is not None)
        context = kind or context
    ctx = None
    if context:
        c = str(context).lower().strip()
        ctx = _CONTEXT_WORDS.get(c, c)

    tokens = query.lower().split()
    resolved = None
    # A workflow recipe named in the artist's words ("karma blocker") is not a
    # node question, even when one word is also a type name.
    if len(tokens) > 1 and index_obj is not None and not words:
        try:
            from . import solaris_recipes as _recipes
            if _recipes.match(set(index_obj._tokenize(query.lower()))):
                tokens = []
        except Exception as exc:  # noqa: BLE001 - the recipe check is advisory
            logger.debug("compact lookup: recipe match skipped: %s", exc)
    if not words and ctx is None and root is not None and root.is_dir():
        fitting = _look_answer(root, build, query)
        if fitting:
            return _reply(fitting, True)
    if not words and ctx is None and _asks_about_a_simulation(index_obj, tokens):
        tokens = []
    rest: List[str] = []
    elsewhere, asked = "", query
    if root is not None and root.is_dir():
        index = _type_index(root)
        tokens = [t.strip("?!.,;:'\"") for t in tokens]
        sentence = not words and is_a_sentence(tokens)
        if ctx is None:
            named = {_CONTEXT_WORDS[t] for t in tokens if t in _CONTEXT_WORDS and (not sentence or t in _KIND_WORDS)}
            if len(named) == 1:
                ctx = next(iter(named))
        places = range(len(tokens))
        if sentence:
            found = _type_in_a_sentence(root, index, tokens, ctx)
            if found and not found[1] and _a_page_fits_better(index_obj, tokens, found[0]):
                found = None
            places = [found[0]] if found else []
        for i in places:
            tok = tokens[i]
            if tok in _CONTEXT_WORDS and tok not in index:
                continue
            hit = _resolve(index, tok, ctx)
            if sentence and isinstance(hit, list) and "sop" in hit:
                # Said in a sentence, "merge" is nearly always the geometry node. The others are named too.
                elsewhere = "Also a node type in: %s. " % ", ".join(c for c in hit if c != "sop")
                hit = _resolve(index, tok, "sop")
            if hit is not None:
                resolved, asked = hit, tok if sentence else query
                rest = [t for j, t in enumerate(tokens) if j != i]
                break

        if resolved is None and ctx is not None and len(tokens) == 1:
            # The type exists, in another context than the one asked about.
            resolved = _resolve(index, tokens[0].strip("?!.,;'\""), None)
            if resolved is not None:
                elsewhere = "Not a %s node. " % ctx

    if isinstance(resolved, list):
        return _reply("'%s' is a node type in: %s. Ask again with context=<one of "
                      "these>." % (asked, ", ".join(resolved)), True)

    if resolved is not None:
        category, ntype, others = resolved
        if not words:
            words = " ".join(t for t in rest if t not in _CONTEXT_WORDS)
        ctx_id = _CATEGORY_TO_CTX.get(category, category.lower())
        entry = None
        nodes = getattr(index_obj, "_h22_nodes", None) or {}
        entry = nodes.get((ctx_id, ntype))
        return node_answer(root, category, ntype, others, words, entry, build,
                           running, notes_build, elsewhere)

    # Not a node type in the catalogue: the ordinary lookup, cut to the cap.
    if index_obj is None:
        return _reply("No knowledge index is loaded; parameter names from "
                      "memory are unverified.", False)
    full_query = query if not words else "%s %s" % (query, words)
    try:
        result = index_obj.lookup(full_query, **({"context": ctx} if ctx else {}))
    except Exception as exc:  # noqa: BLE001 - an unanswerable query is not-found
        logger.debug("compact lookup: fallback lookup failed for %r: %s", full_query, exc)
        result = None
    if result is None or not getattr(result, "found", False):
        # The list holds what Houdini ships, so a miss says nothing about add-ons.
        source = (" (from Houdini %s; this is %s)" % (build, running)) if running else ""
        return _reply("'%s' is not in SYNAPSE's built-in node list%s, which "
                      "can leave out SideFX Labs and other add-ons. It may still "
                      "exist: check it in the open scene before saying it does "
                      "not. Say any parm names are from memory and unverified."
                      % (query, source), False)
    text = result.answer or result.summary or ""
    hint = getattr(result, "agent_hint", "") or ""
    if hint:
        text = "[%s]\n%s" % (hint, text)
    cap = RECIPE_CAP if hint.startswith("VERIFIED-RECIPE") else COMPACT_CAP
    return _reply(text, True, cap)
