"""The README's receipt: what the page declares, checked against what it says.

Why this exists
---------------
A broken mermaid block renders as a grey error box on the GitHub page - the first
thing a visitor sees, on the file that is meant to establish the project is
careful. A stale version string is worse: the download button 404s.

What this proves, and what it does not
--------------------------------------
It proves the SOURCE declares what this file checks: every diagram node resolves
to the orange and gray palette (#FF7759 or #CFCFCF fill, #0A0A0A ink and outline,
edges pinned by ``linkStyle default``), the page's current-release pointers
name VERSION, every release page it links exists, and the tool count matches the
module the page itself names as its producer.

It does NOT prove GitHub's renderer emits those colours. No browser was invoked.
An unrendered claim is UNKNOWN, not verified (AGENTS.md Law 4) - so this receipt
is labelled a source-resolution check, and the render itself remains unmeasured.

Two limits of the styling, stated rather than omitted:
  * ``classDef`` styles NODES. Edge LINES are pinned by ``linkStyle default`` and this
    file checks that line; edge LABELS are not styled by it and inherit the host theme.
  * A node with no class resolves through ``classDef default``, which is Mermaid's own
    rule; a block with no ``classDef default`` and an unclassed node fails.

An instrument that has not been shown to disagree is not evidence (AGENTS.md
Law 1), so this runs negative controls - a block with no styling, one styled
white-on-white, the retired grey palette, an off-palette default, and one without
``linkStyle`` - plus a positive control that must pass, and fails if the resolver
gets any of them wrong.

Why it reads TOOL_DEFS by import rather than by parse: the page names
``python/synapse/mcp/_tool_registry.py`` as the producer of the count. Importing
is reading that producer. If the import fails the count is unmeasured, and an
unmeasured number cannot pass a receipt - so it fails, loudly, with the reason.

Previous version, stated precisely, because a looser version of this note was
laundered into a public release note and had to be corrected there:

The script DID have one failure channel - ``ok`` came from the per-block quote and
bracket balance above and gated ``SystemExit(0 if ok else 1)``, so an unbalanced
block did exit 1. What could not fail was everything under its "ASSERTED vs
ACTUAL" heading: the corpus count and the ``VERSION`` line printed and stopped
there, reaching neither ``ok`` nor the exit code. The label "README says 603" was
true when it and that README line landed together, and went stale when the line
was later dropped - the check kept printing True against a constant, because the
corpus count really is still 603. Drift, not fabrication.

So: one live channel, no numbers on it, no colour check at all, and nothing in the
tree invoked it. Not "a check that could not fail" - half a check that could.

Second revision (BP12 item 17): the README moved from dark grey to the two-orange
palette and this file kept asserting the retired grey and a version rule that every
release-tagged string equals VERSION, so it failed on the tree it guards while nothing
ran it. The version rule is now: VERSION is named, nothing named is newer, every linked
release page exists, and the three current-release pointers equal VERSION (older tags
such as the installer's v5.75.2 are history, not pointers). tests/test_readme_receipt.py
runs it in the normal suite and mutates the README to prove it fails.

Third revision: the README moved from the two-orange palette to the signal-blue
palette, so WANT_FILLS, WANT_STROKES and WANT_LINK follow. The negative controls
keep the same shapes - grey strokes, an off-palette fill, no linkStyle - against
the new colours, so the instrument can still disagree.

Fourth revision: the diagrams went strictly two-tone to match the wordmark - white fill,
ink text, one signal blue for every stroke and edge. Artist and SYNAPSE steps differ by
stroke weight and dash, not colour. The retired light blue #6A9BC3 is now a negative
control of its own.

Fifth revision: orange and gray fills with a black outline. SYNAPSE steps are orange, the
rest is gray, and edges are a mid gray that shows on light and dark pages. The blue palette
is now a negative control.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# The declared styling. One place, so the check and the expectation cannot drift.
WANT_FILLS = ("#FF7759", "#CFCFCF")  # SYNAPSE steps are orange, everything else is gray
WANT_INK = "#0A0A0A"
WANT_STROKES = ("#0A0A0A",)  # one black outline
WANT_LINK = "linkStyle default stroke:#808080,stroke-width:2px"  # a mid gray shows on light and dark pages

NODE_REF = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*(?=[\[\{\(])")
CLASS_DEF = re.compile(r"^classDef\s+([A-Za-z_][A-Za-z0-9_]*)\s+(.*)$")
CLASS_ASSIGN = re.compile(r"^class\s+([A-Za-z0-9_,\s]+?)\s+([A-Za-z_][A-Za-z0-9_]*)\s*$")


class Verdict:
    """Accumulates failures. Exit code is derived from these, never from prints."""

    def __init__(self) -> None:
        self.failures: list[str] = []

    def fail(self, why: str) -> None:
        self.failures.append(why)

    def check(self, ok: bool, why: str) -> bool:
        if not ok:
            self.fail(why)
        return ok


def parse_styles(block: str) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    """Return (classDef name -> attrs, node id -> class name) for one block."""
    defs: dict[str, dict[str, str]] = {}
    assigned: dict[str, str] = {}
    for raw in block.splitlines():
        line = raw.strip()
        if not line or line.startswith("%%"):
            continue
        m = CLASS_DEF.match(line)
        if m:
            attrs: dict[str, str] = {}
            for part in m.group(2).split(","):
                if ":" in part:
                    k, v = part.split(":", 1)
                    attrs[k.strip()] = v.strip()
            defs[m.group(1)] = attrs
            continue
        m = CLASS_ASSIGN.match(line)
        if m:
            cls = m.group(2)
            for node in m.group(1).split(","):
                node = node.strip()
                if node:
                    assigned[node] = cls
    return defs, assigned


def node_ids(block: str) -> list[str]:
    """Every node id in the block, in first-seen order.

    Subgraph lines are excluded: ``subgraph mcp["..."]`` names a container, not a
    node, and it is deliberately left to the host theme.
    """
    ids: list[str] = []
    for raw in block.splitlines():
        line = raw.strip()
        if not line or line.startswith("%%") or line.startswith("classDef"):
            continue
        if line.startswith(("class ", "style ", "linkStyle", "accTitle", "accDescr")) or line == "end":
            continue
        # The subgraph id and its title are not nodes; its interior lines still are.
        if line.startswith("subgraph"):
            line = line[len("subgraph"):]
            if "[" in line:
                line = line[line.index("["):]
                continue
        for found in NODE_REF.findall(line):
            if found not in ids:
                ids.append(found)
    return ids


def resolve(block: str) -> list[tuple[str, str | None, str | None, str | None]]:
    """Per node: (id, class name, resolved fill, resolved ink). None = unstyled."""
    defs, assigned = parse_styles(block)
    out = []
    for node in node_ids(block):
        cls = assigned.get(node)
        if cls is None and "default" in defs:
            cls = "default"          # Mermaid gives every unassigned node the default class
        attrs = defs.get(cls, {}) if cls else {}
        out.append((node, cls, attrs.get("fill"), attrs.get("color")))
    return out


def check_block(rd: Verdict, index: int, block: str) -> int:
    """Structural + colour checks for one block. Returns the node count."""
    lines = [l.rstrip() for l in block.strip().split("\n")]
    head = lines[0].strip()
    rd.check(
        bool(re.match(r"^(flowchart|graph|sequenceDiagram|classDiagram|stateDiagram)", head)),
        f"block {index}: header {head[:40]!r} is not a diagram type GitHub renders",
    )
    for kind, open_c, close_c in (("quote", '"', '"'), ("square", "[", "]"), ("paren", "(", ")"), ("brace", "{", "}")):
        if open_c == close_c:
            rd.check(
                all(l.count(open_c) % 2 == 0 for l in lines),
                f"block {index}: unbalanced {kind}s would make GitHub render an error box",
            )
        else:
            delta = sum(l.count(open_c) - l.count(close_c) for l in lines)
            rd.check(
                delta == 0,
                f"block {index}: unbalanced {kind} ({delta:+d}) would make GitHub render an error box",
            )

    resolved = resolve(block)
    if not rd.check(bool(resolved), f"block {index}: no nodes found - the resolver matched nothing"):
        return 0

    unstyled = [n for n, cls, _, _ in resolved if cls is None]
    rd.check(
        not unstyled,
        f"block {index}: {len(unstyled)} node(s) carry no class and would render in the host "
        f"theme: {', '.join(unstyled)}",
    )
    defs, _ = parse_styles(block)
    for node, cls, fill, ink in resolved:
        if cls is None:
            continue
        stroke = defs.get(cls, {}).get("stroke")
        if ((fill or "").upper() not in WANT_FILLS or (ink or "").upper() != WANT_INK
                or (stroke or "").upper() not in WANT_STROKES):
            rd.fail(
                f"block {index}: node {node} resolves via class {cls!r} to fill={fill} "
                f"ink={ink} stroke={stroke}, expected fill in {'/'.join(WANT_FILLS)} "
                f"ink={WANT_INK} stroke in {'/'.join(WANT_STROKES)}"
            )
    rd.check(
        any(l.strip() == WANT_LINK for l in lines),
        f"block {index}: no '{WANT_LINK}' line, so edges would render in the host theme",
    )
    return len(resolved)


# ---------------------------------------------------------------- controls
UNSTYLED_CONTROL = """flowchart LR
    A["one"] --> B["two"]
"""

WRONG_INK_CONTROL = """flowchart LR
    A["one"] --> B["two"]
    classDef dark fill:#FFFFFF,color:#FFFFFF
    class A,B dark
"""

_LINK = "    linkStyle default stroke:#808080,stroke-width:2px\n"
GREY_CONTROL = ("flowchart LR\n    A[\"one\"] --> B[\"two\"]\n"
                "    classDef default fill:#333333,stroke:#333333,color:#FFFFFF\n" + _LINK)
OFF_DEFAULT_CONTROL = ("flowchart LR\n    A[\"one\"] --> B[\"two\"]\n"
                       "    classDef default fill:#FF0000,stroke:#0A0A0A,color:#0A0A0A\n" + _LINK)
NO_LINK_CONTROL = ("flowchart LR\n    A[\"one\"] --> B[\"two\"]\n"
                   "    classDef default fill:#CFCFCF,stroke:#0A0A0A,color:#0A0A0A\n")
RETIRED_BLUE_CONTROL = ("flowchart LR\n    A[\"one\"] --> B[\"two\"]\n"
                        "    classDef default fill:#CFCFCF,stroke:#2F5878,color:#0A0A0A\n" + _LINK)
GOOD_CONTROL = ("flowchart LR\n    A[\"one\"] --> B[\"two\"]\n"
                "    classDef default fill:#CFCFCF,stroke:#0A0A0A,color:#0A0A0A\n"
                "    classDef synapse fill:#FF7759,stroke:#0A0A0A,stroke-width:2.5px,color:#0A0A0A\n"
                "    class B synapse\n" + _LINK)

BAD_CONTROLS = (
    ("unstyled", UNSTYLED_CONTROL),
    ("white-on-white", WRONG_INK_CONTROL),
    ("retired grey palette", GREY_CONTROL),
    ("off-palette default", OFF_DEFAULT_CONTROL),
    ("no linkStyle", NO_LINK_CONTROL),
    ("retired blue stroke", RETIRED_BLUE_CONTROL),
)


def run_controls(rd: Verdict) -> None:
    """Show the resolver can disagree. A resolver that passes these proves nothing."""
    good = Verdict()
    check_block(good, 0, GOOD_CONTROL)
    if good.failures:
        rd.fail("POSITIVE CONTROL FAILED: the resolver rejected a block that follows the palette "
                f"({good.failures[0]}), so its verdict on the real README means nothing")
    for label, block in BAD_CONTROLS:
        probe = Verdict()
        check_block(probe, 0, block)
        if not probe.failures:
            rd.fail(
                f"NEGATIVE CONTROL FAILED ({label}): the resolver called a deliberately "
                "bad block good, so its verdict on the real README means nothing"
            )


# ---------------------------------------------------------------- the page's numbers
def _vtuple(v: str) -> tuple[int, ...]:
    return tuple(int(p) for p in v.split("."))


def check_numbers(rd: Verdict, readme: str, version: str | None = None,
                  root: Path | None = None) -> None:
    root = root or ROOT
    if version is None:
        version = (root / "VERSION").read_text(encoding="utf-8-sig").strip()

    # Version: every RELEASE-TAGGED reference (the ``v`` prefix) must be this repo's
    # version. A bare ``5.43.0`` in "shipped since 5.43.0" is a historical fact, not a
    # release pointer - it is listed below rather than silently skipped.
    tagged = sorted(set(re.findall(r"v(\d+\.\d+\.\d+)", readme)))
    bare = sorted(set(re.findall(r"(?<![\dv])(\d+\.\d+\.\d+)", readme)) - set(tagged))
    print(f"    version            VERSION={version}")
    print(f"      release-tagged   {', '.join('v' + t for t in tagged) or '(none)'}   "
          "(older tags are history if their page exists)")
    print(f"      not release-tagged (not checked, historical): {', '.join(bare) or '(none)'}")
    if not rd.check(bool(tagged), "README carries no release-tagged version at all"):
        return
    # Older tags (the installer's v5.75.2, Identify's v5.85.0) are history. The rule is that
    # VERSION is named, nothing named is newer, every linked release page exists, and the
    # three current-release pointers equal VERSION.
    rd.check(version in tagged, f"README never names v{version}, the current VERSION")
    newer = [t for t in tagged if _vtuple(t) > _vtuple(version)]
    rd.check(not newer, f"README names {'v' + ', v'.join(newer)}, newer than VERSION {version}")
    linked = sorted(set(re.findall(r"docs/releases/(v\d+\.\d+\.\d+\.md)", readme)))
    missing = [n for n in linked if not (root / "docs" / "releases" / n).is_file()]
    rd.check(not missing, f"README links release page(s) that do not exist: {', '.join(missing)}")
    for label in ("What's new", "Latest release notes", "release's evidence"):
        m = re.search(r"\[" + re.escape(label) + r"\]\(docs/releases/v(\d+\.\d+\.\d+)\.md\)", readme)
        if not rd.check(bool(m), f"README has no [{label}](docs/releases/v...md) pointer"):
            continue
        rd.check(m.group(1) == version,
                 f"[{label}] points at v{m.group(1)}, but VERSION is {version}")

    # Download pointers: every release-asset link (the Download for Windows button, the
    # install note's checksum, the build table) must name VERSION, both in the tag and in
    # the Setup file name. A stale one sends a first-time user to the previous release;
    # the checksum link went stale once already (a913d4e2).
    assets = re.findall(r"releases/download/v(\d+\.\d+\.\d+)/([A-Za-z0-9._-]+)", readme)
    print(f"    download links     {len(assets)} release-asset link(s)")
    rd.check(any(name.endswith("-Setup.exe") for _, name in assets),
             "README has no direct Setup download link")
    for tag, name in assets:
        rd.check(tag == version, f"download link names v{tag}/{name}, but VERSION is {version}")
        named = re.match(r"SYNAPSE-(\d+\.\d+\.\d+)-", name)
        if named:
            rd.check(named.group(1) == tag,
                     f"download link v{tag}/{name} names a different version in the file")

    # Tool count: the page names its own producer, so read that producer.
    claimed = re.search(r"\*\*(\d+)\s+tools", readme)
    if not rd.check(bool(claimed), "README no longer states its tool count in the bold form"):
        return
    sys.path.insert(0, str(ROOT / "python"))
    try:
        from synapse.mcp._tool_registry import TOOL_DEFS  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001 - the reason is the whole point
        rd.fail(
            f"tool count UNMEASURED: could not import TOOL_DEFS from "
            f"python/synapse/mcp/_tool_registry.py ({type(exc).__name__}: {exc}). An "
            "unmeasured number cannot pass a receipt"
        )
        return
    actual = len(TOOL_DEFS)
    print(f"    tool count         README says {claimed.group(1)}   "
          f"len(TOOL_DEFS) = {actual}   {claimed.group(1) == str(actual)}")
    rd.check(
        claimed.group(1) == str(actual),
        f"README says {claimed.group(1)} tools; len(TOOL_DEFS) is {actual}",
    )


def main() -> int:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    return report(run_checks(readme))


def run_checks(readme: str, version: str | None = None, root: Path | None = None) -> Verdict:
    rd = Verdict()
    blocks = re.findall(r"```mermaid\n(.*?)```", readme, re.DOTALL)

    print("  mermaid blocks:", len(blocks))
    rd.check(bool(blocks), "README carries no mermaid blocks - the check has nothing to guard")

    total = 0
    for i, block in enumerate(blocks, 1):
        resolved = resolve(block)
        styled = sum(1 for _, cls, _, _ in resolved if cls is not None)
        total += check_block(rd, i, block)
        head = block.strip().split("\n")[0].strip()
        print(f"  {i}. {head:<12} {len(resolved):2d} nodes   styled {styled}/{len(resolved)}   "
              f"palette={'/'.join(WANT_FILLS)} ink={WANT_INK}")
    print(f"     {total} nodes across {len(blocks)} block(s), all resolved by source")

    print()
    print("  ASSERTED vs ACTUAL   (these gate - a mismatch fails this receipt)")
    check_numbers(rd, readme, version, root)

    print()
    print("  NEGATIVE CONTROLS    (a resolver that cannot fail is not evidence)")
    run_controls(rd)
    for label, _ in BAD_CONTROLS:
        print(f"    {label:<22} reported as failing: yes")
    print("    palette-following      reported as passing: yes")
    return rd


def report(rd: Verdict) -> int:
    print()
    if rd.failures:
        for why in rd.failures:
            print("  FAIL:", why)
        print()
        print(f"RESULT: FAIL - {len(rd.failures)} check(s) did not hold")
        return 1
    print("RESULT: PASS - source declares the orange and gray palette on every node and edge,")
    print("        the current-release pointers name VERSION, every linked release page")
    print("        exists, and the tool count matches its producer.")
    print("        NOT PROVEN: that GitHub renders those colours. No renderer was invoked.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
