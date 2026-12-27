"""H1-1 / L3-M2: a parameter write reports what the parm holds, not what was asked.

set_parm used to echo the request. Over an expression the render did not change,
over keys it inserted one, and over a channel reference it wrote a different
node and never named it. A clamped parm reported the request beside a value the
scene never held.

The parms here follow what Houdini 22.0.400 actually does, probed in hython:

- getReferencedParm() returns an equal but distinct wrapper, even for a plain
  parm, so an identity check would call every parm a reference to itself;
- set(value) on a keyed parm adds a key at the current frame, while
  set(value, follow_parm_reference=False) clears the keys and writes a
  constant;
- expression() raises for a parm with more than one key;
- a tuple setter refuses a wrong-arity list with InvalidSize;
- captured Keyframe objects can be put back with setKeyframe after a failed
  write.
"""
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from synapse.server import parm_authored  # noqa: E402
from synapse.server.parm_authored import (  # noqa: E402
    ParmWriteRefused,
    author_parm_write,
    authored_fields,
    keyframe_count,
    reference_source,
)


class _Key:
    """hou.Keyframe stand-in: setFrame/setValue, then frame()/value()."""

    def __init__(self, frame=1.0, value=0.0):
        self._frame = frame
        self._value = value

    def setFrame(self, frame):
        self._frame = frame

    def setValue(self, value):
        self._value = value

    def frame(self):
        return self._frame

    def value(self):
        return self._value


class _ParmView:
    """A distinct wrapper for the same parm; equal, not identical."""

    def __init__(self, parm):
        self._parm = parm

    def __eq__(self, other):
        return isinstance(other, (_Parm, _ParmView)) and self._id == other._id

    def __hash__(self):
        return hash(self._id)

    @property
    def _id(self):
        return self._parm._id


class _Parm:
    """A parm that behaves the way the H22 probe showed."""

    def __init__(self, value, keys=(), source=None, clamp=None, name="tx",
                 frame=1.0, rejects=None, raw=None, string=False):
        self._value = value
        self._raw = raw
        self._string = string
        self._keys = [_Key(f, v) for f, v in keys]
        self._source = source
        self._clamp = clamp
        self._name = name
        self._frame = frame
        self._rejects = rejects
        self._id = object()
        self._extrap = ("extend", "extend")
        self.writes = []

    def __eq__(self, other):
        return isinstance(other, (_Parm, _ParmView)) and self._id == other._id

    def __hash__(self):
        return hash(self._id)

    # -- reads ---------------------------------------------------------
    def name(self):
        return self._name

    def node(self):
        return SimpleNamespace(path=lambda: "/obj/light1")

    def keyframes(self):
        return tuple(self._keys)

    def getReferencedParm(self):
        return self._source if self._source is not None else _ParmView(self)

    def eval(self):
        if not self._keys:
            return self._value
        for key in self._keys:
            if key.frame() == self._frame:
                return key.value()
        return self._keys[0].value()

    def expression(self):
        if len(self._keys) != 1:
            raise parm_authored._OPERATION_FAILED("Parameter must have exactly one keyframe")
        return "keyed"

    def expressionLanguage(self):
        return "exprLanguage.Hscript"

    def unexpandedString(self):
        if self._keys:
            raise parm_authored._OPERATION_FAILED(
                "Cannot get unexpanded string for parms with keyframes")
        if not self._string:
            raise parm_authored._OPERATION_FAILED("Only string parms have unexpanded strings")
        return self._raw if self._raw is not None else self._value

    def keyframeExtrapolation(self, before):
        if not self._keys:
            raise parm_authored._OPERATION_FAILED("no animation channel")
        return self._extrap[0 if before else 1]

    def setKeyframeExtrapolation(self, before, value):
        if not self._keys:
            raise parm_authored._OPERATION_FAILED("no animation channel")
        if before:
            self._extrap = (value, self._extrap[1])
        else:
            self._extrap = (self._extrap[0], value)

    # -- writes --------------------------------------------------------
    def _store_key(self, key):
        self._keys = [k for k in self._keys if k.frame() != key.frame()]
        self._keys.append(key)
        self._keys.sort(key=lambda k: k.frame())

    def set(self, value, follow_parm_reference=True):
        if follow_parm_reference and self._source is not None:
            return self._source.set(value, follow_parm_reference=False)
        if self._string and not isinstance(value, str):
            raise TypeError("not a string")
        if self._rejects is not None and self._rejects(value):
            raise TypeError("not a number")
        self.writes.append(value)
        if self._keys:
            if follow_parm_reference:
                self._store_key(_Key(self._frame, value))   # add a key, keep the rest
            else:
                self._keys = []                            # clears the animation
                self._value = value
        else:
            if self._string:
                self._raw = value
                self._value = value.replace("$HIP", "/proj")
            else:
                self._value = self._clamp(value) if self._clamp else value

    def setKeyframe(self, key):
        self._store_key(key)
        self._extrap = ("extend", "extend")  # probed on 22.0.400

    def deleteAllKeyframes(self):
        self._keys = []


# ---------------------------------------------------------------------------
# The probe cases
# ---------------------------------------------------------------------------

def test_plain_parm_is_not_mistaken_for_a_reference():
    """getReferencedParm returns an equal, distinct wrapper for a plain parm."""
    parm = _Parm(0.0)
    view = parm.getReferencedParm()
    assert view == parm
    assert view is not parm
    assert reference_source(parm) is None

    out = author_parm_write([parm], [3.0])

    assert parm.eval() == 3.0
    assert out["observed"] == 3.0
    assert out["mismatch"] is False


def test_expression_parm_is_refused_by_default():
    parm = _Parm(2.0, keys=[(1.0, 1.0), (10.0, 100.0)])

    with pytest.raises(ParmWriteRefused) as exc:
        author_parm_write([parm], [5.0])

    assert "2 keyframe" in str(exc.value)
    assert parm.writes == []
    assert keyframe_count(parm) == 2


def test_replace_clears_the_keys_and_reads_back():
    parm = _Parm(2.0, keys=[(1.0, 1.0), (10.0, 100.0)])

    out = author_parm_write([parm], [5.0], mode="replace")

    assert parm.eval() == 5.0
    assert keyframe_count(parm) == 0
    assert out["observed"] == 5.0
    assert out["mismatch"] is False


def test_replace_puts_the_keys_back_when_the_value_is_refused():
    """A refused value must not cost the artist the animation."""
    parm = _Parm(2.0, keys=[(1.0, 1.0), (10.0, 100.0)],
                 rejects=lambda v: not isinstance(v, (int, float)))

    with pytest.raises(TypeError):
        author_parm_write([parm], [None], mode="replace")

    assert [(k.frame(), k.value()) for k in parm.keyframes()] == [(1.0, 1.0), (10.0, 100.0)]


@pytest.mark.parametrize("mode", ["refuse", "replace"])
def test_a_path_for_a_number_is_refused_before_the_keys_are_touched(mode):
    """"Aim the camera at the crate" sent the path to lookatprimposx, and lookatprim was the one that takes it."""
    text = _Parm("", name="lookatprim", string=True)
    parm = _Parm(1.5, keys=[(1.0, 1.5)], name="lookatprimposx")
    parm.node = lambda: SimpleNamespace(path=lambda: "/stage/camera", parms=lambda: (text, parm, _Parm(0.0, name="lookat")))
    parm.deleteAllKeyframes = lambda: pytest.fail("the keys were touched")
    with pytest.raises(parm_authored.ParmWriteRefused, match="holds a number, and '/crate' is not one. Nothing was written. .*'lookatprim'"):
        parm_authored.author_parm_write([parm], ["/crate"], mode=mode)


def test_a_number_in_words_and_a_menu_still_go_through():
    assert parm_authored._refuse_words_for_a_number(_Parm(1.5), "2.5") is None
    assert parm_authored._refuse_words_for_a_number(_Parm(1), "primitive") is None


def test_replace_restores_a_cycle_channel_extrapolation():
    """Keys alone are not the animation: 22.0.400 resets extrapolation to Extend."""
    parm = _Parm(2.0, keys=[(1.0, 1.0), (10.0, 100.0)],
                 rejects=lambda v: not isinstance(v, (int, float)))
    parm.setKeyframeExtrapolation(True, "cycle")
    parm.setKeyframeExtrapolation(False, "cycle")

    with pytest.raises(TypeError):
        author_parm_write([parm], [None], mode="replace")

    assert [(k.frame(), k.value()) for k in parm.keyframes()] == [(1.0, 1.0), (10.0, 100.0)]
    assert parm.keyframeExtrapolation(True) == "cycle"
    assert parm.keyframeExtrapolation(False) == "cycle"


def test_failed_write_restores_the_authored_string():
    """Rollback must put back $HIP/$OS/$F4, not an expanded absolute path."""
    parm = _Parm("/proj/render/geo.0001.exr", raw="$HIP/render/$OS.$F4.exr",
                 string=True, name="picture")

    with pytest.raises(TypeError):
        author_parm_write([parm], [[1, 2]])

    assert parm.unexpandedString() == "$HIP/render/$OS.$F4.exr"


def test_partial_tuple_restores_the_authored_string():
    picture = _Parm("/proj/render/geo.0001.exr", raw="$HIP/render/$OS.$F4.exr",
                    string=True, name="picture")
    bad = _Parm(1.0, rejects=lambda v: not isinstance(v, (int, float)), name="tx")

    with pytest.raises(TypeError):
        author_parm_write([picture, bad], ["$HIP/new.exr", None])

    assert picture.unexpandedString() == "$HIP/render/$OS.$F4.exr"
    assert bad.eval() == 1.0


def test_tuple_replace_restores_earlier_components():
    """A later component's refusal must not keep an earlier component's write."""
    good = _Parm(2.0, keys=[(1.0, 1.0), (10.0, 100.0)], name="tx")
    good.setKeyframeExtrapolation(True, "cycle")
    good.setKeyframeExtrapolation(False, "cycle")
    bad = _Parm(5.0, name="ty",
                rejects=lambda v: not isinstance(v, (int, float)))

    with pytest.raises(TypeError):
        author_parm_write([good, bad], [7.0, None], mode="replace")

    assert [(k.frame(), k.value()) for k in good.keyframes()] == [(1.0, 1.0), (10.0, 100.0)]
    assert good.keyframeExtrapolation(True) == "cycle"
    assert good.keyframeExtrapolation(False) == "cycle"
    assert bad.eval() == 5.0


def test_key_at_frame_keeps_the_other_keys(monkeypatch):
    parm = _Parm(2.0, keys=[(1.0, 1.0), (10.0, 100.0)], frame=5.0)
    monkeypatch.setattr(
        parm_authored, "hou",
        SimpleNamespace(Keyframe=_Key, frame=lambda: 5.0))

    out = author_parm_write([parm], [7.0], mode="key_at_frame")

    assert [(k.frame(), k.value()) for k in parm.keyframes()] == [
        (1.0, 1.0), (5.0, 7.0), (10.0, 100.0)]
    assert out["observed"] == 7.0
    assert out["authored"]["keyframe_count"] == [3]


def test_referenced_parm_is_refused_and_write_source_writes_the_source():
    source = _Parm(1.0, name="intensity")
    driven = _Parm(1.0, source=source, name="ch('intensity')")

    with pytest.raises(ParmWriteRefused) as exc:
        author_parm_write([driven], [4.0])
    # Both named, the source's value too, and no nudge to write it (a render
    # integrator's path was changed that way in place of the integrator).
    assert "driven by" in str(exc.value) and ", now 1.0. Nothing was written" in str(exc.value)
    assert "only if the artist asked to change that one" in str(exc.value)
    assert source.eval() == 1.0

    out = author_parm_write([driven], [4.0], mode="write_source")

    assert source.eval() == 4.0
    assert out["observed"] == 4.0
    assert "intensity" in out["authored"]["wrote"][0]


def test_clamped_write_reports_observed_beside_the_request():
    parm = _Parm(1.0, clamp=lambda v: min(1.0, v))

    out = author_parm_write([parm], [5.0])

    assert out["value"] == 5.0
    assert out["observed"] == 1.0
    assert out["mismatch"] is True


def test_tuple_write_is_all_or_none():
    first, second = _Parm(1.0, name="colorr"), _Parm(1.0, keys=[(1.0, 1.0)], name="colorg")

    with pytest.raises(ParmWriteRefused):
        author_parm_write([first, second], [0.5, 0.5])

    assert first.writes == []
    assert second.writes == []


def test_tuple_arity_mismatch_writes_nothing():
    parms = [_Parm(0.0), _Parm(0.0), _Parm(0.0)]

    with pytest.raises(ValueError) as exc:
        author_parm_write(parms, [1.0, 2.0])

    assert "Nothing was written" in str(exc.value)
    assert all(p.writes == [] for p in parms)


def test_unknown_mode_is_rejected():
    with pytest.raises(ValueError):
        author_parm_write([_Parm(1.0)], [2.0], mode="yolo")


def test_multi_key_read_keeps_the_count_when_expression_raises():
    """expression() refuses a two-key parm; the count must survive that."""
    parm = _Parm(2.0, keys=[(1.0, 1.0), (10.0, 100.0)])

    assert authored_fields(parm, 2.0) == {"keyframe_count": 2}


# ---------------------------------------------------------------------------
# The handler reply carries the observation
# ---------------------------------------------------------------------------

@contextmanager
def _group(_name):
    yield


def test_set_parm_reply_carries_observed(monkeypatch):
    from synapse.server import handlers

    parm = _Parm(1.0, clamp=lambda v: min(1.0, v))
    node = SimpleNamespace(parm=lambda name: parm if name == "intensity" else None,
                           parmTuple=lambda name: None)
    fake_hou = SimpleNamespace(node=lambda path: node,
                               undos=SimpleNamespace(group=_group))

    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True)
    monkeypatch.setattr(handlers, "hou", fake_hou)

    out = handlers.SynapseHandler._handle_set_parm(
        None, {"node": "/obj/light1", "parm": "intensity", "value": 5.0})

    assert out["value"] == 5.0
    assert out["observed"] == 1.0
    assert out["mismatch"] is True
    assert out["authored"]["mode"] == "refuse"


def test_set_parm_refuses_a_keyed_parm_without_writing(monkeypatch):
    from synapse.server import handlers

    parm = _Parm(2.0, keys=[(1.0, 1.0), (10.0, 100.0)])
    node = SimpleNamespace(parm=lambda name: parm, parmTuple=lambda name: None)
    fake_hou = SimpleNamespace(node=lambda path: node,
                               undos=SimpleNamespace(group=_group))

    monkeypatch.setattr(handlers, "HOU_AVAILABLE", True)
    monkeypatch.setattr(handlers, "hou", fake_hou)

    with pytest.raises(ParmWriteRefused):
        handlers.SynapseHandler._handle_set_parm(
            None, {"node": "/obj/light1", "parm": "tx", "value": 5.0})

    assert parm.writes == []
    assert keyframe_count(parm) == 2


# -- one part of a vector changes, another one is driven --------------------------------

class _Linked(_Parm):
    """Takes its value from an expression: one key that holds text."""

    def __init__(self, text, value, **more):
        super().__init__(value, keys=((1.0, value),), **more)
        self._text = text

    def expression(self):
        return self._text


def _vector(ty):
    return [_Parm(1.0, name="tx"), ty, _Parm(5.0, name="tz")]


LINK = 'ch("../rig/lift")*2'


@pytest.mark.parametrize("mode", ["refuse", "replace"])
@pytest.mark.parametrize("sent", [2.33333, 2.3333333])
def test_the_parts_that_did_not_change_keep_their_link(mode, sent):
    ty = _Linked(LINK, 7 / 3, name="ty")
    parms = _vector(ty)
    result = author_parm_write(parms, [4.0, sent, 5.0], mode)
    assert parms[0].eval() == 4.0 and keyframe_count(ty) == 1 and not ty.writes
    assert result["left_alone"] == {"ty": "still driven by " + LINK}
    assert result["mismatch"] is False and result["receipt"]["readback"]["state"] == "match"
    assert len(result["authored"]["wrote"]) == len(result["observed"]) == 3     # turn_check pairs them


def test_a_replace_that_changes_no_value_is_about_the_links():
    parms = _vector(_Linked(LINK, 2.0, name="ty"))
    assert "left_alone" not in author_parm_write(parms, [1.0, 2.0, 5.0], "replace") and not keyframe_count(parms[1])


def test_a_small_real_change_on_a_driven_part_is_not_swallowed():
    with pytest.raises(ParmWriteRefused):
        author_parm_write(_vector(_Linked(LINK, 10000.5, name="ty")), [4.0, 10000.0, 5.0])


def test_the_turn_check_reads_a_vector_with_a_part_left_alone_beside_another_setting():
    from synapse.panel.turn_check import _set_entries
    parms = _vector(_Linked(LINK, 7 / 3, name="ty")) + [_Parm(1.0, name="scale")]
    result = author_parm_write(parms, [4.0, 2.3333, 5.0, 2.0])
    asked = {"node": "/obj/light1", "parms": {"t": [4.0, 2.3333, 5.0], "scale": 2.0}}
    entries = _set_entries(asked, {"node": "/obj/light1", "parms": asked["parms"], **result})
    assert [(e["landed"], e["as_asked"]) for e in entries] == [([4.0, 7 / 3, 5.0], True), (2.0, True)]


def test_a_reference_and_keys_are_left_alone_too():
    followed = _Parm(2.0, source=_Parm(2.0, name="lift"), name="ty")
    assert "lift" in author_parm_write(_vector(followed), [4.0, 2.0, 5.0])["left_alone"]["ty"]
    keyed = _Parm(2.0, keys=((1.0, 2.0), (24.0, 9.0)), name="ty")
    assert author_parm_write(_vector(keyed), [4.0, 2.0, 5.0])["left_alone"] == {"ty": "still driven by its keyframes"}
    # "replace" is for clearing keys, so there they go.
    assert "left_alone" not in author_parm_write(_vector(keyed), [4.0, 2.0, 5.0], "replace") and not keyframe_count(keyed)


def test_another_value_for_a_driven_part_is_judged_as_before():
    parms = _vector(_Linked(LINK, 2.0, name="ty"))
    with pytest.raises(ParmWriteRefused) as refused:
        author_parm_write(parms, [4.0, 3.0, 5.0])
    assert LINK in str(refused.value) and "would remove that link" in str(refused.value) and parms[0].eval() == 1.0
    result = author_parm_write(parms, [4.0, 3.0, 5.0], "replace")
    assert "left_alone" not in result and parms[1].eval() == 3.0


def test_a_write_about_the_driven_parts_alone_is_not_swallowed():
    parms = [_Linked(LINK, 2.0, name=name) for name in ("tx", "ty")]
    with pytest.raises(ParmWriteRefused):
        author_parm_write(parms, [2.0, 2.0])
    author_parm_write(parms, [2.0, 2.0], "replace")
    assert not any(map(keyframe_count, parms))


def test_a_part_that_follows_the_one_just_written_is_no_miss():
    tx = _Parm(1.0, name="tx")
    ty = _Linked('ch("tx")', 1.0, name="ty")
    ty.eval = tx.eval
    result = author_parm_write([tx, ty], [5.0, 1.0])
    assert result["observed"] == [5.0, 5.0] and result["mismatch"] is False and "ty" in result["left_alone"]


def test_two_decimals_may_be_meant():
    with pytest.raises(ParmWriteRefused):
        author_parm_write(_vector(_Linked(LINK, 1 / 3, name="ty")), [4.0, 0.33, 5.0])
