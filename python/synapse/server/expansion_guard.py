"""Preflight for values written to Houdini's expanding string parameters.

Shared by MCP and live commands, including composite batches. This is a
refusal boundary, separate from encoding data inside generated Python. A raw
string parameter has no Python decoder, so encoding its contents would change
the artist's data. Never repair an ambiguous value by silently rewriting it.
One value isn't ambiguous: a whole Windows file path, as Explorer copies it.
Houdini writes the same path with forward slashes, so it gets them.
"""
import json
import re

from ..core.aliases import resolve_param
from ..core.protocol import normalize_command_type

# These commands carry their data through parm_code only. reference_usd also
# writes plain filepath and primpath parameters, so it is not in this set.
_ENCODED = frozenset({
    "set_usd_attribute", "set_usd_primvar", "create_usd_prim", "modify_usd_prim",
    "manage_variant_set", "manage_collection", "configure_light_linking",
    "set_payload_loadstate", "create_point_instancer", "configure_render_passes",
})
# Notes and explicitly requested Python are not Houdini string parameters.
_NON_PARM = frozenset({
    "execute_python", "write_report", "memory_write", "add_memory", "decide",
    "hda_set_help",
})
_LOCATION_TOKEN = re.compile(
    r"\$(?:(?:HIPNAME|HIP|JOB|F[0-9]*)(?![A-Za-z0-9_])|\{(?:HIPNAME|HIP|JOB|F[0-9]*)\})")
_MAX_DEPTH = 32


_MARK_NAMES = {"`": "Backtick", "$(": "Dollar sign then (", "\\": "Backslash", "\0": "Null character"}
_MARK = re.compile("|".join(re.escape(mark) for mark in _MARK_NAMES))


# A drive letter or a share, then nothing that a file path can't hold ("<UDIM>" is Houdini's).
_WINDOWS_PATH = re.compile(r"""(?:[A-Za-z]:\\|\\\\[^\\/\s]+\\)[^\x00-\x1f`"|?*:]*""")
# What stands in these is shown to people, so it stays as it was written.
_SHOWN = frozenset({"text", "label", "comment", "description", "content", "name"})


def _slashes(value, depth, field=""):
    if depth > _MAX_DEPTH or field in _SHOWN:
        return value
    if isinstance(value, str):
        return value.replace("\\", "/") if _WINDOWS_PATH.fullmatch(value) else value
    if isinstance(value, dict):
        new = {key: _slashes(item, depth + 1, key) for key, item in value.items()}
        return new if any(new[key] is not value[key] for key in new) else value
    if isinstance(value, list):
        items = [_slashes(item, depth + 1, field) for item in value]
        return items if any(a is not b for a, b in zip(items, value)) else value
    return value


def forward_slashes(command, payload, read_only, depth=0):
    """The payload with each whole Windows path written as Houdini writes it; the caller's own stays as it is."""
    command = normalize_command_type(command)
    if not isinstance(payload, dict) or depth > _MAX_DEPTH or command in read_only or command in _NON_PARM or command in _ENCODED:
        return payload
    if command != "batch_commands":
        return _slashes(payload, 0)
    steps = payload.get("commands")
    if not isinstance(steps, list):
        return payload
    return {**payload, "commands": [
        {**step, "payload": forward_slashes(step["type"], step["payload"], read_only, depth + 1)}
        if isinstance(step, dict) and isinstance(step.get("type"), str) and "payload" in step else step for step in steps]}


def _refusal(mark, field, is_key):
    # The longest tool prefix leaves 40 characters on the panel status line.
    prefix = _MARK_NAMES[mark] + (" in a key of " if is_key else " in ")
    field = " ".join(field.split())
    room = 40 - len(prefix) - 1  # Include the period when shortening a path.
    if len(field) > room:
        field = "…" + field[-(room - 1):]
    if not field:
        field = "the value"
    return (f"{prefix}{field}. Houdini could expand it. Use plain values and "
            "forward slashes in paths. No command was sent.")


def check_value(value, depth=0, *, field="", is_key=False):
    """Reject expression delimiters and escapes, including in nested maps."""
    if depth > _MAX_DEPTH:
        raise ValueError("The request is too deeply nested to check for Houdini expansion.")
    if isinstance(value, str):
        hit = _MARK.search(value)
        if hit:
            raise ValueError(_refusal(hit.group(), field, is_key))
    elif isinstance(value, dict):
        for key, item in value.items():
            # Validate a key before including it in a child field path.
            check_value(key, depth + 1, field=field, is_key=True)
            child = field
            if isinstance(key, str) and key:
                child = f"{field}.{key}" if field else key
            check_value(item, depth + 1, field=child)
    elif isinstance(value, (tuple, list)):
        for index, item in enumerate(value):
            child = f"{field}[{index}]" if field and not is_key else field
            check_value(item, depth + 1, field=child, is_key=is_key)


def _location(value):
    if value is not None:
        check_value(value)
        if not isinstance(value, str) or "$" in _LOCATION_TOKEN.sub("", value):
            raise ValueError("Use a plain Houdini path with forward slashes. "
                             "Only $HIP, $HIPNAME, $JOB and frame tokens are supported.")


def check_shot(shot, layer_dir):
    if shot is not None and (not isinstance(shot, str)
                             or not re.fullmatch(r"[A-Za-z0-9_-]+", shot)):
        raise ValueError("Use a simple shot name with letters, digits, underscores or hyphens.")
    _location(layer_dir)


def _multi_shot(payload):
    # The existing generator quotes JSON as one literal. On a host exposing
    # its Python parameter, even quoted escapes could be expanded before
    # Python sees them. Check keys, overrides and the template as well.
    shots = resolve_param(payload, "shots", required=False)
    encoded = json.dumps(shots, ensure_ascii=True, allow_nan=False, sort_keys=True)
    if any(mark in encoded for mark in ("$", "\\", "'", "`")):
        raise ValueError("Use plain shot data without Houdini expressions or quoted escapes.")
    pattern = resolve_param(payload, "camera_pattern", required=False)
    if pattern is not None and (not isinstance(pattern, str) or not re.fullmatch(
            r"(?:[A-Za-z0-9_./: -]|\{shot\})+", pattern)):
        raise ValueError("Use a plain camera path with an optional {shot} placeholder.")


def check_command(command, payload, read_only, depth=0):
    """Check the whole batch before the first step and each individual invocation."""
    if depth > _MAX_DEPTH:
        raise ValueError("The batch is too deeply nested to check for Houdini expansion.")
    command = normalize_command_type(command)
    if command in read_only or command in _NON_PARM or command in _ENCODED:
        return
    if not isinstance(payload, dict):
        check_value(payload)
        return
    if command == "batch_commands":
        steps = payload.get("commands")
        if isinstance(steps, list):
            for step in steps:
                if isinstance(step, dict) and isinstance(step.get("type"), str):
                    check_command(step["type"], step.get("payload"), read_only, depth + 1)
        return  # malformed entries still receive the batch handler's own errors
    if command in ("solaris_shotsetup_karma_xpu", "shot_render_ready"):
        check_shot(resolve_param(payload, "shot", required=False),
                   resolve_param(payload, "layer_dir", required=False))
        if command == "solaris_shotsetup_karma_xpu":
            # The reason lives solely in the encoded provenance data.
            payload = {k: v for k, v in payload.items() if k != "reason"}
    if command in ("tops_render_sequence", "tops_multi_shot"):
        _location(resolve_param(payload, "output_dir", required=False))
    check_value(payload)
    if command == "tops_multi_shot":
        _multi_shot(payload)
