import os

import pytest

from media_health import split
from media_health.config import Config, Instance
from tests.fakearr import FakeSonarr, add_series
from tests.fakehttp import FakeServer


def sonarr_server(series_id, title):
    return FakeServer({("GET", "/api/v3/parse"): {"series": {"id": series_id, "title": title}},
                       ("GET", "/api/v3/episode"): [{"id": 1, "seasonNumber": 1, "episodeNumber": 1, "title": "Pilot",
                                                     "hasFile": False}],
                       ("GET", "/api/v3/episodefile"): []})


@pytest.fixture
def two(tmp_path):
    a, b = sonarr_server(10, "Big"), sonarr_server(70, "Big")
    yield a, b
    a.close()
    b.close()


def test_library_files_are_looked_up_in_the_instance_that_owns_them(tmp_path, two):
    root = tmp_path / "media"
    f = root / "4k_shows" / "Big" / "Season 1" / "Big.S01E01.mkv"
    f.parent.mkdir(parents=True)
    f.write_text("")
    cfg = Config(data_root=str(root), stores={"library": str(tmp_path / "lib")}, roots={"library": str(root)},
                 instances=[Instance("sonarr", "sonarr", two[0].url, "k", [str(root / "tv_shows")]),
                            Instance("sonarr4k", "sonarr", two[1].url, "k", [str(root / "4k_shows")])])
    meta = split.episodes(cfg, "library", log=lambda *_: None)
    assert meta["4k_shows/Big/Season 1/Big.S01E01.mkv"]["sonarr"] == {"instance": "sonarr4k", "id": 70, "title": "Big"}


def test_multi_episode_library_files_come_from_sonarr(tmp_path):
    root = str(tmp_path / "media")
    son = FakeSonarr("sonarr", root + "/tv_shows")
    add_series(son, {7: [{"id": 1, "s": 1, "e": 4, "title": "A", "file_id": 9, "file": root + "/tv_shows/S/Season 1/S.S01E04E05.mkv"},
                         {"id": 2, "s": 1, "e": 5, "title": "B", "file_id": 9, "file": root + "/tv_shows/S/Season 1/S.S01E04E05.mkv"},
                         {"id": 3, "s": 1, "e": 6, "title": "C", "file_id": 10, "file": root + "/tv_shows/S/Season 1/S.S01E06.mkv"}],
                     8: [{"id": 4, "s": 1, "e": 1, "title": "D", "file_id": 11, "file": "/elsewhere/x.mkv"},
                         {"id": 5, "s": 1, "e": 2, "title": "E", "file_id": 11, "file": "/elsewhere/x.mkv"}]})
    cfg = Config(data_root=root, stores={}, roots={"library": root})
    assert split.multi_episode_library_files(cfg, [son]) == ["tv_shows/S/Season 1/S.S01E04E05.mkv"]
