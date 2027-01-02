#!/usr/bin/env python3
"""Keep facts about Houdini's nodes in this repository, and leave SideFX's sentences out.

A node's name, label, inputs, parameters, types, ranges, menus and short defaults are facts. The sentences
that explain them are SideFX's help, which its license doesn't let us pass on. SYNAPSE's own lines are in
python/synapse/routing/node_notes.py.

    python scripts/strip_sidefx_text.py            # strip, and stamp the digests again
    python scripts/strip_sidefx_text.py --check    # change nothing, exit 1 if there is something to strip

Run it after scripts/build_node_catalog.py or harness/notes/rag_promote_h22.py.
SideFX Labs' own texts stay: its license allows that with the notice in THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CATALOG = REPO / "rag" / "catalog"
CORPUS = REPO / "rag" / "corpus" / "h22_nodes.json"
#: Records of how the node corpus was made. They held the same help pages.
RECORDS = tuple(REPO / "harness" / "notes" / name for name in (
    "h22_doc_grounding_corpus.json", "h22/h22_node_corpus_400.i1.json", "ingest/_i1a_h22_node_corpus.json",
    "ingest/_i1b_doc.json", "ingest/h22_node_corpus.i1-orchestrator.json", "ingest/h22_node_corpus.json")) + (
    REPO / "harness/autoresearch/runs/apex_help_xref_wa1_20260817/apex_help_xref_22.0.400.json",)
#: Fields that hold sentences from the help.
SENTENCES = ("description", "overview", "summary")
#: The help pages' reader took some sentences for a parameter's label. No real
#: label on those pages has more words.
LONGEST_LABEL = 9
#: A default longer than this, or of more lines, is a script that SideFX wrote and not a value.
LONGEST_DEFAULT, MOST_LINES = 160, 3


def is_labs(type_name: str) -> bool:
    return type_name.lower().startswith("labs::") or "/labs::" in type_name.lower()


def is_a_script(value) -> bool:
    if isinstance(value, list):
        return any(is_a_script(v) for v in value)
    return isinstance(value, str) and (len(value) > LONGEST_DEFAULT or value.count("\n") >= MOST_LINES)


def strip_types(types: dict) -> int:
    """Take the sentences out of one catalogue file's types. Returns how many were there."""
    found = 0
    for name, entry in types.items():
        if is_labs(name):
            continue
        found += (entry.get("doc") or {}).pop("summary", None) is not None
        for parm in entry.get("parms") or ():
            found += parm.pop("help", None) is not None
            if is_a_script(parm.get("default")):
                del parm["default"]
                found += 1
    return found


def is_a_sentence(item) -> bool:
    label = item.get("label") if isinstance(item, dict) and ("label_norm" in item or "ids" in item) else None
    return isinstance(label, str) and (len(label.split()) > LONGEST_LABEL or label.startswith(("_eg", "The following ")))


def strip_fields(value) -> int:
    """Take the sentence fields out of a record, however deep. Returns how many were there."""
    if isinstance(value, list):
        found = sum(map(is_a_sentence, value))
        value[:] = [item for item in value if not is_a_sentence(item)]
        return found + sum(map(strip_fields, value))
    if not isinstance(value, dict):
        return 0
    found = 0
    for field in SENTENCES:
        if isinstance(value.get(field), str):
            found += bool(value.pop(field))
    return found + sum(strip_fields(v) for v in value.values())


def strip_corpus(corpus: dict) -> int:
    """The node corpus: also its search text, which ended with the help page's first line."""
    found = strip_fields(corpus.get("entries") or [])
    for entry in corpus.get("entries") or ():
        lines = str(entry.get("searchable_text") or "").split("\n")
        if len(lines) > 2:
            entry["searchable_text"] = "\n".join(lines[:2])
            found += 1
    return found


def digest(types: dict) -> str:
    """As scripts/build_node_catalog.py stamps it: before catalog_docs_join.py adds "doc"."""
    types = {name: {k: v for k, v in entry.items() if k != "doc"} for name, entry in types.items()}
    return hashlib.blake2b(json.dumps(types, sort_keys=True, ensure_ascii=False).encode("utf-8"), digest_size=16).hexdigest()


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def main(argv=None) -> int:
    check = "--check" in (sys.argv[1:] if argv is None else argv)
    total = 0

    def done(path, found):
        nonlocal total
        total += found
        if found:
            print("%6d %s" % (found, path.relative_to(REPO).as_posix()))
        return found and not check

    for folder in sorted(p for p in CATALOG.iterdir() if p.is_dir()):
        manifest_path = folder / "_manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        before = json.dumps(manifest)
        # Not by glob("[A-Z]*.json"): on Windows that finds apex_callbacks.json too, which lists no node types.
        for path in sorted(p for p in folder.glob("*.json") if "A" <= p.name[0] <= "Z"):
            payload = json.loads(path.read_text(encoding="utf-8"))
            if done(path, strip_types(payload["types"])):
                payload["blake2b"] = digest(payload["types"])
                _write(path, json.dumps(payload, sort_keys=True, ensure_ascii=False, indent=1) + "\n")
                if path.name in (manifest.get("files") or {}):
                    manifest["files"][path.name]["blake2b"] = payload["blake2b"]
        if json.dumps(manifest) != before:
            _write(manifest_path, json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=1) + "\n")
    for path, strip in [(CORPUS, strip_corpus)] + [(p, strip_fields) for p in RECORDS]:
        if path.is_file():
            raw = path.read_text(encoding="utf-8")
            value = json.loads(raw)
            if done(path, strip(value)):
                _write(path, json.dumps(value, indent=1, ensure_ascii="\\u" in raw) + ("\n" if raw.endswith("\n") else ""))
    print("%d %s" % (total, "to take out" if check else "taken out"))
    return 1 if check and total else 0


if __name__ == "__main__":
    raise SystemExit(main())
