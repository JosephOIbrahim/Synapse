"""The parm_code helper, on stock Python.

Houdini expands a code-bearing parm (``$``, ``${}``, backticks, backslash
escapes) before Python runs it. The live proof that the generated code arrives
byte-equal is tests/test_parm_code_live.py (hython); this file pins the encoder.
"""

from __future__ import annotations

import ast

import pytest

from synapse.core import parm_code as pc

PAYLOADS = {
    "dollar": "A$HIPB",
    "brace": "A${F}B",
    "backtick": "A`1+1`B",
    "backslash": "A\\\\B",
    "hex_escape": "A\\x41B",
    "quote": "A'B\"C",
    "newline": "A\nB",
    "triple": "'''\"\"\"",
    "unicode": "café — \U0001f600",
    # Chosen so the base64 literal holds '+' and '/' (the two base64
    # characters that are not letters or digits).
    "b64_plus_slash": ">>>???",
    "b64_nonascii": "\u00ff\u00fb >>>???",
}

B64_KEYS = ("b64_plus_slash", "b64_nonascii")


def _b64_literal(code: str) -> str:
    import re
    match = re.search(r"b64decode\('([A-Za-z0-9+/=]*)'\)", code)
    assert match, code
    return match.group(1)


@pytest.mark.parametrize("key", B64_KEYS)
def test_a_literal_with_plus_and_slash_round_trips(key):
    code = pc.parm_code("seen = ARGS['v']", {"v": PAYLOADS[key]})
    literal = _b64_literal(code)
    assert "+" in literal and "/" in literal, literal
    assert _run(code)["seen"] == PAYLOADS[key]
    assert pc.parm_code_args(code) == {"v": PAYLOADS[key]}


def _run(code: str) -> dict:
    ns: dict = {}
    exec(compile(code, "<parm>", "exec"), ns)
    return ns


@pytest.mark.parametrize("key", sorted(PAYLOADS))
def test_encoded_text_has_no_expanding_character(key):
    code = pc.parm_code("seen = ARGS['v']", {"v": PAYLOADS[key]})
    for mark in ("$", "`", "\\"):
        assert mark not in code
    assert PAYLOADS[key] not in code or PAYLOADS[key].isalnum()


@pytest.mark.parametrize("key", sorted(PAYLOADS))
def test_decode_round_trips(key):
    code = pc.parm_code("seen = ARGS['v']", {"v": PAYLOADS[key]})
    assert _run(code)["seen"] == PAYLOADS[key]


def test_all_payloads_and_structures_round_trip():
    values = {"payloads": dict(PAYLOADS), "list": [1, 2.5, None, True, "x"],
              "nested": {"a": [["/p", 1]]}}
    code = pc.parm_code("seen = ARGS", values)
    assert _run(code)["seen"] == values
    assert pc.parm_code_args(code) == values


def test_tuples_come_back_as_lists():
    assert _run(pc.parm_code("seen = ARGS['t']", {"t": (1, 2)}))["seen"] == [1, 2]


def test_encoder_alphabet_is_base64_only():
    text = pc.encode_values({"v": "".join(PAYLOADS.values())})
    assert set(text) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=")


@pytest.mark.parametrize("bad", ["x = '$HIP'", "x = `1`", "x = '\\n'", "# a \\ comment"])
def test_static_template_with_expanding_character_is_refused(bad):
    with pytest.raises(ValueError, match="Houdini would expand"):
        pc.parm_code(bad, {"v": 1})
    with pytest.raises(ValueError, match="Houdini would expand"):
        pc.parm_code("x = 1", {"v": 1}, preamble=bad)
    with pytest.raises(ValueError, match="Houdini would expand"):
        pc.check_unexpanded(bad)


def test_preamble_comes_first_and_values_none_writes_no_args():
    code = pc.parm_code("x = 1", None, preamble="# head")
    assert code == "# head\nx = 1\n"
    assert pc.parm_code_args(code) is None
    code = pc.parm_code("x = ARGS['a']", {"a": 1}, preamble="# head")
    assert code.startswith("# head\n")
    assert pc.parm_code_args(code) == {"a": 1}


def test_output_is_valid_python():
    ast.parse(pc.parm_code("seen = ARGS['v']", {"v": PAYLOADS["quote"]}))


def test_non_json_value_raises():
    with pytest.raises(TypeError):
        pc.parm_code("x = 1", {"v": object()})


def test_parm_code_args_ignores_foreign_text():
    assert pc.parm_code_args("print(1)\n") is None
    assert pc.parm_code_args(None) is None
