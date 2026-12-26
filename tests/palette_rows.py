"""The Commands rows, read without Qt.

``tool_palette`` imports PySide for its widget, and a stock runner has none. The rows come
from one plain function in it, so this runs that function and the names it needs, taken from
the file itself. Without Qt the three Ask rows are missing: they live in the panel's own module.
``test_5111_dead_ends`` compares the result with the real function where Qt is there.
"""
import ast
from pathlib import Path

from synapse.panel import command_palette

SOURCE = Path(command_palette.__file__).with_name("tool_palette.py")


def _defined(node):
    if isinstance(node, ast.FunctionDef):
        return {node.name}
    if isinstance(node, ast.Assign):
        return {target.id for target in node.targets if isinstance(target, ast.Name)}
    if isinstance(node, ast.Try):       # an import with a fallback
        return {alias.asname or alias.name for part in node.body if isinstance(part, ast.ImportFrom)
                for alias in part.names}
    return set()


def load_rows():
    body = ast.parse(SOURCE.read_text(encoding="utf-8")).body
    keep, wanted = [], {"_load_entries"}
    while True:
        more = [node for node in body if node not in keep and _defined(node) & wanted]
        if not more:
            break
        keep += more
        wanted |= {part.id for node in more for part in ast.walk(node) if isinstance(part, ast.Name)}
    names = {"__name__": "synapse.panel.tool_palette", "__package__": "synapse.panel"}
    exec(compile(ast.Module([node for node in body if node in keep], []), str(SOURCE), "exec"), names)
    return names["_load_entries"]()
