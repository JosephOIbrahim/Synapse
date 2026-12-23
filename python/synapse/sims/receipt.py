"""Receipt helpers shared by the sims hython assays (pure stdlib, no ``hou``).

House style (same as ``tests/assay_h22_cache_insert.py``):

* status per item is "pass", "fail" or "not_run"; "pass" only after a real assertion ran.
* ``blake2b`` = blake2b(json.dumps({"items": items}, sort_keys=True), digest_size=16).
* A receipt never carries an absolute local path. ``redact`` swaps known roots for
  placeholders (``<TMP>``, ``<HOME>`` ...); ``find_absolute_paths`` then catches anything
  that still looks like a drive or home path.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


class AssayItem:
    def __init__(self, item: int, description: str):
        self.item = item
        self.description = description
        self.status = "not_run"
        self.detail: Any = ""

    def passed(self, detail: Any) -> "AssayItem":
        self.status, self.detail = "pass", detail
        return self

    def failed(self, detail: Any) -> "AssayItem":
        self.status, self.detail = "fail", detail
        return self

    def to_dict(self) -> Dict[str, Any]:
        return {"item": self.item, "description": self.description,
                "status": self.status, "detail": self.detail}


def items_digest(items: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.blake2b(
        json.dumps({"items": list(items)}, sort_keys=True, ensure_ascii=False).encode("utf-8"),
        digest_size=16).hexdigest()


def exit_status(items: Sequence[Mapping[str, Any]], hou_available: bool = True) -> str:
    if not hou_available:
        return "not_run"
    if not items:
        return "fail"
    return "pass" if all(i.get("status") == "pass" for i in items) else "fail"


# --------------------------------------------------------------------------- path hygiene

_GENERIC_ABS = re.compile(
    r"(?<![A-Za-z0-9<$])[A-Za-z]:[\\/][^\s'\"]*"                       # C:\... or C:/...
    r"|(?<![\w.$<>])/(?:home|Users|tmp|var|private|mnt|opt|root)/[^\s'\"]*"  # posix homes/temps
    r"|\\\\[A-Za-z0-9_.-]+\\[^\s'\"]*"                                  # \\server\share
)


def _variants(path: str) -> List[str]:
    p = path.rstrip("/\\")
    out = {p, p.replace("\\", "/"), p.replace("/", "\\")}
    # A root of 3 characters or fewer ("C:", "/", "/tm") would redact far too much.
    return sorted((v for v in out if len(v) > 3), key=len, reverse=True)


def redact_text(text: str, roots: Mapping[str, Optional[str]]) -> str:
    """Replace each root (any slash style, case-insensitive) with its placeholder.

    ``roots`` maps placeholder -> path; longer paths are replaced first so a temp folder
    inside the home folder becomes ``<TMP>``, not ``<HOME>/...``.
    """
    pairs: List[Tuple[str, str]] = []
    for placeholder, path in roots.items():
        if path:
            pairs.extend((v, placeholder) for v in _variants(path))
    pairs.sort(key=lambda pv: len(pv[0]), reverse=True)
    for raw, placeholder in pairs:
        text = re.sub(re.escape(raw), placeholder.replace("\\", "\\\\"), text,
                      flags=re.IGNORECASE)
    return text


def redact(obj: Any, roots: Mapping[str, Optional[str]]) -> Any:
    """``redact_text`` applied to every string (keys included) in a JSON-like object."""
    if isinstance(obj, str):
        return redact_text(obj, roots)
    if isinstance(obj, Mapping):
        return {redact(k, roots): redact(v, roots) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact(v, roots) for v in obj]
    return obj


def find_absolute_paths(obj: Any) -> List[str]:
    """Strings in ``obj`` that still look like absolute local paths."""
    hits: List[str] = []
    if isinstance(obj, str):
        hits.extend(m.group(0) for m in _GENERIC_ABS.finditer(obj))
    elif isinstance(obj, Mapping):
        for k, v in obj.items():
            hits.extend(find_absolute_paths(k))
            hits.extend(find_absolute_paths(v))
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            hits.extend(find_absolute_paths(v))
    return hits


def scrub_absolute_paths(obj: Any) -> Any:
    """Last-resort scrub: replace anything ``find_absolute_paths`` matches."""
    if isinstance(obj, str):
        return _GENERIC_ABS.sub("<REDACTED_PATH>", obj)
    if isinstance(obj, Mapping):
        return {scrub_absolute_paths(k): scrub_absolute_paths(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [scrub_absolute_paths(v) for v in obj]
    return obj


def sanitize_command(argv: Iterable[str]) -> str:
    """The command line with every path argument cut to its basename."""
    out = []
    for a in argv:
        s = str(a)
        if "/" in s or "\\" in s:
            s = re.split(r"[\\/]", s.rstrip("/\\"))[-1] or s
        out.append(s)
    return " ".join(out)


def finalize(doc: Dict[str, Any], roots: Mapping[str, Optional[str]],
             hygiene_item: Optional[AssayItem] = None) -> Dict[str, Any]:
    """Redact known roots, scrub leftovers, settle ``hygiene_item``, then digest.

    ``doc["items"]`` must already be a list of dicts. ``hygiene_item`` (when given) is
    appended to the items: pass when nothing needed the last-resort scrub, fail otherwise.
    """
    doc = redact(doc, roots)
    leftovers = find_absolute_paths(doc)
    if leftovers:
        doc = scrub_absolute_paths(doc)
    if hygiene_item is not None:
        if leftovers:
            hygiene_item.failed(f"{len(leftovers)} absolute path(s) survived redaction and "
                                f"were scrubbed to <REDACTED_PATH>")
        else:
            hygiene_item.passed("no absolute local path in the receipt after redaction")
        doc["items"] = list(doc["items"]) + [hygiene_item.to_dict()]
    doc["blake2b"] = items_digest(doc["items"])
    if doc.get("exit_status") != "not_run":
        doc["exit_status"] = exit_status(doc["items"])
    return doc


def write_receipt(doc: Mapping[str, Any], out: str) -> None:
    tmp = out + ".tmp"
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False, default=str)
        f.write("\n")
    os.replace(tmp, out)


def sha256_of(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def is_under(path: str, root: str) -> bool:
    """True when ``path`` is ``root`` or inside it (slash style and case folded)."""
    def norm(p: str) -> str:
        return os.path.normcase(os.path.normpath(p.replace("\\", "/"))).replace("\\", "/")
    p, r = norm(path), norm(root).rstrip("/")
    return bool(r) and (p == r or p.startswith(r + "/"))
