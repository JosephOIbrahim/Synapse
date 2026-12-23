"""One recipe call from start to finish: check, build, read back, receipt."""
from __future__ import annotations

import logging
from typing import Any, Mapping

from . import engine, library, reader, receipt, surface, values
from .contract import Receipt, Refusal

logger = logging.getLogger(__name__)


def run_call(hou: Any, handler: Any, tool_name: str, tool_input: Any) -> dict | None:
    """The tool result for a recipe call, or None when the call is not one.

    ``ends_turn`` tells the panel that ``receipt_text`` is the closing message
    and the model adds nothing after it. The turn ends when the scene changed or
    may have: a second try then could build twice. After a refusal, or a failure
    that was cleaned up, the model may still ask or correct a value.
    """
    call = surface.parse_call(tool_name, tool_input)
    if call is None:
        return None
    if isinstance(call, Refusal):
        return _answer(receipt.for_refusal("Recipe", call))
    from ..server.main_thread import _SLOW_TIMEOUT, run_on_main
    try:
        return run_on_main(lambda: _run(hou, handler, call, tool_input), timeout=_SLOW_TIMEOUT,
                           label="scene_recipe_call")
    except Exception as exc:  # noqa: BLE001 -- a timeout, or Houdini is gone
        logger.warning("scene recipe %s: %s", call[0], exc)
        title = library.RECIPES[call[0]].title
        if getattr(exc, "started", None) is False:
            return _answer(receipt.for_refusal(title, Refusal(
                "turn.busy", "Houdini was busy, so nothing was built.", "Try again when it is free.")))
        return _answer(receipt.for_lost(title, call[2]))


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
    before = _look(hou)
    built = engine.build(hou, handler, plan, scope=tool_input.get(SCOPE_ARG))
    if built["ok"] is not True:
        return _answer(receipt.for_failure(plan, built))
    results = reader.judge(hou, plan, {})
    display = reader.scene_facts(hou, parent).display
    after = _look(hou) if before is not None and before.complete else None
    whole = after is not None and after.complete
    return _answer(receipt.for_build(plan, built, results, display,
                                     reader.diff(before, after) if whole else None))


def _look(hou):
    """The networks as they are, or None: a receipt can go without it, a build must not fail on it."""
    try:
        return reader.snapshot(hou)
    except Exception:  # noqa: BLE001 -- the receipt says it was not read
        logger.warning("networks not read around a recipe", exc_info=True)
        return None


def _answer(done: Receipt) -> dict:
    status = {"built": "created", "partial": "created"}.get(done.outcome, done.outcome)
    # A refusal or a failure is an error to the worker, which reads "error".
    failed = {"error": done.why} if status in ("refused", "failed") else {}
    return {"status": status, "ends_turn": status == "created" or done.may_remain,
            "nodes_created": [{"id": path.rsplit("/", 1)[-1], "path": path} for path in done.made],
            "display_node": done.display, "receipt": done.to_dict(),
            "receipt_text": receipt.render_text(done), **failed}
