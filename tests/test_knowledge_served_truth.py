"""The prose KnowledgeIndex serves must not teach node types Houdini 22.0.400 lacks.

Two checks, both against the committed node catalogue (rag/catalog/h22.0.400/):

1. No served topic (summary + description in semantic_index.json) names a known
   phantom node type. The deny list is self-validating: the first test fails if
   any denied name turns out to exist in the catalogue, so the list cannot
   quietly ban a real node.
2. Every topic that carries an ``h22_card`` names only node types, parms and
   input indices that exist in the catalogue for the stated context.

Pure-Python, no hou. Matching is case-sensitive on lowercase node-type tokens,
so USD schema names such as ``RectLight`` (a real UsdLux type) do not trip it.
"""
from __future__ import annotations

import json
import pathlib
import re

import pytest

_ROOT = pathlib.Path(__file__).resolve().parents[1]
_INDEX = _ROOT / "rag" / "documentation" / "_metadata" / "semantic_index.json"
_CATALOG = _ROOT / "rag" / "catalog" / "h22.0.400"

# Node-type names SYNAPSE prose has taught that 22.0.400 does not have.
# Each line: phantom -> what is real (for the reader; the test only uses the key).
PHANTOM_NODE_TYPES = {
    "mpmconfigure": "tab-menu recipe sidefx::recipe::mpm::configure; nodes are mpmsource/mpmcontainer/mpmsolver",
    "oceanflat": "oceanspectrum -> oceanevaluate",
    "rigidsolver": "rbdbulletsolver (SOP)",
    "vellumcloth": "vellumconstraints, constrainttype=cloth",
    "vellumhair": "vellumconstraints, constrainttype=hair",
    "vellumgrains": "vellumconstraints_grain / grainsource",
    "vellumsoftbody": "vellumconstraints, constrainttype=tetfiber or pressure",
    "vellumcollider": "collision geometry into vellumsolver input",
    "solidconform": "tetconform / vellumconstraints",
    "rectlight": "light LOP with lighttype",
    "spherelight": "light LOP with lighttype",
    "disklight": "light LOP with lighttype",
    "cylinderlight": "light LOP with lighttype",
    "bonecapture": "captureproximity / kinefx::jointcaptureproximity",
    "bonecapturepainter": "kinefx::jointcapturepaint",
    "rig_stashpose": "kinefx::rigstashpose",
    "rigfullbodyik": "kinefx::fullbodyik",
    "retargetbiped": "kinefx::mocapimport + retarget nodes",
    "agent_bvhimport": "kinefx::mocapimport",
    "kinefx_characterunpack": "kinefx::characterunpack",
    "geometrytolayer": "geotolayer (COP)",
}

_TOKEN = re.compile(r"(?<![\w:])({})(?![\w])".format("|".join(map(re.escape, PHANTOM_NODE_TYPES))))


def _load_catalog() -> dict[str, dict]:
    cat: dict[str, dict] = {}
    for path in sorted(_CATALOG.glob("*.json")):
        if path.stem.startswith("_") or path.stem == "apex_callbacks":
            continue
        cat[path.stem] = json.loads(path.read_text(encoding="utf-8"))["types"]
    return cat


@pytest.fixture(scope="module")
def catalog() -> dict[str, dict]:
    if not _CATALOG.is_dir():
        pytest.skip("node catalogue not present")
    return _load_catalog()


@pytest.fixture(scope="module")
def index() -> dict:
    return json.loads(_INDEX.read_text(encoding="utf-8"))


def _type_exists(cat: dict[str, dict], name: str) -> bool:
    for types in cat.values():
        for key in types:
            if key == name or key.endswith("::" + name) or key.startswith(name + "::"):
                return True
    return False


def test_deny_list_holds_only_absent_types(catalog):
    real = sorted(n for n in PHANTOM_NODE_TYPES if _type_exists(catalog, n))
    assert real == [], f"deny list bans node types the catalogue has: {real}"


def test_served_topics_name_no_phantom_node_types(index):
    hits = {}
    for topic, data in sorted(index.items()):
        if not isinstance(data, dict):
            continue
        text = " ".join(str(data.get(k, "")) for k in ("summary", "description"))
        found = sorted(set(_TOKEN.findall(text)))
        if found:
            hits[topic] = found
    assert hits == {}, f"served topics name phantom node types: {hits}"


def _cards(index):
    return [(t, d["h22_card"]) for t, d in sorted(index.items())
            if isinstance(d, dict) and isinstance(d.get("h22_card"), dict)]


def _created(types: dict, node: str) -> str:
    """The catalogue key Houdini creates for ``node``: a bare name that has numbered
    versions (``name::2.0``, ``name::3.0``) creates the highest one, so its parms are
    the ones a card must name."""
    if re.search(r"::\d", node):
        return node
    versions = [k for k in types if k.startswith(node + "::")
                and re.fullmatch(r"[\d.]+", k[len(node) + 2:])]
    if not versions:
        return node
    return max(versions, key=lambda k: [int(x) for x in k[len(node) + 2:].split(".")])


def test_h22_cards_reference_real_nodes_parms_and_inputs(index, catalog):
    problems = []
    for topic, card in _cards(index):
        for ctx, node in card.get("nodes", []):
            if node not in catalog.get(ctx, {}):
                problems.append(f"{topic}: node {ctx}/{node}")
        for ctx, node, parm in card.get("parms", []):
            entry = catalog.get(ctx, {}).get(_created(catalog.get(ctx, {}), node))
            names = {p.get("name") for p in (entry or {}).get("parms", [])}
            if parm not in names:
                problems.append(f"{topic}: parm {ctx}/{node}.{parm}")
        for ctx, node, idx, _label in card.get("inputs", []):
            entry = catalog.get(ctx, {}).get(_created(catalog.get(ctx, {}), node))
            if entry is None or not (0 <= int(idx) < int(entry.get("max_inputs", 0))):
                problems.append(f"{topic}: input {ctx}/{node}[{idx}]")
    assert problems == [], "h22 cards cite names the catalogue lacks:\n" + "\n".join(problems)


def test_h22_cards_are_sized_for_the_small_window(index):
    over = {t: len(d.get("description", "")) for t, d in index.items()
            if isinstance(d, dict) and "h22_card" in d and len(d.get("description", "")) > 1500}
    assert over == {}, f"card descriptions over 1,500 chars: {over}"


def test_card_topics_are_served_without_the_old_reference_head(tmp_path):
    """A topic with an h22_card is served as the card alone: the H21-era reference
    file head (first 500 chars) is not appended under it, checked or not."""
    from synapse.routing.knowledge import KnowledgeIndex

    meta = tmp_path / "documentation" / "_metadata"
    meta.mkdir(parents=True)
    refs = tmp_path / "skills" / "houdini21-reference"
    refs.mkdir(parents=True)
    (refs / "mpm_old.md").write_text("# Old\n\nUse mpmconfigure first.\n", encoding="utf-8")
    (refs / "plain_old.md").write_text("# Plain\n\nreference body\n", encoding="utf-8")
    topics = {
        "mpm_card": {"summary": "MPM", "description": "mpmsource -> mpmsolver",
                     "keywords": ["mpmcard"], "reference_file": "mpm_old",
                     "h22_card": {"build": "22.0.400", "nodes": [], "parms": [], "inputs": []}},
        "plain": {"summary": "Plain", "description": "d", "keywords": ["plaintopic"],
                  "reference_file": "plain_old"},
    }
    (meta / "semantic_index.json").write_text(json.dumps(topics), encoding="utf-8")
    ki = KnowledgeIndex(rag_root=str(tmp_path))
    card = ki.lookup("mpmcard")
    assert card.topic == "mpm_card" and "mpmconfigure" not in card.answer
    assert "Reference:" not in card.answer
    assert "reference body" in ki.lookup("plaintopic").answer   # non-card topics unchanged
