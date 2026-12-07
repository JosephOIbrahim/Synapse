"""Build training records from knowledge-card networks that COOKED on every checked build.

    python -B harness/knowledge_cook/build_training.py --cook <scratch from run_cook.py> --out <dir>

Rights gate (Joe, 2026-12-07, "as recommended"):
  - prompt     = an ask written for this harness (ASKS below), never card or help text;
  - completion = the node graph Houdini itself reported after a passing cook (graph field
                 of cook_one.py's record), as add_node / connect / set_parm / finish actions;
  - the card prose is never included;
  - the three talk-derived chains are excluded (TALK_DERIVED).
A topic is eligible only if its builder passed on EVERY build in the cook summary.
The split is fixed per topic before any variant is written (all asks of a topic share it),
by a stable hash, so heldout topics never leak into train. This writes data only; it never
trains, loads, or touches a served model.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

TALK_DERIVED = {"apex_procedural_motion_layer", "apex_animate", "sop_knit_fabric"}

# Asks written for this harness, in an artist's words. Not taken from cards or help pages.
ASKS = {
    "flip_simulation": ["set up a basic flip fluid sim in sops", "flip container and solver with a meshed surface"],
    "flip_tank_collider": ["water in a tank sloshing around an object", "flip fluid collision with a moving object"],
    "ocean_fx": ["make an ocean surface that animates", "ocean spectrum and evaluate on a grid"],
    "ocean_whitewater": ["ocean foam and spray", "whitewater on waves"],
    "pyro_simulation": ["smoke from a source with the pyro solver", "basic pyro sim in sops"],
    "pyro_fire_from_object": ["make a burning object with pyro", "fire coming off a sphere"],
    "pyro_explosion_burst": ["big fireball explosion", "pyro burst source into the solver"],
    "vellum_simulation": ["basic vellum cloth sim with a collider", "vellum constraints into the vellum solver"],
    "vellum_cloth_drape_pin": ["drape a tablecloth with vellum", "pin a cloth corner"],
    "vellum_hair": ["simulate hair strands with vellum", "vellum hair dynamics pinned at the roots"],
    "vellum_grains": ["sand pile with vellum", "granular sim in vellum"],
    "rbd_simulation": ["simple rigid body sim of a breaking box", "rbd fracture and bullet solve"],
    "rbd_h22_sop_pipeline": ["destroy a building with rbd in sops", "rbd bullet setup from fractured pieces"],
    "rbd_materials_concrete_glass_wood": ["shatter glass with rbd", "splinter wood fracture"],
    "rbd_constraints": ["rbd pieces stick together until impact", "constraint strength for rbd"],
    "rbd_solaris_render": ["bring rbd sim into solaris", "rbd procedural in lops"],
    "rag_dop_rbd_setup": ["rigid bodies in a dop network by hand", "packed rbd objects with a ground plane in dops"],
    "mpm_solver": ["mpm solver with a ground plane", "set up the mpm solver node"],
    "mpm_production_workflows": ["block in an mpm shot coarse then refine", "mpm sim with a cache and a surface"],
    "mpm_h22_network": ["how do i hook up an mpm solver network", "mpm container source collider wiring"],
    "mpm_material_presets": ["make snow with the material point method", "mpm wet mud material"],
    "mpm_troubleshoot": ["my mpm particles explode", "mpm sim is too slow"],
    "mpm_surface_render": ["mesh the mpm result for rendering", "mpm debris and surfacing"],
    "sim_cache": ["cache my simulation to disk", "write sim frames with a file cache"],
    "kinefx_rigging": ["pose a kinefx skeleton", "kinefx rig pose on a skeleton"],
    "tops_wedging": ["wedge a value across four variations in tops", "pdg wedge a float range"],
    "tops_advanced": ["partition work items by an attribute", "generate a range of items and wait for all"],
    "tops_filecache": ["avoid recooking work items in pdg", "tops caching of outputs"],
    "tops_filepattern_ffmpeg": ["turn rendered frames into a movie with tops", "ffmpeg from an image sequence in pdg"],
    "tops_scheduler_choice": ["which pdg scheduler should i use", "local scheduler settings in tops"],
    "tops_render_frames": ["render frames with pdg", "rop fetch a frame range"],
    "apex_autorig_biped": ["build a character rig automatically in apex", "auto rig a humanoid"],
    "apex_rig_components": ["add an ik leg component in apex", "apex rig component on a packed character"],
    "apex_inspect_rig": ["what is inside an apex rig graph", "inspect apex rig controls"],
    "cop_reaction_diffusion_native": ["reaction diffusion pattern in copernicus", "gray scott texture in cops"],
    "cop_flow_uv_advection": ["advect a texture along a flow in cops", "uv advection copernicus flow"],
    "cop_seamless_uv_attributes": ["sample attributes across uv seams in cops", "seamless blur over uv islands"],
    "cop_sop_round_trip": ["bring sop curves into cops and back", "rasterize geometry in copernicus"],
    "solaris_scatter_instances": ["instance rocks over terrain in solaris", "scatter instancer lop"],
    "solaris_component_builder_h22": ["make a usd asset with the component builder", "component output for an asset"],
    "solaris_render_passes": ["split a render into passes in solaris", "karma render pass setup"],
    "solaris_image_filters": ["post filters on a karma render", "karma image filters with cops"],
    "solaris_light_filters_blocker": ["block part of a light in karma", "light blocker filter"],
    "sop_scatter_copy": ["copy trees onto scattered points", "distribute rocks on a surface"],
    "sop_point_deform_proxy": ["deform high res geo with a low res proxy", "point deform from a sim lattice"],
}

_SKIP_PARMS = {"execute", "reload", "renderdialog"}


def _split(topic: str) -> str:
    h = int(hashlib.sha256(topic.encode()).hexdigest()[:8], 16) % 100
    return "heldout" if h < 15 else "dev" if h < 30 else "train"


def _actions(graph: list) -> list:
    by_path = {n["path"]: n for n in graph}
    acts = []
    for n in graph:
        parent = n["path"].rsplit("/", 1)[0] or "/"
        acts.append({"op": "add_node", "parent": parent, "type": n["type"],
                     "name": n["path"].rsplit("/", 1)[1]})
    for n in graph:
        for idx, src, out_idx in n["inputs"]:
            if src in by_path:
                acts.append({"op": "connect", "source": src, "output": out_idx,
                             "target": n["path"], "input": idx})
    for n in graph:
        for name, val in sorted(n["parms"].items()):
            if name in _SKIP_PARMS:
                continue
            acts.append({"op": "set_parm", "node": n["path"], "parm": name, "value": val})
    leaves = [n["path"] for n in graph
              if not any(n["path"] == src for m in graph for _, src, _ in m["inputs"])
              and n["category"] not in ("Object", "Manager")]
    acts.append({"op": "finish", "outputs": leaves})
    return acts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cook", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    cook = Path(a.cook)
    summary = json.loads((cook / "summary.json").read_text(encoding="utf-8"))
    builds = [b for b, rows in summary["builds"].items() if "error" not in rows]
    if len(builds) < 2:
        sys.exit(f"refusing: need passing results on 2+ builds, have {builds}")
    first = builds[0]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    recs = {"train": [], "dev": [], "heldout": []}
    skipped = {}
    for topic, asks in sorted(ASKS.items()):
        if topic in TALK_DERIVED:
            skipped[topic] = "talk-derived (excluded by the rights gate)"
            continue
        passed = [b for b in builds if summary["builds"][b].get(topic, {}).get("cook_pass")]
        if passed != builds:
            skipped[topic] = f"cook passed on {passed} of {builds}"
            continue
        rec = json.loads((cook / first / f"{topic}.json").read_text(encoding="utf-8"))
        graph = rec.get("graph")
        if not isinstance(graph, list) or not graph:
            skipped[topic] = "no graph recorded"
            continue
        completion = json.dumps(_actions(graph), separators=(",", ":"), default=str)
        split = _split(topic)
        for i, ask in enumerate(asks):
            recs[split].append({
                "id": f"{topic}_{i}", "group_id": f"knowledge-card-{topic}", "split": split,
                "prompt": ask, "completion": completion, "oracle_verified": True,
                "source_kind": "independently_authored_ask_plus_cooked_graph",
                "license_evidence": ["Ask written for this harness; completion is the graph "
                                     "Houdini reported after a passing headless cook. No card, "
                                     "help or talk text included."],
                "runtime_evidence": [f"{b}/{topic}.json" for b in builds],
            })
    files = {}
    for split, rows in recs.items():
        p = out / f"{split}.jsonl"
        data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        p.write_text(data, encoding="utf-8", newline="\n")
        files[split] = {"path": p.name, "sha256": hashlib.sha256(data.encode()).hexdigest(),
                        "records": len(rows)}
    manifest = {
        "approved_for_training": False,
        "approval_note": "Data build approved by Joe 2026-12-07 ('as recommended'). Training "
                         "itself needs a separate yes; nothing here touches a served model.",
        "corpus_rights_gate": True,
        "source_kind": "independently_authored_ask_plus_cooked_graph",
        "reference_corpus_eligible_for_training": False,
        "excluded": sorted(TALK_DERIVED),
        "builds_required": builds,
        "split_rule": "fixed per topic by sha256 before variants; all asks of a topic share a split",
        "files": files, "skipped": skipped,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v["records"] for k, v in files.items()}), f"skipped {len(skipped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
