"""The exact build's LOP knowledge file is chosen before the per-major one."""
import hashlib
import json
import sys
import types

from synapse.core import lop_knowledge


def _hou(monkeypatch, build):
    mod = types.ModuleType("hou")
    mod.applicationVersion = lambda: tuple(int(x) for x in build.split("."))
    mod.applicationVersionString = lambda: build
    monkeypatch.setitem(sys.modules, "hou", mod)


def _stamp(value):
    return hashlib.blake2b(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8"),
                           digest_size=16).hexdigest()


def _lop(path, build):
    content = {"entries": {"marker": {"build": build}}}
    path.write_text(json.dumps({"schema": lop_knowledge.CATALOG_SCHEMA, "houdini_version": build,
                                "blake2b": _stamp(content), "content": content}), encoding="utf-8")


def test_lop_knowledge_exact_build_file_first(monkeypatch, tmp_path):
    monkeypatch.setattr(lop_knowledge, "_PKG", tmp_path / "lop_solaris_knowledge_21.json")
    monkeypatch.setattr(lop_knowledge, "_CACHE", {})
    _lop(tmp_path / "lop_solaris_knowledge_22.json", "22.0.400")
    _hou(monkeypatch, "22.0.508")
    assert lop_knowledge.load_lop_catalog(strict=False) is None
    _lop(tmp_path / "lop_solaris_knowledge_22.0.508.json", "22.0.508")
    assert lop_knowledge.load_lop_catalog()["houdini_version"] == "22.0.508"
    _hou(monkeypatch, "22.0.400")
    assert lop_knowledge.load_lop_catalog()["houdini_version"] == "22.0.400"
