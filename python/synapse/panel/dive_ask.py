"""The local model sorts a question the reader couldn't place. ``SYNAPSE_DIVE_PICK=1`` switches it on.

One small call to the model server on this machine, off the Qt thread, for a line that reads like a
question about the scene (``prompts.dive_pick``). A usable pick is answered from the scene like any
other question, and its card opens with the question as it was understood. Everything else goes on
to the chat as if this file weren't there: switched off, no local model, no answer in ``WAIT``
seconds, or a pick the line or the scene doesn't bear out. Nothing is edited here, and a cook asks first.
"""
from __future__ import annotations

import http.client
import json
import logging
import socket
import threading
import time
from urllib.parse import urlsplit

from synapse.core import loopback
from synapse.prompts import dive_pick

logger = logging.getLogger(__name__)

#: The longest an artist waits for this before the line goes to the chat.
WAIT = 2.5
#: So many failures in a row, and the panel stops trying until it is opened again.
_GIVE_UP = 2
#: A cook can hold Houdini's main thread. The line waits for it, else it would be in neither place.
_UNTIL_FREE = 3600.0
#: Said when the scene changed while the line was being sorted.
MOVED_ON = "Another scene was opened, so your question wasn't sent."
STILL = "Still reading your last question. Wait a moment, or type stop."


def _body(model: str, line: str) -> dict:
    system, user, schema = dive_pick.request(line)
    return {"model": model, "stream": False, "temperature": 0, "max_tokens": 90,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "pick", "strict": True, "schema": schema}},
            "chat_template_kwargs": {"enable_thinking": False}}     # llama.cpp: no thinking aloud before the answer


def ask(endpoint: str, model: str, line: str, key: str = "", wait: float = WAIT) -> dict:
    """The model's answer. Raises when there is none in time. Only for a server on this machine."""
    from synapse.panel.connections import is_loopback
    if not is_loopback(endpoint):
        raise ValueError("only a model on this machine is asked")
    at = urlsplit(endpoint)
    if at.scheme != "http":
        raise ValueError("only plain http is spoken to a model on this machine")
    path = at.path.rstrip("/")
    path = path if path.endswith("/chat/completions") else (path or "/v1") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if key and key != "not-needed":
        headers["Authorization"] = "Bearer " + key
    late = None
    conn, end = loopback.direct(http.client.HTTPConnection(at.netloc, timeout=wait)), time.monotonic() + wait
    try:
        conn.request("POST", path, json.dumps(_body(model, line)).encode("utf-8"), headers)
        conn.sock.settimeout(max(end - time.monotonic(), 0.05))
        late = threading.Timer(max(end - time.monotonic(), 0.05), _hang_up, (conn.sock,))
        late.daemon = True                          # the socket's own limit starts again with every byte
        late.start()
        got = conn.getresponse()
        if got.status != 200:
            raise ValueError("the model server answered with HTTP %d" % got.status)
        said = json.loads(got.read(200_000))["choices"][0]["message"]["content"] or ""
        if time.monotonic() > end + 0.25:
            raise TimeoutError("answered after the limit")
        return json.loads(said[said.index("{"):said.rindex("}") + 1])
    finally:
        if late is not None:
            late.cancel()
        conn.close()                                # a server that is still at it stops for the chat


def _hang_up(sock) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        logger.debug("the model server had already closed", exc_info=True)


def _scene(panel) -> tuple:
    """The open scene. File > New twice, or the same file again, keeps the path."""
    from synapse.panel import prompt_drive
    return prompt_drive._hip(), getattr(panel, "_scenes_opened", 0)


def _local(panel):
    """``(endpoint, model, key)`` of the chosen model when it is known to run on this machine, else None."""
    from synapse import model_access as access
    from synapse.panel.connections import is_loopback
    connection = None
    try:
        connection = panel._check_local_at_send(panel._prepare_connection())
        spec, facts, key = connection.spec, connection.facts, connection.provider.resolve_key()
        if facts.location != "Local" or not is_loopback(spec.endpoint):
            return None
        access.require_access(spec, key=key, facts=facts, scope=access.capture_scope())
        return spec.endpoint, spec.model, key or ""
    except Exception:  # noqa: BLE001 -- the chat says what is wrong with the model
        logger.debug("no local model to sort a question", exc_info=True)
        return None
    finally:
        if connection is not None:
            connection.release()


def start(panel, line: str) -> bool:
    """True: the line is being sorted, and is answered or sent to the chat from here."""
    if not dive_pick.enabled() or getattr(panel, "_dive_pick_failed", 0) >= _GIVE_UP or not dive_pick.worth(line):
        return False
    from synapse.panel import dive_action, prompt_drive
    if (not prompt_drive.enabled() or getattr(panel, "_pending_context", None) or prompt_drive.talk(panel).waiting is not None
            or prompt_drive._hou() is None or dive_action._busy(panel)):
        return False
    world = prompt_drive._world(panel, line)
    server = _local(panel) if dive_pick.has_subject(line, world) else None
    if server is None:
        return False
    launch, on_main = dive_action._seams(panel)
    scene = _scene(panel)
    prompt_drive._heard(panel, line)
    panel._line_shown = line
    panel._dive_running, panel._dive_stop, panel._dive_asking = True, False, True

    def work():
        answer, began = None, time.monotonic()
        try:
            answer = ask(server[0], server[1], line, server[2])
        except Exception as exc:  # noqa: BLE001 -- the chat takes the line
            logger.info("a question was not sorted: %s: %s", type(exc).__name__, exc)
        took = time.monotonic() - began
        try:
            on_main(lambda: _done(panel, line, world, scene, answer, took), timeout=_UNTIL_FREE)
        except Exception:  # noqa: BLE001 -- the Qt thread never got it
            panel._dive_running = panel._dive_asking = False
            logger.exception("a sorted question could not be shown")
    try:
        launch(work)
    except Exception:
        panel._dive_running = panel._dive_asking = False
        panel._line_shown = None
        raise
    return True


def _done(panel, line, world, scene, answer, took) -> None:
    """On the Qt thread: the scene's answer, or the chat."""
    from synapse.panel import dive_action, prompt_drive
    from synapse.prompts.conversation import Question
    panel._dive_running = panel._dive_asking = False
    panel._dive_pick_took = took
    panel._dive_pick_failed = 0 if answer is not None else getattr(panel, "_dive_pick_failed", 0) + 1
    try:
        if getattr(panel, "_dive_stop", False):
            prompt_drive.say(panel, dive_action.STOPPED)
            _give_back(panel, line)
            return
        if _scene(panel) != scene:              # neither the answer nor the chat of another scene is for this line
            prompt_drive.say(panel, MOVED_ON + (" It is back in the prompt." if _give_back(panel, line) else " It was: " + line))
            return
        try:
            found = dive_pick.reading(answer, line, world)
        except Exception:  # noqa: BLE001 -- whatever the model said, the line isn't lost
            logger.warning("the model's pick could not be read", exc_info=True)
            found = None
        logger.info("a question was sorted in %.2f s: %s", took, found.action if found else "for the chat")
        if found is None:
            added, panel._pending_context = panel._pending_context, []      # attached since, for the next line
            try:
                if not panel._send(line, to_model=True):
                    _give_back(panel, line)
            finally:
                panel._pending_context = added
                panel._sync_attachment_button()
        elif found.asks:
            dive_action.show(panel, Question(found.action, {**found.values, "sorted": True}, found.asks, found.options, found.left, line))
        else:
            panel._hide_turn_receipt()
            dive_action.run(panel, found.action, {**found.values, "sorted": True}, line)
    finally:
        panel._line_shown = None


def _give_back(panel, line: str) -> bool:
    """The line went nowhere and the prompt was cleared: put the draft back unless something new is there."""
    box = getattr(panel, "_input", None)
    if box is None or box.toPlainText().strip():
        return False
    box.setPlainText(line)
    return True


__all__ = ["STILL", "WAIT", "ask", "start"]
