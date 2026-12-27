"""Code for a code-bearing Houdini parm, with caller values carried as data.

Houdini expands a code-bearing string parm before the language runs it
(hython probe, 22.0.400 and 22.0.429: the Python Script LOP ``python`` parm,
the Python SOP ``python`` parm and the wrangle ``snippet`` parm):

- ``$HIP`` is replaced and ``${F}`` becomes the frame;
- a backtick expression is evaluated, so ```1+1``` becomes ``2``;
- ``\\\\`` becomes ``\\`` and ``\\x41`` becomes ``A``, so a ``repr()``'d
  quote turns into a syntax error.

So ``repr()`` does not keep a caller's value inert in such a parm, and a
backtick in a value runs an HScript expression before Python sees the text.

:func:`parm_code` is the one way SYNAPSE writes Python into such a parm.
Every caller value travels in one base64 literal of JSON that the code decodes
when it runs; base64 uses only ``A-Z a-z 0-9 + / =``, none of which Houdini
expands. Nothing built from caller text appears in the code outside that
literal. The finished text is then refused if it holds a backslash, a dollar
sign or a backtick anywhere, so SYNAPSE's own template text is held to the
same rule: what is written is what runs.

``repr()`` stays correct where code goes straight to Python ``exec``
(``execute_python``, recipes): no parm is involved there.

Pure Python, no ``hou``.
"""

from __future__ import annotations

import base64
import json
import re
from typing import Any, Mapping, Optional

__all__ = ["EXPANDED_BY_HOUDINI", "ARGS_NAME", "parm_code", "parm_code_args",
           "encode_values", "check_unexpanded", "refuse_backticks"]

#: Characters Houdini rewrites in a code-bearing string parm before the code
#: runs. None of them may appear in text SYNAPSE writes into such a parm.
EXPANDED_BY_HOUDINI = ("\\", "$", "`")

#: The name the decoded values are bound to in the generated code.
ARGS_NAME = "ARGS"

_IMPORT_LINE = "import base64 as _synapse_b64, json as _synapse_json"
_ARGS_LINE = "%s = _synapse_json.loads(_synapse_b64.b64decode('%%s'))" % ARGS_NAME
_ARGS_RE = re.compile(
    r"^%s = _synapse_json\.loads\(_synapse_b64\.b64decode\('([A-Za-z0-9+/=]*)'\)\)$"
    % ARGS_NAME, re.MULTILINE)


def encode_values(values: Mapping[str, Any]) -> str:
    """The base64 text of ``values`` as JSON. Only ``A-Z a-z 0-9 + / =``.

    Tuples come back as lists. A value JSON cannot carry raises TypeError.
    """
    if not isinstance(values, Mapping):
        raise TypeError("parm_code values must be a mapping, not %s"
                        % type(values).__name__)
    text = json.dumps(dict(values), ensure_ascii=True, allow_nan=True,
                      separators=(",", ":"), sort_keys=True)
    return base64.b64encode(text.encode("ascii")).decode("ascii")


def check_unexpanded(text: str, what: str = "the code") -> str:
    """Return ``text`` unchanged, or raise ValueError if Houdini would rewrite it.

    For text with no caller values in it (an OpenCL kernel, a static script),
    this is the whole rule; :func:`parm_code` applies it to everything it builds.
    """
    if not isinstance(text, str):
        raise TypeError("%s must be text, not %s" % (what, type(text).__name__))
    for mark in EXPANDED_BY_HOUDINI:
        if mark in text:
            line = next(i for i, l in enumerate(text.split("\n"), 1) if mark in l)
            raise ValueError(
                "%s holds %r on line %d, which Houdini would expand before the "
                "code runs" % (what, mark, line))
    return text


def refuse_backticks(value: Any, what: str) -> Any:
    """Return ``value`` unchanged, or raise ValueError if any text in it holds a backtick.

    For a plain value, such as a file path or a name, that goes into a string parm as it is. ``$HIP`` and ``$F4``
    are meant there; Houdini would run whatever stands between two backticks.
    """
    if isinstance(value, str):
        if "`" in value:
            raise ValueError("%s holds a backtick, which Houdini would read as an expression" % what)
    elif isinstance(value, Mapping):
        for key, item in value.items():
            refuse_backticks(item, str(key))
    elif isinstance(value, (list, tuple)):
        for item in value:
            refuse_backticks(item, what)
    return value


def parm_code(body: str, values: Optional[Mapping[str, Any]] = None,
              *, preamble: str = "") -> str:
    """Python for a code-bearing parm: ``preamble``, then ``ARGS``, then ``body``.

    ``body`` and ``preamble`` are SYNAPSE's own static text; they read caller
    values only as ``ARGS[...]``. ``values`` are decoded into the dict ``ARGS``
    when the code runs. ``preamble`` (comment lines, say) comes first so a
    reader of the parm sees it at the top.

    Raises ValueError if the finished text holds a backslash, ``$`` or a
    backtick: a template bug, never a caller's value.
    """
    if not isinstance(body, str) or not isinstance(preamble, str):
        raise TypeError("parm_code body and preamble must be text")
    parts = []
    if preamble:
        parts.append(preamble.rstrip("\n"))
    if values is not None:
        parts.append(_IMPORT_LINE)
        parts.append(_ARGS_LINE % encode_values(values))
    parts.append(body.rstrip("\n"))
    return check_unexpanded("\n".join(parts) + "\n")


def parm_code_args(text: str) -> Optional[dict]:
    """The ``ARGS`` dict a :func:`parm_code` text carries, or None when it has none."""
    if not isinstance(text, str):
        return None
    found = _ARGS_RE.search(text)
    if found is None:
        return None
    try:
        decoded = json.loads(base64.b64decode(found.group(1), validate=True))
        return decoded if isinstance(decoded, dict) else None
    except (ValueError, TypeError):
        return None
