"""Houdini's window waits for a check, so a check ends on time whatever the server does."""
import socket
import threading
import time

import pytest

from synapse.panel.providers import metadata_probes as probes


def test_a_server_that_trickles_its_headers_is_given_up_on():
    listener = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()

    def trickle():
        conn, _ = listener.accept()
        with conn:
            conn.recv(4096)
            try:
                conn.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
                while not stop.wait(0.05):
                    conn.sendall(b"a")
            except OSError:
                pass
    threading.Thread(target=trickle, daemon=True).start()
    began = time.monotonic()
    try:
        with pytest.raises(probes.MetadataError) as caught:
            probes.request_json("http://127.0.0.1:%d" % listener.getsockname()[1], "/api/tags", timeout=0.4)
    finally:
        stop.set()
        listener.close()
    assert caught.value.reason == "timeout" and time.monotonic() - began < 3
