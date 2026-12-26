"""What the stand-in doesn't have, for the preview tests: spare parameters on any node, sticky
notes, template classes, and a Python expression that can ask whether there is a window."""
import pytest

from stand_in import parms


class Note:
    def setText(self, text):
        self.text = text

    def setPosition(self, place):
        self.place = place


class Template:
    def __init__(self, name, label, components=1, default_value=(), min=0.0, max=1.0, **more):
        self.name = name
        self.default = default_value if isinstance(default_value, bool) else default_value[0]


@pytest.fixture
def builder(scene, monkeypatch):
    """Returns the sticky notes. ``scene.window`` says whether a Houdini window is open."""
    notes = []
    base = type(scene.obj).__mro__[-3]                  # NodeBase

    class Group(list):
        pass

    monkeypatch.setattr(base, "parmTemplateGroup", lambda self: Group(), raising=False)
    monkeypatch.setattr(base, "setParmTemplateGroup",
                        lambda self, group: [scene.add_spare(self, t.name, t.default) for t in group],
                        raising=False)

    def sticky(self):
        notes.append(Note())
        return notes[-1]

    monkeypatch.setattr(base, "createStickyNote", sticky, raising=False)
    for name in ("FloatParmTemplate", "ToggleParmTemplate"):
        object.__setattr__(scene.hou, name, Template)
    object.__setattr__(scene.hou, "Vector2", lambda x, y: (x, y))
    scene.__dict__["window"] = True
    real = parms.Parm._expr

    def expr(self, text, language, frame, seen):
        if "isUIAvailable" not in text:
            return real(self, text, language, frame, seen)
        node = self._node
        hou = type("h", (), {"isUIAvailable": staticmethod(lambda: scene.__dict__["window"]),
                             "pwd": staticmethod(lambda: node)})
        return eval(text, {"__builtins__": {}}, {"hou": hou})  # our own expression

    monkeypatch.setattr(parms.Parm, "_expr", expr)
    monkeypatch.setenv("SYNAPSE_LEARN", "1")
    return notes
