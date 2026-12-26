"""A written report on the open scene: what is in it, what is broken and where,
and what was not read.

Plain code does the reading (``deep_look``, every level, locked assets last)
and the writing. No model sees the scene or words a finding, so each line is
something Houdini or a shader check said about a named node. Houdini's own
errors and SYNAPSE's checks are kept apart, because only the first are facts
about the cook.

Read only: nothing is cooked, set or saved. ``gather`` runs on Houdini's main
thread; ``as_html`` and ``chat_text`` are plain text work for any thread.
"""
from __future__ import annotations

import html
import re
from collections import Counter
from typing import Any, Callable, Dict, List, Tuple

from synapse.server import deep_look, deep_path, lost_files, shader_read

NODE_CAP = 100_000
PROBLEM_CAP = 2_000
UNREAD_CAP = 200
TYPE_ROWS = 15
CHAT_ROWS = 5
KIND_NAMES = 3

SAFE_WORDS = "No problems found. That does not show the values or the look are right."


def gather(root: Any, node_issues: Callable[[Any], Dict[str, Any]], scene: Dict[str, Any],
           tick: Callable[[], None] = lambda: None, hou: Any = None) -> Dict[str, Any]:
    """Read everything under ``root``. ``scene`` is the heading: file, build,
    frame range, whether there are unsaved changes."""
    problems: List[Dict[str, Any]] = []
    networks: Dict[str, Counter] = {}
    types: Counter = Counter()
    waiting: List[str] = []
    base = root.path().rstrip("/")
    dropped = 0

    def network_of(path: str) -> str:
        first = path[len(base):].strip("/").split("/")[0]
        return "%s/%s" % (base, first) if first else root.path()

    def seen(node: Any, inside_asset: bool, uncooked: bool) -> None:
        path = node.path()
        if path == root.path():
            return
        row = networks.setdefault(network_of(path), Counter())
        if inside_asset:
            row["inside"] += 1
            return
        if path != network_of(path) or base:
            row["nodes"] += 1
            types[(node.type().category().name(), node.type().name())] += 1
        if uncooked and len(waiting) < UNREAD_CAP:
            waiting.append(path)

    def problem(node: Any, issues: Dict[str, Any]) -> None:
        nonlocal dropped
        if node.path() == "/" and scene.get("new_file"):        # they stay there after File > New
            held = [str(text) for text in issues["errors"] + issues["warnings"]]
            issues = {"errors": [], "warnings": [
                "Houdini holds %s from loading a file in this session. This scene was never saved, so they may be about "
                "a scene that was open before. The first: %s" % (_n(len(held), "message"), _one_line(held[0]))]} if held else issues
        networks.setdefault(network_of(node.path()), Counter())["problems"] += 1
        if len(problems) >= PROBLEM_CAP:
            dropped += 1
            return
        problems.append({"path": node.path(), **issues})

    look = deep_look.Look(root, node_issues, problem, seen=seen, name_cap=UNREAD_CAP, hou=hou)
    look.later(root, None)
    look.below(tick, NODE_CAP)
    houdini, checks = _split(deep_look.rank_issues(problems))
    disk = look._disk
    return {
        "scene": dict(scene, root=root.path()),
        "networks": [{"path": path, "nodes": row["nodes"], "inside_assets": row["inside"],
                      "problems": row["problems"]} for path, row in networks.items()],
        "types": [{"category": cat, "type": name, "count": n}
                  for (cat, name), n in types.most_common(TYPE_ROWS)],
        "type_count": len(types),
        "nodes_read": look.nodes,
        "houdini": houdini,
        "checks": checks,
        "problems_dropped": dropped,
        "unread": {
            "stopped": look.stopped, "from": look.unread,
            "uncooked": look.uncooked, "uncooked_paths": waiting,
            "textures": disk.unchecked, "texture_paths": disk.unchecked_paths[:UNREAD_CAP],
            "quiet_inside_assets": look.quiet_inside,
            "quiet_warnings": look.quiet_warnings,
            "closed": look.closed,
            "closed_line": deep_path.closed_line(look.closed),
            "unreadable": look.unreadable[:UNREAD_CAP],
        },
    }


def _split(problems: List[Dict[str, Any]]) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """One row per message: what Houdini reports, and what the checks found."""
    houdini, checks = [], []
    for issue in problems:
        for level, messages in (("error", issue["errors"]), ("warning", issue["warnings"])):
            for text in messages:
                text = str(text).strip()
                row = {"path": issue["path"], "level": level, "text": text}
                if issue.get("inside_locked_asset"):
                    row["asset"] = issue["inside_locked_asset"]
                if text.startswith(shader_read.CHECK):
                    row["text"] = text[len(shader_read.CHECK):]
                    row["level"] = "check"
                    checks.append(row)
                else:
                    houdini.append(row)
    return houdini, checks


def limits(report: Dict[str, Any]) -> List[str]:
    """What the reading did not cover, one sentence each. Never empty."""
    unread = report["unread"]
    out = []
    if unread["closed"]:
        out.append("Not read: %s." % unread["closed_line"])
    if unread["unreadable"]:
        out.append("Not read: errors on %s." % deep_look.unreadable_line(unread["unreadable"]))
    if unread["stopped"]:
        out.append("Reading stopped at the %s after %s. %s and what follows was not read."
                   % (unread["stopped"], _n(report["nodes_read"], "node"),
                      unread["from"][0] if unread["from"] else "The rest"))
    if unread["uncooked"]:
        out.append("%s not cooked, so a problem there may not show yet."
                   % _n(unread["uncooked"], "node has", "nodes have"))
    if unread["textures"]:
        out.append("%s not looked for on disk." % _n(unread["textures"], "file was",
                                                       "files were"))
    if unread["quiet_inside_assets"]:
        out.append("%s inside locked assets that the assets themselves do not report."
                   % _n(unread["quiet_inside_assets"], "node has an error", "nodes have errors"))
    if unread["quiet_warnings"]:
        out.append("%s inside locked assets that the assets themselves do not report."
                   % _n(unread["quiet_warnings"], "node has a warning", "nodes have warnings"))
    if report["problems_dropped"]:
        out.append("%s left off this list." % _n(report["problems_dropped"], "more problem was",
                                                 "more problems were"))
    out.append("USD files the scene refers to were not opened, and nothing was rendered.")
    return out


def headline(report: Dict[str, Any]) -> str:
    errors = len({r["path"] for r in report["houdini"] if r["level"] == "error"})
    warnings = len({r["path"] for r in report["houdini"] if r["level"] == "warning"})
    checks = len(report["checks"])
    if not (errors or warnings or checks):
        return _nothing_found(report["unread"])
    parts = []
    if errors:
        parts.append("Houdini reports errors on %s" % _n(errors, "node"))
    if warnings:
        parts.append(("warnings on %s" if errors else "Houdini reports warnings on %s")
                     % _n(warnings, "node"))
    if checks:
        parts.append("SYNAPSE's own checks found %s" % _n(checks, "problem"))
    return "; ".join(parts) + "."


def _nothing_found(unread: Dict[str, Any]) -> str:
    """The headline with no problem to report. It only says so without a
    reservation when everything was read."""
    missed = []
    if unread["closed"]:
        missed.append(unread["closed_line"])
    if unread["unreadable"]:
        missed.append("errors on %s" % deep_look.unreadable_line(unread["unreadable"]))
    if unread["stopped"]:
        missed.append("%s and what follows" % (unread["from"][0] if unread["from"] else "the rest"))
    quiet = unread["quiet_inside_assets"]
    if not (missed or quiet):
        return SAFE_WORDS
    words = "No problems found in what was read."
    if missed:
        words += " Not read: %s." % "; ".join(missed)
    if quiet:
        words += " %s inside locked assets." % _n(quiet, "node has an error", "nodes have errors")
    return words


def scope(report: Dict[str, Any]) -> str:
    return "Read %s, %s." % (_n(report["nodes_read"], "node"),
                             "but not all of the scene" if any(
                                 report["unread"][key] for key in ("stopped", "closed", "unreadable"))
                             else "every level")


def _n(count: int, one: str, many: str = "") -> str:
    return "%s %s" % (format(count, ","), one if count == 1 else many or one + "s")


def chat_text(report: Dict[str, Any], saved_to: str = "") -> str:
    """The short answer for the chat: the count, the first few, the gaps."""
    rows = report["houdini"] + report["checks"]
    parts = ["**%s** %s" % (headline(report), scope(report))]
    if rows:
        kinds = by_kind(rows)
        shown = [_kind_line(kind) for kind in kinds[:CHAT_ROWS]]
        left = sum(map(len, kinds[CHAT_ROWS:]))
        if left:
            shown.append("- %d more in the full report" % left)
        parts.append("\n".join(shown))
    parts.append("Not covered: %s" % " ".join(limits(report)))
    if saved_to:
        parts.append("Full report: `%s`" % saved_to)
    return "\n\n".join(parts)


#: What differs between two messages of one kind: a quoted name, a path, a file, a node type, a number.
_OWN = re.compile(r"""(?<!\w)'[^'\n]{1,200}'(?!\w)|"[^"\n]{1,200}"|`[^`\n]{1,200}`|(?<![\w.$~-])(?:[A-Za-z]:)?[\w.$~-]*(?:[/\\]+[\w.$@<>~#%-]+)+[/\\]?|"""
                  r"""\w+(?:::[\w.]+)+|\b\w+\.[A-Za-z]\w{1,4}\b|\b\w*\d[\w.]*""")
_KEYED = 600                    # characters of a message that are compared by kind, the rest letter by letter
#: A file that can't be read, in Houdini's words or ours. These come first: nothing else may push them out of sight.
_GONE = re.compile(r"(?:unable|failed) to (?:read|open|find|load) (?:\w+ ){0,3}?(?:file|texture|image|cache|picture)|(?:can(?:'t|not| not)|could(?:n't| not)) (?:open|read|find|load) "
                   r"(?:\w+ ){0,3}?(?:file|texture|image|cache|picture|[\"'`]?(?:[A-Za-z]:|\$\w+)?[/\\])|no such file|(?:file|directory|texture)\b.{0,200}(?:not found|n't found|does not exist|doesn't exist|missing)|"
                   r"missing (?:file|texture)", re.I)


def by_kind(rows: List[Dict[str, str]]) -> List[List[Dict[str, str]]]:
    """Rows that say the same about different things together, in the order they came. Missing files first:
    forty load errors of one kind must not push the one file that is gone out of sight."""
    kinds: Dict[Tuple[str, str], List[Dict[str, str]]] = {}
    for row in rows:
        text = row["text"]
        kinds.setdefault((row["level"], " ".join(_OWN.sub("#", text[:_KEYED]).split()) + text[_KEYED:]), []).append(row)
    ours = lost_files.SAYS.partition("%")[0]
    return sorted(kinds.values(), key=lambda kind: 0 if kind[0]["text"].startswith(ours) else 1 if _GONE.search(kind[0]["text"][:_KEYED]) else 2)


def _kind_line(kind: List[Dict[str, str]]) -> str:
    """The first message, and what the others name in its place: another file, another type, another node."""
    first, rest = kind[0], kind[1:]
    line = "- %s: %s" % (first["path"], _one_line(first["text"]))
    if not rest:
        return line
    named, own = [], _OWN.findall(first["text"][:_KEYED])
    for row in rest:
        other = [new for old, new in zip(own, _OWN.findall(row["text"][:_KEYED])) if new != old]
        named.append(" ".join([", ".join(_one_line(o) for o in other[:3]), "on " + row["path"] if row["path"] != first["path"] else ""]).strip())
    named = [n for n in dict.fromkeys(named) if n]
    more = " and %d more" % (len(named) - KIND_NAMES) if len(named) > KIND_NAMES else ""
    return "%s (and %d more like it%s)" % (line, len(rest), ": " + "; ".join(named[:KIND_NAMES]) + more if named else "")


def _one_line(text: str, chars: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= chars else text[:chars - 1] + "…"


_STYLE = """
body{font:16px/1.6 -apple-system,"Segoe UI",Helvetica,Arial,sans-serif;color:#1b1b1b;background:#fff;
max-width:860px;margin:48px auto;padding:0 24px}
h1{font-size:28px;line-height:1.25;margin:0 0 8px}h2{font-size:19px;margin:44px 0 12px}
.quiet{color:#5c5c5c}.lead{font-size:19px;margin:28px 0}
table{border-collapse:collapse;width:100%}th,td{text-align:left;vertical-align:top;padding:8px 16px 8px 0;
border-bottom:1px solid #ddd}td.n,th.n{text-align:right}
li{margin:0 0 14px}code{font:14px/1.5 Consolas,Menlo,monospace;overflow-wrap:anywhere}
@media print{body{margin:0;max-width:none}}
"""


def as_html(report: Dict[str, Any]) -> str:
    """The whole report as one file with no scripts and nothing to download."""
    esc = lambda value: html.escape(str(value))  # noqa: E731
    scene = report["scene"]
    out = ["<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>Scene report: %s</title>"
           "<style>%s</style></head><body>" % (esc(scene.get("name", "")), _STYLE),
           "<h1>Scene report: %s</h1>" % esc(scene.get("name", "")),
           "<p class='quiet'>%s</p>" % "<br>".join(esc(line) for line in _facts(scene)),
           "<p class='lead'><strong>%s</strong> %s</p>" % (esc(headline(report)), esc(scope(report)))]
    for title, rows in (("What Houdini reports", report["houdini"]),
                        ("What SYNAPSE's own checks found", report["checks"])):
        if not rows:
            continue
        out.append("<h2>%s</h2><ol>" % esc(title))
        for row in rows:
            level = "" if row["level"] == "check" else "<strong>%s</strong> " % row["level"].capitalize()
            inside = " <span class='quiet'>(inside the locked asset %s)</span>" % esc(row["asset"]) \
                if row.get("asset") else ""
            out.append("<li>%s<code>%s</code>%s<br>%s</li>" % (level, esc(row["path"]), inside, esc(row["text"])))
        out.append("</ol>")
    out.append("<h2>What was not covered</h2><ul>%s</ul>" % "".join(
        "<li>%s</li>" % esc(line) for line in limits(report)))
    unread = report["unread"]
    closed = [entry[0] for entry in unread["closed"]]
    for title, total, paths in (
            ("Assets not opened", len(closed), closed[:UNREAD_CAP]),
            ("Errors not readable", len(unread["unreadable"]), unread["unreadable"]),
            ("Not read, starting with", len(unread["from"]), unread["from"]),
            ("Not cooked", unread["uncooked"], unread["uncooked_paths"]),
            ("Texture files not looked for", unread["textures"], unread["texture_paths"])):
        if paths:
            more = "<li class='quiet'>and %s more</li>" % format(total - len(paths), ",") if total > len(paths) else ""
            out.append("<details><summary>%s</summary><ul>%s%s</ul></details>" % (
                esc(title), "".join("<li><code>%s</code></li>" % esc(p) for p in paths), more))
    out.append("<h2>What is in the scene</h2><table><tr><th>Network</th><th class='n'>Nodes</th>"
               "<th class='n'>Inside locked assets</th><th class='n'>Problems</th></tr>%s</table>" % "".join(
                   "<tr><td><code>%s</code></td><td class='n'>%s</td><td class='n'>%s</td><td class='n'>%s</td></tr>"
                   % (esc(n["path"]), format(n["nodes"], ","), format(n["inside_assets"], ","), n["problems"])
                   for n in report["networks"]))
    if report["types"]:
        out.append("<h2>Most used node types</h2><table><tr><th>Type</th><th>Context</th><th class='n'>Count</th></tr>"
                   "%s</table>" % "".join(
                       "<tr><td><code>%s</code></td><td>%s</td><td class='n'>%s</td></tr>"
                       % (esc(t["type"]), esc(t["category"]), format(t["count"], ",")) for t in report["types"]))
        if report["type_count"] > len(report["types"]):
            out.append("<p class='quiet'>%s in all.</p>" % _n(report["type_count"], "node type"))
    out.append("</body></html>")
    return "\n".join(out)


def _facts(scene: Dict[str, Any]) -> List[str]:
    out = [scene["file"]] if scene.get("file") else []
    if scene.get("unsaved"):
        out.append("The scene had unsaved changes, so the file on disk may differ.")
    line = ["Houdini %s" % scene["build"]] if scene.get("build") else []
    if scene.get("frames"):
        line.append("frames %s to %s" % tuple("%g" % f for f in scene["frames"]))
    if scene.get("read_at"):
        line.append("read %s" % scene["read_at"])
    if scene.get("root") not in (None, "/"):
        line.append("only %s" % scene["root"])
    return out + ([", ".join(line)] if line else [])
