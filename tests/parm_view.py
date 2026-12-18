"""Read code built by synapse.core.parm_code the way older tests read it.

Code for a code-bearing parm carries every caller value in one base64 JSON
literal, decoded as ``ARGS`` when it runs. ``inline_args`` folds the decoded
values back in as ``repr()`` text (``ARGS['k']`` -> ``'value'``) and drops the
two decode lines, so a test can assert what the code does with each value.
The result is for reading only: it is never what Houdini receives.
"""

from __future__ import annotations

import re

from synapse.core.parm_code import parm_code_args

_REF = re.compile(r"ARGS\[(['\"])([A-Za-z0-9_]+)\1\]")


def inline_args(code: str) -> str:
    args = parm_code_args(code)
    if args is None:
        return code
    lines = [line for line in code.split("\n")
             if not line.startswith("import base64 as _synapse_b64")
             and not line.startswith("ARGS = _synapse_json.loads(")]
    text = "\n".join(lines)
    return _REF.sub(lambda m: repr(args[m.group(2)]), text)
