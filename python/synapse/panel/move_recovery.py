"""Panel-local stop for an uncertain Solaris translation. No replay or success inference."""
import hashlib
import posixpath
import re

from synapse.core.aliases import resolve_param

STOP = (
    "A Solaris move from this panel is still unconfirmed, so I did not send this edit. "
    "Check the translation and the Undo history in Houdini, and make that move there. "
    "This panel keeps refusing recognized moves of that node. In a new request, "
    "I can move another node if you name only its full /stage path."
)
_MOVE = re.compile(r"\b(?:mov(?:e|ing)|shift|translat(?:e|ion)|offset|t[xyz]|nudge)\b", re.I)
_AGAIN = re.compile(r"\b(?:retry|recheck|repeat|redo|resend|reapply|replay|again|once more)\b", re.I)
_PATH = re.compile(r"(?<![\w./])(/stage/[a-zA-Z0-9_]+(?:/[a-zA-Z0-9_]+)*)(?![\w/])")
_CHANNEL = re.compile(r"^(?:t[xyz]?|translate[xyz]?|xformop:(?:xform)?translate)$", re.I)


def _digest(text):
    return hashlib.sha256(" ".join(text.casefold().split()).encode("utf8")).digest()


def _inspect_move(text):
    return bool(_MOVE.search(text) and re.match(
        r"^\s*(?:please\s+)?(?:recheck|check|verify|inspect|show|read|what|where|which)\b", text, re.I))


def stop_retry(panel, text):
    held = getattr(panel, "_lost_moves", None)
    if not held:
        return False
    text = text or ""
    if _inspect_move(text):
        return False  # Admit the question. The dispatch boundary below permits reads only.
    paths = set(_PATH.findall(text))
    # Only a veto. Unrelated "show that box again" must keep working.
    repeat = re.fullmatch(
        r"(?:(?:can|could|would) you )?(?:please )?"
        r"(?:retry|try again|try that again|repeat|redo|resend|reapply|replay|again|once more)"
        r"(?: it| (?:that|the|my|this)(?: same| previous| last)?(?: move| edit| request| change)?)?[.!?]*",
        " ".join(text.lower().split()))
    return (_digest(text) in held.values() or bool(repeat)
            or bool(_MOVE.search(text) and (_AGAIN.search(text) or
                    (paths.intersection(held) and not re.search(
                        r"\b(?:read|inspect|verify|check|show|what|where|which)\b", text, re.I)))))


def bind(panel, worker):
    if getattr(panel, "_lost_moves", None) is None:
        panel._lost_moves = {}
    worker._move_guard = Turn(panel, getattr(panel, "_last_request_text", "") or "")


def address(name, args):
    if name not in ("houdini_set_parm", "houdini_set_parms") or not isinstance(args, dict):
        return None
    node = resolve_param(args, "node", required=False)
    keys = args.get("parms")
    # The batch handler also accepts a separate parm/value alongside parms.
    keys = list(keys) if isinstance(keys, dict) else []
    keys.append(resolve_param(args, "parm", required=False))
    if any(isinstance(k, str) and _CHANNEL.fullmatch(k) for k in keys):
        return posixpath.normpath(re.sub("/+", "/", node)) if isinstance(node, str) else ""


class Turn:
    """Bound by the panel before the worker starts. Only dispatch can record loss."""

    def __init__(self, panel, text):
        self.held = panel._lost_moves
        self.request = _digest(text)
        self.named = set(_PATH.findall(text))
        self.rechecking = stop_retry(panel, text) or _inspect_move(text) or bool(
            self.named.intersection(self.held) and _MOVE.search(text))
        self.lost = False

    def stop(self, name, args, path):
        if not self.held:
            return False
        if self.lost or self.rechecking:
            from .worker_policy import is_read_only_tool
            return not is_read_only_tool(name)
        if path is None:
            return False
        # After a lost write, an unbound address or a reference write is ambiguous.
        if not path.startswith("/") or any(p in (".", "..") for p in path.split("/")):
            return True
        if not path.startswith("/stage/"):
            return False
        return (path in self.held or self.named != {path}
                or args.get("mode", "refuse") != "refuse")

    def observe_error(self, path, error):
        if not path or not path.startswith("/stage/"):
            return
        outcome = getattr(error, "outcome", None)
        if (getattr(error, "outcome_code", None) == "transport.reply_lost"
                or isinstance(outcome, dict) and outcome.get("outcome") == "unknown_outcome"
                or isinstance(error, dict) and error.get("outcome") == "unknown_outcome"):
            self.held[path] = self.request
            self.lost = True
