"""The table of settings an artist asks for in plain words, against the parameter list that ships for 22.0.508."""
import json
from pathlib import Path

import pytest

from synapse.routing import knowledge_compact as compact, look_settings as look
from synapse.routing.knowledge import KnowledgeIndex

ROOT = Path(__file__).resolve().parents[1]
BUILD = "22.0.508"


@pytest.fixture(scope="module")
def index():
    index = KnowledgeIndex(rag_root=str(ROOT / "rag"))
    index._corpus_build = BUILD                         # without a running Houdini it is an older build's
    return index


def answer(index, asked):
    return compact.compact_lookup(index, asked)["answer"]


@pytest.mark.parametrize("row", look.ROWS, ids=lambda row: row.asked.split(";")[0])
def test_every_node_and_setting_is_in_the_newest_shipped_parameter_list(row):
    """A new build's list that lacks one of these fails here. At run time that line is left out."""
    root = sorted((ROOT / "rag" / "catalog").glob("h22.*"), key=lambda p: [int(n) for n in p.name[1:].split(".")])[-1]
    index, missing = compact._type_index(root), []
    for setting in row.settings.split(", "):
        node, name = setting.split(" ")
        net, base = node.split("/")
        category = compact._CTX_TO_CATEGORY[net]
        versions = compact._versions(index, base, category)
        parms = compact._signature(root, category, versions[-1] if versions else base) or ()
        if name not in {p["name"] for p in parms}:
            missing.append(setting)
    assert not missing, f"not in {root.name}: {missing}"


@pytest.mark.parametrize("asked, settings", [
    ("The shadows on the table look too hard, can you soften them?", ("lop/light xn__inputsradius_mva", "lop/distantlight xn__inputsangle_zta")),
    ("use XPU", ("lop/karmarendersettings engine",)),
    ("denoise it", ("denois",)),
    ("I want the background behind the vase blurry", ("lop/camera fStop",)),
    ("make the door handle look like brushed metal", ("vop/mtlxstandard_surface metalness",)),
    ("kill the noise in the skin please", ("sssquality",)),
    ("the wood texture repeats and I can see it", ("hextiled",)),
])
def test_a_request_gets_the_settings_that_do_it(index, asked, settings):
    said = answer(index, asked)
    assert said.startswith("Settings that fit, Houdini 22.0.508") and all(s in said for s in settings), said
    assert "Read the scene first" in said, "the value may be held by another node"


@pytest.mark.parametrize("asked", [
    "light intensity", "karma motion blur", "camera", "denoiser", "karmarendersettings engine", "light::2.0", "camera fStop", "sop scatter density",
    "what does the light node do", "which parameters does the camera lop have", "make the vellumsolver faster",
    "the terrain needs softer slopes under this light", "the skeleton walks too fast for the camera", "the fire makes no smoke",
    "how do I make the water splash higher"])
def test_names_search_words_and_other_subjects_are_left_alone(index, asked):
    assert not answer(index, asked).startswith("Settings that fit"), asked


def test_a_setting_the_running_build_lacks_is_left_out(index, monkeypatch):
    row = look.Row("wobble", "lop/light xn__inputsradius_mva, lop/light no_such_setting", "Try it.")
    monkeypatch.setattr(look, "rows_for", lambda request, most=3: [row])
    said = answer(index, "make the light wobble please")
    assert "xn__inputsradius_mva" in said and "no_such_setting" not in said
    monkeypatch.setattr(look, "rows_for", lambda request, most=3: [row._replace(settings="lop/light no_such_setting")])
    assert not answer(index, "make the light wobble please").startswith("Settings that fit")


def test_the_longest_phrase_decides(index):
    asked = "the shadows of the sun are too hard"
    rows = look.rows_for(asked)
    assert rows and rows == look.rows_for(asked.upper()) and len(rows) <= 3


def test_three_of_the_longest_rows_fit_the_reply(index, monkeypatch):
    longest = sorted(look.ROWS, key=lambda r: -len(r.settings + r.how))[:3]
    monkeypatch.setattr(look, "rows_for", lambda request, most=3: longest)
    assert len(json.dumps(compact.compact_lookup(index, "make the light softer please"))) <= compact.COMPACT_CAP
