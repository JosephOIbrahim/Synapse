"""A stand-in scene, a handler that runs on it, and a log folder of the test's own."""
import contextlib
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dive"))

from stand_in import Scene, parms  # noqa: E402

from synapse.core import request_scope  # noqa: E402
from synapse.core.protocol import SynapseCommand  # noqa: E402
from synapse.server import handlers, handlers_node, parm_authored  # noqa: E402
from synapse.touched import capture, ledger  # noqa: E402


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setattr(ledger, "HOME", tmp_path / "log")
    ledger._read.clear()
    del capture._waiting[:]
    yield tmp_path / "log"
    ledger._read.clear()
    del capture._waiting[:]


@pytest.fixture(params=["plain", "encrypted"])
def opener(request, monkeypatch):
    """The log's two forms. It is encrypted where the cryptography package is there. Gives (text of a line, line of a text)."""
    if request.param == "plain":
        monkeypatch.setattr(ledger, "_crypto", lambda: None)
        return str, str
    fernet = pytest.importorskip("cryptography.fernet")
    key = fernet.Fernet(fernet.Fernet.generate_key())
    engine = SimpleNamespace(encrypt_line=lambda text: key.encrypt(text.encode()).decode(),
                             decrypt_line=lambda line: key.decrypt(line.encode()).decode())
    monkeypatch.setattr(ledger, "_crypto", lambda: engine)
    return engine.decrypt_line, engine.encrypt_line


@pytest.fixture
def scene(monkeypatch):
    scene = Scene().install(monkeypatch)
    for name, value in (("_trusted", ()), ("RUN", capture.RUN), ("_homes", {}), ("_unsure", capture.LATE)):
        monkeypatch.setattr(capture, name, value)
    monkeypatch.setattr(capture, "_watching", False)        # each scene has its own events
    for module in (handlers, handlers_node, parm_authored):
        monkeypatch.setattr(module, "hou", scene.hou, raising=False)
    for module in (handlers, handlers_node):
        monkeypatch.setattr(module, "HOU_AVAILABLE", True)
    # The writer passes a flag the stand-in's set doesn't take.
    plain_set = parms.Parm.set
    monkeypatch.setattr(parms.Parm, "set", lambda self, value, follow_parm_reference=True: plain_set(self, value))
    # The writer took its error types from a `hou` that wasn't there when it was imported.
    for name in ("_READ_ERRORS", "_RESTORE_ERRORS", "_MENU_READ_ERRORS"):
        monkeypatch.setattr(parm_authored, name, getattr(parm_authored, name) + (scene.hou.Error,))
    # What is inside an undo group or with undo off, and every user-data write outside both.
    scene.loose, depth = [], [0]
    group, disabler = scene.hou.undos.group, scene.hou.undos.disabler

    def held(real):
        @contextlib.contextmanager
        def wrap(*args):
            with real(*args):
                depth[0] += 1
                try:
                    yield
                finally:
                    depth[0] -= 1
        return wrap
    scene.hou.undos.group, scene.hou.undos.disabler = held(group), held(disabler)
    changed = scene._undo

    def undo(what):
        if what.startswith("user data") and not depth[0]:
            scene.loose.append(what)
        changed(what)
    scene._undo = undo
    return scene


@pytest.fixture
def run():
    handler = handlers.SynapseHandler()
    count = [0]

    def send(command, asked=None, **payload):
        """``asked``: the panel's request whose token came with the call; None is another client."""
        count[0] += 1
        with request_scope.asking("", {request_scope.SCOPE_ARG: asked.token} if asked else {}):
            return handler.handle(SynapseCommand(type=command, id=str(count[0]), payload=payload))
    send.handler = handler
    return send


@pytest.fixture
def asking():
    """An open request of the panel."""
    opened = []

    def start(words="make the key warmer", model="local-model", by="local"):
        scope = request_scope.begin("panel")
        scope.words, scope.model, scope.by = words, model, by
        opened.append(scope)
        return scope
    yield start
    for scope in opened:
        request_scope.end(scope)
