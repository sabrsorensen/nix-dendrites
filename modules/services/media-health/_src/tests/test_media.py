import pytest

from media_health import media
from tests.clips import make_clip


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    return make_clip(tmp_path_factory.mktemp("m") / "a.mkv", 60, blacks=[(29.5, 30.5)])


def test_black_detect_finds_the_black(clip):
    blacks = media.black_detect(clip)
    assert len(blacks) == 1
    s, d = blacks[0]
    assert abs(s - 29.5) < 0.15 and abs(d - 1.0) < 0.2


def test_keyframes_every_five_seconds(clip):
    assert media.keyframes(clip)[:4] == [0.0, 5.0, 10.0, 15.0]


def test_durations(clip):
    assert abs(media.probe_duration(clip) - 60) < 0.1
    assert abs(media.video_duration(clip) - 60) < 0.15


def test_place_cut_prefers_keyframe_inside_black():
    assert media.place_cut([29.5, 1.0], [25.0, 30.0, 35.0]) == {"t": 30.0, "method": "copy"}
    assert media.place_cut([31.0, 1.0], [25.0, 30.0, 35.0]) == {"t": 31.5, "method": "exact"}


def test_snap_method():
    assert media.snap_method(30.01, [30.0]) == "copy"
    assert media.snap_method(30.5, [30.0]) == "exact"
