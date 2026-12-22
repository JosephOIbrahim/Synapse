"""Every parameter Houdini marks as holding code (its ``editorlang`` tag), per node type.

The node catalogue does not record parameter tags, so this is the other half of
the evidence behind the panel's Python and shell block lists
(python/synapse/panel/worker_policy.py). Type-level: no node is created.

    hython host/introspect_code_parms.py --out <file.json>
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SCHEMA = "code_parms/v1"


def _templates(entries):
    for template in entries:
        yield template
        nested = getattr(template, "parmTemplates", None)
        if callable(nested):
            yield from _templates(nested())


def build() -> dict:
    import hou
    rows, errors = [], []
    for category, info in sorted(hou.nodeTypeCategories().items()):
        for name, node_type in sorted(info.nodeTypes().items()):
            try:
                for template in _templates(node_type.parmTemplateGroup().entries()):
                    language = template.tags().get("editorlang")
                    if language:
                        rows.append({"category": category, "type": name, "parm": template.name(),
                                     "language": str(language).lower()})
            except Exception as exc:  # noqa: BLE001 -- one type must not end the sweep; it is recorded
                errors.append(f"{category}/{name}: {type(exc).__name__}: {exc}")
    return {"schema": SCHEMA, "build": hou.applicationVersionString(), "parms": rows, "probe_errors": errors}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="List parameters that hold code.")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    result = build()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    sys.stdout.write(f"CODE PARMS: build={result['build']} parms={len(result['parms'])} "
                     f"probe_errors={len(result['probe_errors'])} -> {args.out}\n")
    return 1 if result["probe_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
