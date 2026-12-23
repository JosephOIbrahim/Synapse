"""Saved networks by prompt: what the question lists, and the same calls the window makes."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
_MOST = 8
MOVED = "The selection changed since the question, so nothing was saved. Select the nodes and ask again."


def service(panel):
    from synapse.host.saved_networks import SavedNetworkService
    if getattr(panel, "_prompt_saved", None) is None:
        panel._prompt_saved = getattr(panel, "_recipe_service", None) or SavedNetworkService()
    return panel._prompt_saved


def _find(panel, name: str):
    """The saved network the artist named, as it is on disk now."""
    from synapse.panel.prompt_world import _saved
    found = _saved().get(name)
    return service(panel).inspect(*found) if found else None


def _needs(record) -> list[str]:
    items = record["snapshot"].get("dependencies", [])
    lines = ["- %s, %s: %s" % (i["kind"], i["status"], i["value"]) for i in items[:_MOST]]
    return lines + (["- and %d more" % (len(items) - _MOST)] if len(items) > _MOST else [])


def plan(panel, q) -> tuple[str, str]:
    """``(what the question says, why it can't be asked)``: one of them is empty."""
    if q.action == "network_save":
        nodes = q.values.get("nodes") or ()
        if not nodes:
            return "", "Select the Solaris nodes to save first, then ask again."
        if q.asks:
            return "", ""
        old = _find(panel, q.values["name"])
        names = ", ".join(p.rsplit("/", 1)[-1] for p in nodes[:_MOST]) + (" and %d more" % (len(nodes) - _MOST) if len(nodes) > _MOST else "")
        lines = ["Save %d selected node%s to your library as %s%s? %s" % (
            len(nodes), "" if len(nodes) == 1 else "s", q.values["name"],
            ", version %d" % (old["version"] + 1) if old else "", names)]
        if old:
            lines.append("Earlier versions are kept.")
        if q.values.get("tags"):
            lines.append("Tags: " + ", ".join(q.values["tags"]))
        return "\n".join(lines), ""
    if q.asks:
        return "", ""
    record = _find(panel, q.values["saved"])
    if record is None:
        return "", "%s is not in your library any more. Nothing was inserted." % q.values["saved"]
    panel._prompt_insert = (record["recipe_id"], record["version"])
    needs = _needs(record)
    lines = ["Insert %s, version %d, as a new subnet in /stage? %d nodes, saved in Houdini %s." % (
        record["name"], record["version"], len(record["snapshot"]["nodes"]), record["snapshot"]["houdini"])]
    lines += ["It depends on:", *needs] if needs else ["It lists no outside files."]
    return "\n".join(lines), ""


def do(panel, action: str, values: dict) -> str:
    from synapse.recipes.library import LibraryError
    try:
        said = {"network_find": _list, "network_save": _save, "network_insert": _insert}[action](panel, values)
    except LibraryError as exc:
        return str(exc)
    dialog = getattr(panel, "_saved_recipes_dialog", None)
    if dialog is not None and action == "network_save":
        dialog.refresh()
    return said


def _list(panel, values: dict) -> str:
    found, problems = service(panel).search(values["words"])
    if not found:
        return "No saved network matches \u201c%s\u201d.%s" % (
            values["words"], " %d could not be read." % len(problems) if problems else "")
    lines = ["%s, version %d, %d nodes%s" % (
        r["name"], r["version"], len(r["snapshot"]["nodes"]), ", tags: " + ", ".join(r["tags"]) if r["tags"] else "")
        for r in found[:_MOST]]
    if len(found) > _MOST:
        lines.append("and %d more. Open saved networks to see them all." % (len(found) - _MOST))
    return "\n".join(lines)


def _save(panel, values: dict) -> str:
    lib = service(panel)
    identities = lib.selection_identity()
    if sorted(path for _, path in identities) != sorted(values["nodes"]):
        return MOVED
    old = _find(panel, values["name"])
    kept = lib.save_identity(
        name=old["name"] if old else values["name"],
        tags=list(values.get("tags") or (old["tags"] if old else ())), notes=old["notes"] if old else "",
        recipe_id=old["recipe_id"] if old else None, identities=identities, source_scene=lib.scene_path(), reason="Prompt")
    said = "Saved %s, version %d, to your library." % (kept["name"], kept["version"])
    try:
        lib.record_notice({"status": "saved", "message": said})
    except Exception as exc:  # noqa: BLE001 -- the save itself is done
        logger.warning("save not recorded in the scene", exc_info=True)
        said += " The last-result record could not be updated: %s" % exc
    return said


def _insert(panel, values: dict) -> str:
    record = _find(panel, values["saved"])
    if record is None:
        return "%s is not in your library any more. Nothing was inserted." % values["saved"]
    if (record["recipe_id"], record["version"]) != getattr(panel, "_prompt_insert", None):
        return "%s changed since the question, so nothing was inserted. Ask again to see what it needs now." % values["saved"]
    done = service(panel).restore(record["recipe_id"], record["version"], dependencies_reviewed=True)
    return "%s %s" % (done["message"], done["path"])
