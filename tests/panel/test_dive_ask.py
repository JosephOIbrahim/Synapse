"""The local model sorts a question, on this machine and in time, or the chat gets the line as before."""
import http.server
import json
import threading
import time

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pxr")
from synapse.panel import dive_ask, prompt_drive  # noqa: E402
from tests.panel.test_dive_action import TO_MODEL, cards, open_scene, panel  # noqa: E402,F401
from tests.panel.test_dive_plain_words import driven  # noqa: E402

LINE = "gain at CTRL, any idea whose business that is"


class Server(http.server.BaseHTTPRequestHandler):
    says, wait, status, seen = "", 0.0, 200, []

    def do_POST(self):
        self.seen.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        time.sleep(self.wait)
        body = json.dumps({"choices": [{"message": {"content": self.says}}]}).encode()
        try:
            self.send_response(self.status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    Server.says, Server.wait, Server.status, Server.seen = "", 0.0, 200, []
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d/v1/chat/completions" % s.server_port
    s.shutdown()


def test_the_call_is_small_and_sends_the_line_alone(server):
    Server.says = 'Sure: {"question": "reach", "node": "CTRL", "what": "gain"}'
    assert dive_ask.ask(server, "m", LINE) == {"question": "reach", "node": "CTRL", "what": "gain"}
    path, body = Server.seen[0]
    assert path == "/v1/chat/completions" and body["messages"][1]["content"] == LINE and len(body["messages"]) == 2
    assert body["max_tokens"] <= 100 and not body["stream"]


@pytest.mark.parametrize("says, wait, status", [("no json", 0, 200), ('{"question":"why"}', 1.0, 200), ("{}", 0, 500)])
def test_a_bad_or_late_answer_raises_in_time(server, says, wait, status):
    Server.says, Server.wait, Server.status = says, wait, status
    began = time.monotonic()
    with pytest.raises(Exception):
        dive_ask.ask(server, "m", LINE, wait=0.3)
    assert time.monotonic() - began < 0.9


def test_only_this_machine_is_asked():
    with pytest.raises(ValueError):
        dive_ask.ask("https://example.com/v1/chat/completions", "m", LINE)


@pytest.fixture
def sorted_by(panel, monkeypatch):   # noqa: F811
    """The panel with a local model that answers ``picks``, one after another."""
    monkeypatch.setenv("SYNAPSE_DIVE_PICK", "1")
    s = open_scene(monkeypatch, driven, ["/obj/geo1/OUT"])
    asked, picks = [], []
    monkeypatch.setattr(dive_ask, "_local", lambda _p: ("http://127.0.0.1:1", "m", ""))

    def answer(_e, _m, line, _k=""):
        asked.append(line)
        got = picks.pop(0)
        if isinstance(got, Exception):
            raise got
        return got
    monkeypatch.setattr(dive_ask, "ask", answer)
    panel.scene, panel.lines, panel.picks = s, asked, picks
    return panel


def test_a_pick_becomes_a_card_that_opens_with_the_question(sorted_by):
    sorted_by.picks.append({"question": "reach", "node": "CTRL", "what": "gain"})
    assert sorted_by._send(LINE) is True and cards(sorted_by), (sorted_by.said, sorted_by.asked)
    view = cards(sorted_by)[-1].view
    assert view.kind == "reach" and "box1" in str(view.rows), view
    assert view.read_as == "What does gain on /obj/geo1/CTRL reach?"
    assert TO_MODEL not in sorted_by.said and not sorted_by.scene._unsaved
    assert not sorted_by._dive_running and sorted_by._line_shown is None


@pytest.mark.parametrize("got", [{"question": "none", "node": None, "what": None}, {"question": "reach", "node": "gone", "what": None},
                                 {"question": "why", "node": "sun", "what": None}, TimeoutError("late"), ValueError("odd")])
def test_everything_else_reaches_the_chat_once(sorted_by, monkeypatch, got):
    shown = []
    monkeypatch.setattr(sorted_by._chat, "append_user_message", shown.append)
    sorted_by.picks.append(got)
    sorted_by._send(LINE)
    assert shown == [LINE] and sorted_by.said.count(TO_MODEL) == 1 and not cards(sorted_by)


def test_the_draft_comes_back_when_the_chat_cannot_take_it(sorted_by):
    sorted_by.picks.append(TimeoutError("late"))
    sorted_by._input.clear()
    sorted_by._send(LINE)
    assert sorted_by._input.toPlainText() == LINE           # there is no chat worker here


def test_after_two_failures_it_stops_trying(sorted_by):
    sorted_by.picks += [TimeoutError("late")] * 2 + [AssertionError("asked again")]
    for _ in range(3):
        sorted_by._send(LINE)
    assert len(sorted_by.lines) == 2


@pytest.mark.parametrize("line", ["make box1 bigger", "bring the key exposure down by one stop", "what drives sizex on box1", "how do I scatter rocks?"])
def test_an_order_or_a_line_the_reader_knows_is_not_sorted(sorted_by, line):
    sorted_by._send(line)
    assert sorted_by.lines == []


def test_it_is_off_until_it_is_switched_on(sorted_by, monkeypatch):
    monkeypatch.delenv("SYNAPSE_DIVE_PICK")
    sorted_by._send(LINE)
    assert sorted_by.lines == [] and sorted_by.said.count(TO_MODEL) == 1


def test_stop_and_a_second_line_while_it_is_sorted(sorted_by, monkeypatch):
    later = []
    sorted_by._spatial_launch = later.append
    sorted_by.picks.append({"question": "reach", "node": "CTRL", "what": "gain"})
    sorted_by._send(LINE)
    assert sorted_by._send("make box1 bigger") is False and dive_ask.STILL in sorted_by.said
    assert sorted_by._send("stop") is True
    later[0]()
    assert not cards(sorted_by) and TO_MODEL not in sorted_by.said and not sorted_by._dive_running


def test_stop_or_a_halt_gives_the_draft_back_and_nothing_is_sent(sorted_by, monkeypatch):
    later = []
    monkeypatch.setattr(sorted_by, "_run_direct_tool", lambda *a, **k: None)
    sorted_by._spatial_launch = later.append
    sorted_by.picks += [{"question": "none"}, {"question": "none"}]
    for word in ("stop", "emergency stop"):
        sorted_by._input.clear()
        sorted_by._send(LINE)
        sorted_by._send(word)
        later.pop()()
        assert TO_MODEL not in sorted_by.said and sorted_by._input.toPlainText() == LINE and not sorted_by._dive_running


def test_another_scene_opened_meanwhile_gets_neither_the_answer_nor_the_line(sorted_by, monkeypatch):
    later = []
    sorted_by._spatial_launch = later.append
    sorted_by.picks.append({"question": "reach", "node": "CTRL", "what": "gain"})
    sorted_by._input.clear()
    sorted_by._send(LINE)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: "/shots/b.hip")
    later[0]()
    assert not cards(sorted_by) and TO_MODEL not in sorted_by.said and dive_ask.MOVED_ON + " It is back in the prompt." in sorted_by.said
    assert sorted_by._input.toPlainText() == LINE and sorted_by._line_shown is None


def test_a_node_attached_while_it_is_sorted_waits_for_the_next_line(sorted_by, monkeypatch):
    later, sent = [], []
    sorted_by._spatial_launch = later.append
    sorted_by.picks.append({"question": "none"})
    sorted_by._send(LINE)
    sorted_by._pending_context.append("/obj/geo1/box1")
    real = sorted_by._send
    monkeypatch.setattr(sorted_by, "_send", lambda *a, **k: (sent.append(list(sorted_by._pending_context)), real(*a, **k))[1])
    later[0]()
    assert sent == [[]] and sorted_by._pending_context == ["/obj/geo1/box1"]


def test_a_pick_that_would_cook_asks_first(sorted_by):
    with sorted_by.scene.building():
        sorted_by.scene.hou.node("/obj/geo1/color1").parm("colorr").set(.5)
    sorted_by.picks.append({"question": "trace", "node": "OUT", "what": "Cd"})
    before = list(sorted_by.scene.cooks)
    sorted_by._send("Cd at OUT, any idea whose business that is")
    assert sorted_by.scene.cooks == before and any("Cook now?" in a for a in sorted_by.asked), sorted_by.asked


def test_a_new_draft_is_kept_and_the_unsent_question_is_quoted(sorted_by, monkeypatch):
    later = []
    sorted_by._spatial_launch = later.append
    sorted_by.picks.append({"question": "none"})
    sorted_by._send(LINE)
    sorted_by._input.setPlainText("something new")
    monkeypatch.setattr(prompt_drive, "_hip", lambda: "/shots/b.hip")
    later[0]()
    assert sorted_by._input.toPlainText() == "something new" and any(LINE in s for s in sorted_by.said)


def test_a_cook_on_the_main_thread_only_delays_the_line(sorted_by, monkeypatch):
    from synapse.panel import dive_action
    waits = []
    monkeypatch.setattr(dive_action, "_seams", lambda _p: (lambda work: work(), lambda fn, timeout=None: (waits.append(timeout), fn())[1]))
    sorted_by.picks.append({"question": "none"})
    sorted_by._send(LINE)
    assert waits and waits[0] >= 600


def test_a_server_that_drips_is_hung_up_on():
    import socket
    listening = socket.create_server(("127.0.0.1", 0))

    def drip():
        conn, _ = listening.accept()
        conn.recv(65536)
        try:
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n")
            for _ in range(100):
                conn.sendall(b" ")
                time.sleep(0.1)
        except OSError:
            pass
        conn.close()
    threading.Thread(target=drip, daemon=True).start()
    began = time.monotonic()
    with pytest.raises(Exception):
        dive_ask.ask("http://127.0.0.1:%d/v1" % listening.getsockname()[1], "m", LINE, wait=0.4)
    assert time.monotonic() - began < 1.5
    listening.close()


def test_a_pick_that_cannot_be_read_does_not_lose_the_line(sorted_by, monkeypatch):
    monkeypatch.setattr(dive_ask.dive_pick, "reading", lambda *a: 1 / 0)
    sorted_by.picks.append({"question": "why"})
    sorted_by._send(LINE)
    assert sorted_by.said.count(TO_MODEL) == 1


def test_a_new_scene_under_the_same_path_is_another_scene(sorted_by):
    later = []
    sorted_by._spatial_launch = later.append
    sorted_by.picks.append({"question": "none"})
    sorted_by._send(LINE)
    sorted_by._scenes_opened = 1
    later[0]()
    assert TO_MODEL not in sorted_by.said and not sorted_by._dive_running


@pytest.mark.parametrize("line", ["never mind rim, why is OUT dim", "leave rim alone, why is it dim", "dont touch rim, why is it dim"])
def test_a_name_that_is_set_aside_is_not_picked(line):
    from types import SimpleNamespace as N
    from synapse.panel import dive_action
    assert dive_action._named_already(line, N(choose="node", options=("/s/rim", "/s/spill"))) == ""


def test_a_key_is_not_sent_in_plain_text_to_an_https_address():
    with pytest.raises(ValueError):
        dive_ask.ask("https://127.0.0.1:1/v1", "m", LINE)


def test_no_idea_does_not_set_the_name_aside():
    from types import SimpleNamespace as N
    from synapse.panel import dive_action
    assert dive_action._named_already("no idea where the rim exposure comes from", N(choose="node", options=("/s/rim", "/s/key"))) == "/s/rim"


def test_a_card_the_model_sorted_does_not_say_no_model_request(sorted_by, monkeypatch):
    from synapse.panel import dive_card, dive_words
    signed, add = [], dive_card.Shelf.add
    monkeypatch.setattr(dive_card.Shelf, "add", lambda self, view, by: (signed.append(by), add(self, view, by))[1])
    sorted_by.picks.append({"question": "reach", "node": "CTRL", "what": "gain"})
    sorted_by._send(LINE)
    sorted_by._send("what drives sizex on box1")
    assert signed == [dive_words.SORTED, dive_words.SIGNED] and "no model" not in dive_words.SORTED


def test_the_yes_to_a_cook_after_a_sorted_line_is_signed_the_same(panel, monkeypatch):   # noqa: F811
    from types import SimpleNamespace as NS
    from synapse.panel import dive_action
    from synapse.prompts import dive
    asked = []
    monkeypatch.setattr(dive_action, "show", lambda _p, question: asked.append(question))
    monkeypatch.setattr(dive_action, "_named_already", lambda *_a: "")
    reply = NS(choose="", would_cook=("/obj/geo1/OUT",), answer=NS())
    for more in ({"sorted": True}, {}):
        dive_action._finish(panel, dive.REACH, {"node": "/obj/geo1/OUT", **more}, LINE, reply, False, "", False, [])
    assert [bool(q.values.get("sorted")) for q in asked] == [True, False]
