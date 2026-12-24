"""The remembered layout direction: vertical by default, horizontal on request."""
import pytest

from synapse.core import layout_direction as ld


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "prefs" / "direction.json"
    monkeypatch.setenv(ld.PATH_ENV, str(path))
    return path


def test_vertical_until_the_artist_chooses(store):
    assert ld.current_direction() == "vertical"
    assert not store.exists()


def test_choice_is_remembered_and_can_go_back(store):
    assert ld.set_direction("horizontal") is True
    assert ld.current_direction() == "horizontal"
    assert ld.set_direction("vertical") is True
    assert ld.current_direction() == "vertical"
    assert [p.name for p in store.parent.iterdir()] == ["direction.json"]


@pytest.mark.parametrize("raw", [b"", b"{", b"[]", b'{"direction": "diagonal"}', b"\xff\xfe"])
def test_damaged_file_reads_vertical(store, raw):
    store.parent.mkdir()
    store.write_bytes(raw)
    assert ld.current_direction() == "vertical"


def test_wires_are_smooth_until_turned_off_and_neither_choice_loses_the_other(store):
    assert ld.smooth_wires() is True
    assert ld.set_direction("horizontal") and ld.set_smooth_wires(False)
    assert (ld.current_direction(), ld.smooth_wires()) == ("horizontal", False)
    assert ld.set_direction("vertical") and ld.smooth_wires() is False
    assert ld.set_smooth_wires(True) and ld.smooth_wires() is True


def test_a_file_from_an_older_version_means_smooth(store):
    store.parent.mkdir()
    store.write_bytes(b'{"direction": "horizontal"}')
    assert (ld.current_direction(), ld.smooth_wires()) == ("horizontal", True)


def test_unknown_direction_is_refused(store):
    with pytest.raises(ValueError):
        ld.set_direction("diagonal")


def test_unwritable_location_reports_false(tmp_path):
    (tmp_path / "file").write_text("x")
    assert ld.set_direction("horizontal", tmp_path / "file" / "d.json") is False
