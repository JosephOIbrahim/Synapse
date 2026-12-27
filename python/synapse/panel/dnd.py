"""Native Houdini drag-and-drop helpers for the SYNAPSE panel.

Verified against H21's shipping examples (clonecontrol/model.py, stagemanager
mimedatautils, and help/examples/python_panels/dragdrop.pypanel):
  * node drags carry hou.qt.mimeType.nodePath (TAB-separated node paths), with
    mimeData().text() as the simple fallback the example panel uses;
  * file/image drags carry text/uri-list;
  * the Network Editor is a native C++ pane (no Qt drop target) — you PLACE
    nodes programmatically via the hou.NetworkEditor API, you don't drop onto it.

Pure helpers here are headless-testable; the hou-touching ones are guarded.
"""

import logging

try:
    from PySide6 import QtCore  # noqa: F401  (binding parity with the panel)
except ImportError:  # pragma: no cover - Houdini ships PySide6
    from PySide2 import QtCore  # noqa: F401

logger = logging.getLogger(__name__)


def node_mime_type():
    """The MIME type Houdini uses for node-path drags (GUI-resolved, guarded)."""
    try:
        import hou
        return hou.qt.mimeType.nodePath
    except Exception:
        return "application/sidefx-houdini-node-path"


def extract_node_paths(mime):
    """Node/prim paths from a drag's mime data — node MIME first, text fallback.

    Houdini packs multiple paths TAB-separated in the node MIME; the example
    panel's text() form is comma-separated. We tolerate tab / comma / newline.
    """
    paths = []
    nm = node_mime_type()
    try:
        if mime.hasFormat(nm):
            raw = bytes(mime.data(nm)).decode("utf-8", "ignore")
            paths = raw.replace(",", "\t").replace("\n", "\t").split("\t")
    except Exception:
        pass
    if not paths and mime.hasText():
        txt = mime.text()
        for chunk in txt.replace(",", "\t").replace("\n", "\t").split("\t"):
            paths.append(chunk)
    # node + USD prim paths both start with "/"; keep those.
    return [p.strip() for p in paths if p.strip().startswith("/")]


def extract_files(mime):
    """Local file paths from a text/uri-list drag."""
    try:
        return [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
    except Exception:
        return []


def mime_is_acceptable(mime):
    """True if a drag carries something the panel can use."""
    try:
        if mime.hasUrls() or mime.hasText():
            return True
        return mime.hasFormat(node_mime_type())
    except Exception:
        return False


def _node_at(hou, node_path):
    node = hou.node(node_path)
    if node is None:                    # a line may name a setting: its node is what to show
        parm = hou.parm(node_path)
        if parm is None:                # or write it with a dot, as sphere1.tx
            head, dot, tail = node_path.rpartition(".")
            parm = hou.parm(head + "/" + tail) if dot and "/" not in tail else None
        node = parm.node() if parm is not None else None
    return node


def leads_to_a_node(node_path):
    """Whether a click on this path has a node to show. True where that can't be asked."""
    try:
        import hou
        return _node_at(hou, node_path) is not None
    except Exception:  # noqa: BLE001 -- no Houdini, or not now: the click itself says what it finds
        return True


def show_node(node_path):
    """A click on a node link: go to the node in the network editor.

    Opens the network the node is in, selects it and frames it. It never moves
    the node: until 5.113 this put it under the mouse cursor. Uses an editor that
    is on screen before one in a hidden tab. False when there is nothing to show
    or no editor to show it in (never raises).
    """
    try:
        import hou
        node = _node_at(hou, node_path)
        if node is None:
            return False
        editors = [pane for pane in hou.ui.paneTabs() if pane.type() == hou.paneTabType.NetworkEditor]
        if not editors:
            return False
        editor = next((pane for pane in editors if pane.isCurrentTab()), editors[0])
        editor.setPwd(node.parent())
        node.setSelected(True, clear_all_selected=True)
        editor.homeToSelection()
        return True
    except Exception:
        logger.debug("node link not shown: %s", node_path, exc_info=True)
        return False


def transcript_to_markdown(messages, title="SYNAPSE conversation"):
    """Text-COPY-OUT: serialize the chat to clean markdown for reports / LLMs."""
    lines = ["# %s\n" % title]
    for m in messages:
        role = m.get("role", "?") if isinstance(m, dict) else "?"
        content = m.get("content", "") if isinstance(m, dict) else str(m)
        if isinstance(content, list):  # Anthropic content blocks
            parts = []
            for b in content:
                if isinstance(b, dict):
                    parts.append(b.get("text") or "")
                else:
                    parts.append(str(b))
            content = " ".join(p for p in parts if p)
        who = {"user": "**You**", "assistant": "**SYNAPSE**"}.get(role, "**%s**" % role)
        lines.append("%s: %s\n" % (who, content))
    return "\n".join(lines)
