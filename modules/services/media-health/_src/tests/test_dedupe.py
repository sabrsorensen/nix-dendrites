import os

from media_health import dedupe
from media_health.config import Config


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def test_links_only_byte_identical_pairs(tmp_path):
    root = str(tmp_path)
    same = os.urandom(300_000)
    diff_a, diff_b = os.urandom(400_000), bytearray(os.urandom(400_000))   # same size as each other, not as A
    dl = write(root + "/downloads/completed/sonarr/A.S01E01.mkv", same)
    lib = write(root + "/tv_shows/A/Season 1/A - S01E01.mkv", same)
    write(root + "/downloads/completed/sonarr/B.S01E01.mkv", diff_a)
    other = write(root + "/tv_shows/B/Season 1/B - S01E01.mkv", bytes(diff_b))
    cfg = Config(data_root=root, stores={}, roots={}, state_dir=str(tmp_path / "state"))
    cands = dedupe.candidates(cfg, set(), min_size=1000)
    assert sorted(c[0] for c in cands) == sorted([lib, other])
    res = dedupe.apply(cfg, min_size=1000)
    assert sorted(r["result"] for r in res) == ["different content", "linked"]
    assert os.stat(lib).st_ino == os.stat(dl).st_ino
    assert os.stat(other).st_nlink == 1
    assert dedupe.candidates(cfg, set(), min_size=1000) == [(other, [root + "/downloads/completed/sonarr/B.S01E01.mkv"])]


def test_library_roots_are_only_the_configured_video_libraries(tmp_path):
    for d in ("tv_shows", "movies", "photos", "music", "downloads/completed"):
        os.makedirs(tmp_path / d)
    cfg = Config(data_root=str(tmp_path), stores={}, roots={})
    downloads, libs = dedupe.roots(cfg)
    assert sorted(os.path.basename(x) for x in libs) == ["movies", "tv_shows"]
