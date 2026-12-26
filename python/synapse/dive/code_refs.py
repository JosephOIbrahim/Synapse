"""Which settings and nodes a piece of code or an expression really reads.

    read(text, language) -> Code        language: VEX, HSCRIPT or PYTHON
    written(parm) -> [Text]             the code and the expressions one setting holds, with their language

A name in a comment, or in a text that is only printed, is not a reading. A reading that sits in a
branch, a function or behind a return may never run, and says so. A path is given
as it is written, for the caller to look up from the node that holds the code. Nothing is worked out.
"""
from __future__ import annotations

import ast
import io
import re
import textwrap
import tokenize
from dataclasses import dataclass, field
from typing import Any, List, Optional, Tuple

from .walk import ask, type_name

VEX, HSCRIPT, PYTHON = "vex", "hscript", "python"
# Settings that hold code.
CODE = {"snippet", "vexsnippet", "python", "code", "pythoncode", "vex_code", "script", "kernelcode"}

# How each language reads a setting by its path.
_CH = re.compile(r"ch(?:s|f|i|v|p|u|2|3|4|3x3|4x4|ramp|rampderiv|dict|id|expr|exprf|exprt|sraw|sop|soplist)?")
_PY_PARM = {"parm", "parmTuple", "evalParm", "evalParmTuple", "ch", "chs"}
_CONTROL = {"if", "while", "for", "foreach"}
_WORTH_READING = re.compile(r"ch\w*\s*\(|parm|Parm|op:|node\s*\(")
_TOKEN = re.compile(r"""(?P<blank>\s+)|(?P<name>[A-Za-z_]\w*)|(?P<number>\d[\w.]*)|(?P<other>&&|\|\||.)""", re.S)
MAY_NOT_RUN = "in a part that may not run"


@dataclass(frozen=True)
class Ref:
    path: str                           # as written, from the node that holds the code
    node: bool = False                  # it names a node and not a setting
    runs: bool = True                   # False: it sits where the code may not get to
    span: Tuple[int, int] = (0, 0)      # where the whole call stands in the text


@dataclass
class Code:
    refs: List[Ref] = field(default_factory=list)
    plain: str = ""                     # the text with its comments blanked out, the same length
    worked_out: bool = False            # it also reads something by a path it puts together

    @property
    def rest(self) -> str:
        """The text without comments and without what ``refs`` already tells."""
        out = self.plain
        for ref in self.refs:
            a, b = ref.span
            out = out[:a] + " " * (b - a) + out[b:]
        return out


def read(text: str, language: str) -> Code:
    if language == PYTHON:
        return _python(text)
    if not _WORTH_READING.search(text):
        return Code(plain=_tokens(text, language)[1])
    return _c_like(text, language)


@dataclass(frozen=True)
class Text:
    text: str
    language: str
    code: bool                          # a whole program, not an expression in a setting


def written(parm: Any) -> List[Text]:
    keys = ask(parm, "keyframes")
    if keys is None:                    # several keys with different expressions: only the current one can be read
        text = str(ask(parm, "rawValue", "") or "")
        return [Text(text, PYTHON if "hou." in text else HSCRIPT, False)] if text.strip() else []
    if keys:
        found = []
        for key in keys:
            if ask(key, "isExpressionSet", False):
                said = str(ask(key, "expressionLanguage", "") or ask(parm, "expressionLanguage", ""))
                found.append(Text(str(ask(key, "expression", "") or ""),
                                  PYTHON if "python" in said.lower() else HSCRIPT, False))
        return found
    text, name = ask(parm, "unexpandedString"), parm.name().lower()
    if not isinstance(text, str) or not text.strip():
        return []
    if name in CODE:
        python = "python" in name or "python" in type_name(parm.node())
        return [Text(text, PYTHON if python else HSCRIPT if name == "script" else VEX, True)]
    return [Text(piece, HSCRIPT, False) for piece in pieces(text)]


def pieces(text: str) -> List[str]:
    """The expressions a text setting holds between backticks."""
    return re.findall(r"`([^`]*)`", text)


def only_in_a_comment(reader: Any, parm: Any) -> bool:
    """Houdini lists ``reader`` as a follower of ``parm``, but its text names it in a comment alone."""
    texts = [(t.text, read(t.text, t.language)) for t in written(reader)]
    return any(parm.name() in raw for raw, _ in texts) and not any(parm.name() in code.plain for _, code in texts)


# ------------------------------------------------------------------ VEX and HScript


def _string_end(text: str, at: int) -> int:
    """Just past the closing quote. Between backticks a quote belongs to the expression there."""
    quote, i, ticks = text[at], at + 1, False
    while i < len(text):
        if text[i] == "`":
            ticks = not ticks
        elif text[i] == "\\":
            i += 1
        elif text[i] == quote and not ticks:
            return i + 1
        i += 1
    return len(text)


def _comment_end(text: str, at: int, language: str) -> int:
    """Past the comment that starts here, or ``at`` when none does."""
    if language == HSCRIPT:
        starts = text[at] == "#"
    elif text.startswith("/*", at):
        end = text.find("*/", at + 2)
        return len(text) if end < 0 else end + 2
    else:
        starts = text.startswith("//", at)
    if not starts:
        return at
    end = text.find("\n", at)
    return len(text) if end < 0 else end


def _tokens(text: str, language: str) -> Tuple[list, str]:
    """([(kind, text, start, end)], the text without comments). Kinds: name, number, text, line (a
    preprocessor line) and other."""
    found, plain, at = [], list(text), 0
    while at < len(text):
        end = _comment_end(text, at, language)
        if end > at:
            plain[at:end] = [c if c == "\n" else " " for c in text[at:end]]
        elif text[at] in "\"'":
            end = _string_end(text, at)
            found.append(("text", text[at + 1:end - 1], at, end))
        elif language == VEX and text[at] == "#" and not text[text.rfind("\n", 0, at) + 1:at].strip():
            end = at
            while True:                 # a line that ends in a backslash goes on
                end = text.find("\n", end + 1)
                if end < 0 or not text[:end].rstrip(" \t\r").endswith("\\"):
                    break
            end = len(text) if end < 0 else end
            found.append(("line", text[at:end], at, end))
        else:
            hit = _TOKEN.match(text, at)
            end = hit.end()
            if hit.lastgroup != "blank":
                found.append((hit.lastgroup, hit.group(), at, end))
        at = end
    return found, "".join(plain)


class _Place:
    """Follows braces and branches while the tokens go by, to say whether a place always runs."""

    def __init__(self):
        self.round, self.blocks, self.before = 0, [], []
        self.header: List[int] = []     # round-bracket depth of each open if (...), for (...)
        self.branch = self.leaving = self.left = False
        self.gates: List[bool] = []     # preprocessor conditions: True while what they hold is dead for sure

    @property
    def runs(self) -> bool:
        return not (set(self.blocks) - {"all"} or self.branch or self.left or self.gates)

    @property
    def dead(self) -> bool:
        return any(self.gates)

    def line(self, text: str) -> None:
        word = re.match(r"#\s*(\w+)\s*(.*)", text, re.S)
        word, rest = (word.group(1), word.group(2).strip()) if word else ("", "")
        if word in ("if", "ifdef", "ifndef"):
            self.gates.append(word == "if" and rest == "0")
        elif word in ("else", "elif") and self.gates:
            self.gates[-1] = False
        elif word == "endif" and self.gates:
            self.gates.pop()

    def token(self, kind: str, text: str) -> None:
        if kind == "name":
            if text in _CONTROL:
                self.header.append(self.round)
            elif text in ("else", "do"):
                self.branch = True
            elif text in ("return", "break", "continue") and "function" not in self.blocks:
                self.leaving = True
        elif text == "(":
            self.round += 1
        elif text == ")":
            self.round = max(self.round - 1, 0)
            if self.header and self.header[-1] == self.round:
                self.header.pop()
                self.branch = True
        elif text == "{":
            # an expression over several lines is one pair of braces around everything
            self.blocks.append("all" if not self.before else "function" if self._defines() else "block")
            self.branch = False
        elif text == "}" and self.blocks:
            self.blocks.pop()
            self.branch = False
        elif text in ("?", "&&", "||"):
            self.branch = True
        elif text == ";" and not self.round:
            self.branch = False
            self.left = self.left or self.leaving
        self.before = self.before[-200:] + [(kind, text)]

    def _defines(self) -> bool:
        """Whether the brace opens a function: "float bump(float x) {"."""
        words, depth, i = self.before, 0, len(self.before) - 1
        if i < 0 or words[i][1] != ")":
            return False
        while i >= 0:
            depth += {")": 1, "(": -1}.get(words[i][1], 0)
            i -= 1
            if not depth:
                break
        return i >= 1 and words[i][0] == "name" and words[i][1] not in _CONTROL


def _c_like(text: str, language: str) -> Code:
    tokens, plain = _tokens(text, language)
    code, place = Code(plain=plain), _Place()
    for i, (kind, word, start, end) in enumerate(tokens):
        if kind == "line":
            place.line(word)
            if _CH.search(word) and re.search(r"\bch\w*\s*\(", word):
                code.worked_out = True          # a macro: where it ends up isn't followed
            continue
        if not place.dead:
            if kind == "name" and _CH.fullmatch(word) and _is(tokens, i + 1, "("):
                _call(tokens, i, code, place.runs, start)
            elif kind == "text":
                if word.startswith("op:"):
                    if re.fullmatch(r"[\w./-]+", word[3:]) and not _is(tokens, i + 1, "+"):
                        code.refs.append(Ref(word[3:], True, place.runs, (start, end)))
                    else:
                        code.worked_out = True
                if "`" in word:
                    _nested(word, code, place.runs)
        place.token(kind, word)
    return code


def _is(tokens: list, i: int, text: str) -> bool:
    return i < len(tokens) and tokens[i][1] == text and tokens[i][0] == "other"


def _call(tokens: list, i: int, code: Code, runs: bool, start: int) -> None:
    """ch("../a/b"), with the whole path in quotes. Anything else is worked out when it runs."""
    j, path = i + 2, ""
    if _is(tokens, j, ")"):
        return
    while j < len(tokens) and tokens[j][0] == "text":       # "a" "b" side by side are one text
        path += tokens[j][1]
        j += 1
    if j > i + 2 and "`" not in path and "$" not in path and (_is(tokens, j, ",") or _is(tokens, j, ")")):
        code.refs.append(Ref(path, False, runs, (start, tokens[j - 1][3])))
    else:
        code.worked_out = True


def _nested(text: str, code: Code, runs: bool) -> None:
    for piece in pieces(text):
        inner = read(piece, HSCRIPT)
        code.refs += [Ref(r.path, r.node, r.runs and runs) for r in inner.refs]
        code.worked_out = code.worked_out or inner.worked_out


# ------------------------------------------------------------------ Python


def _python(text: str) -> Code:
    plain = _without_comments(text)
    if not _WORTH_READING.search(plain):
        return Code(plain=plain)
    try:
        tree = ast.parse(textwrap.dedent(text).strip())
    except (SyntaxError, ValueError):   # it doesn't run either, or it isn't Python
        return Code(plain=plain, worked_out=True)
    finder = _Python(plain)
    finder.block(tree.body, True)
    return finder.code


def _without_comments(text: str) -> str:
    """Comments and texts that stand alone (what docstrings are) blanked out."""
    out, lines = list(text), [0]
    for line in text.splitlines(True):
        lines.append(lines[-1] + len(line))
    fresh = True
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            alone = token.type == tokenize.STRING and fresh and \
                text[lines[token.end[0] - 1] + token.end[1]:].split("\n", 1)[0].split("#")[0].strip() == ""
            if token.type == tokenize.COMMENT or alone:
                a, b = (lines[row - 1] + col for row, col in (token.start, token.end))
                out[a:b] = [c if c == "\n" else " " for c in text[a:b]]
            fresh = token.type in (tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT) or \
                fresh and token.type in (tokenize.NL, tokenize.COMMENT, tokenize.STRING)
    except (tokenize.TokenError, SyntaxError, IndexError):
        pass                            # what came before the fault is blanked; the rest stays
    return "".join(out)


class _Python:
    """Walks the statements in order. A node is written as the path that leads to it from here."""

    def __init__(self, plain: str):
        self.code = Code(plain=plain)
        self.names: dict = {}           # variable -> path of the node it holds, None when it changes
        self.left = False

    def block(self, body: list, runs: bool) -> None:
        for statement in body:
            self.statement(statement, runs and not self.left)

    def statement(self, node: Any, runs: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            left = self.left
            self.block(node.body, False)
            self.left = left
            return
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            self.names[name] = None if name in self.names else self.place(node.value)
        for name, value in ast.iter_fields(node):
            inner = name in ("body", "orelse", "handlers", "finalbody", "cases") and \
                not isinstance(node, (ast.With, ast.AsyncWith))
            for part in value if isinstance(value, list) else [value]:
                if isinstance(part, ast.stmt):
                    self.statement(part, runs and not inner)
                elif isinstance(part, ast.AST):
                    self.value(part, runs and not inner)
        if isinstance(node, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
            self.left = True

    def value(self, node: Any, runs: bool) -> None:
        if isinstance(node, ast.stmt):
            return self.statement(node, runs)
        if isinstance(node, ast.Call):
            self.call(node, runs)
        first = isinstance(node, ast.BoolOp)
        for name, value in ast.iter_fields(node):
            for i, part in enumerate(value if isinstance(value, list) else [value]):
                if isinstance(part, ast.AST):
                    maybe = first and i > 0 or isinstance(node, ast.IfExp) and name != "test" or \
                        isinstance(node, (ast.Lambda, ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp,
                                          ast.ExceptHandler, ast.match_case))
                    self.value(part, runs and not maybe)

    def call(self, node: ast.Call, runs: bool) -> None:
        name = node.func.attr if isinstance(node.func, ast.Attribute) else \
            node.func.id if isinstance(node.func, ast.Name) else ""
        if name == "node" and isinstance(node.func, ast.Attribute):
            path = self.place(node)
            if path is None:
                self.code.worked_out = True
            elif path:
                self.code.refs.append(Ref(path, True, runs))
        elif name in _PY_PARM and node.args:
            home = self.place(node.func.value) if isinstance(node.func, ast.Attribute) else ""
            path = _text(node.args[0])
            if home is None or path is None:
                self.code.worked_out = True
            else:
                self.code.refs.append(Ref(_join(home, path), False, runs))

    def place(self, node: Any) -> Optional[str]:
        """The path of the node an expression gives: "" for the one that holds the code, None when it
        can't be read off."""
        if isinstance(node, ast.Name):
            return "" if node.id == "hou" else self.names.get(node.id)
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "kwargs":
            return "" if _text(node.slice) == "node" else None
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            return None
        if node.func.attr == "pwd" and not node.args:
            return ""
        home = self.place(node.func.value)
        if home is None:
            return None
        if node.func.attr == "parent" and not node.args:
            return _join(home, "..")
        if node.func.attr == "node" and node.args:
            path = _text(node.args[0])
            return None if path is None else _join(home, path)
        return None


def _join(home: str, path: str) -> str:
    return path if path.startswith("/") or not home else f"{home.rstrip('/')}/{path}"


def _text(node: Any) -> Optional[str]:
    """A text that is written out whole, or in pieces that are."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        one, two = _text(node.left), _text(node.right)
        return None if one is None or two is None else one + two
    return None
