"""One recipe call from start to finish: check, build, read back, receipt."""
from __future__ import annotations

from typing import Any, Mapping

from . import engine, library, reader, receipt, surface, values
from .contract import Receipt, Refusal


def run_call(hou: Any, handler: Any, tool_name: str, tool_input: Any) -> dict | None:
    """The tool result for a recipe call, or None when the call is not one.

    ``ends_turn`` tells the panel that ``receipt_text`` is the closing message
    and the model adds nothing after it. Only a call that built something ends
    the turn: after a refusal the model may still ask, correct a value or use
    another tool.
    """
    call = surface.parse_call(tool_name, tool_input)
    if call is None:
        return None
    if isinstance(call, Refusal):
        return _answer(receipt.for_refusal("Recipe", call))
    from ..server.main_thread import _SLOW_TIMEOUT, run_on_main
    return run_on_main(lambda: _run(hou, handler, call, tool_input), timeout=_SLOW_TIMEOUT,
                       label="scene_recipe_call")


def _run(hou, handler, call, tool_input: Mapping[str, Any]) -> dict:
    from ..core.request_scope import SCOPE_ARG
    recipe_id, raw, parent = call
    recipe = library.RECIPES[recipe_id]
    checked = values.validate(recipe, raw)
    if isinstance(checked, Refusal):
        return _answer(receipt.for_refusal(recipe.title, checked))

    def named(kind):
        return [checked[s.name] for s in recipe.slots if s.kind == kind and checked.get(s.name)]

    facts = reader.scene_facts(hou, parent, prim_paths=named("prim_path"), sources=named("node_path"))
    plan = recipe.prepare(facts, checked)
    if isinstance(plan, Refusal):
        return _answer(receipt.for_refusal(recipe.title, plan))
    built = engine.build(hou, handler, plan, scope=tool_input.get(SCOPE_ARG))
    if built["ok"] is not True:
        return _answer(receipt.for_failure(plan, built))
    results = reader.judge(hou, plan, {})
    display = reader.scene_facts(hou, parent).display
    return _answer(receipt.for_build(plan, built, results, display))


def _answer(done: Receipt) -> dict:
    status = {"built": "created", "partial": "created"}.get(done.outcome, done.outcome)
    # A refusal or a failure is an error to the worker, which reads "error".
    failed = {"error": done.why} if status in ("refused", "failed") else {}
    return {"status": status, "ends_turn": status == "created",
            "nodes_created": [{"id": path.rsplit("/", 1)[-1], "path": path} for path in done.made],
            "display_node": done.display, "receipt": done.to_dict(),
            "receipt_text": receipt.render_text(done), **failed}
