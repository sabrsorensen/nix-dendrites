import json
import os

import pytest

from media_health import media, split
from media_health.config import Config
from media_health.store import Store
from tests.clips import make_clip

NAME = "Show.S01E01E02.1080p.WEB-DL.AAC2.0.H.264-GRP.mkv"


def cfg_for(tmp_path):
    return Config(data_root=str(tmp_path), stores={"downloads": str(tmp_path / "out")},
                  roots={"downloads": str(tmp_path / "src")}, jobs=2)


@pytest.fixture(scope="module")
def double(tmp_path_factory):
    d = tmp_path_factory.mktemp("src")
    srt = d / "s.srt"
    # a cue that runs 3 s past the end of the video: the container outlasts the picture
    srt.write_text("1\n00:06:35,000 --> 00:06:43,000\nlast line\n")
    return make_clip(d / NAME, 400, blacks=[(199.5, 200.5)], srt=str(srt))


def scanned(tmp_path, double):
    cfg = cfg_for(tmp_path)
    os.makedirs(cfg.roots["downloads"])
    os.link(double, os.path.join(cfg.roots["downloads"], NAME))
    split.scan(cfg, "downloads", jobs=1)
    return cfg, Store(cfg.stores["downloads"])


def test_two_episode_file_splits_losslessly_into_200s_parts(tmp_path, double):
    cfg, st = scanned(tmp_path, double)
    a = split.analyze(st.index(), {})[NAME]
    assert a["status"] == "auto" and a["n"] == 2
    kfs = st.get("keyframes", NAME)["kf"]
    d = split.auto_decision(NAME, a, kfs)
    assert d["cuts"] == [{"t": 200.0, "method": "copy"}]
    outs = split.split_file(cfg, st, NAME, d)
    assert [os.path.basename(o) for o in outs] == ["Show.S01E01.1080p.WEB-DL.AAC2.0.H.264-GRP.mkv",
                                                   "Show.S01E02.1080p.WEB-DL.AAC2.0.H.264-GRP.mkv"]
    for o in outs:
        assert abs(media.video_duration(o) - 200.0) <= 0.1


def test_split_verifies_video_length_not_container(tmp_path, double):
    cfg, st = scanned(tmp_path, double)
    outs = split.split_file(cfg, st, NAME, {"season": 1, "episodes": [1, 2], "cuts": [{"t": 200.0, "method": "copy"}]})
    assert media.probe_duration(outs[1]) - media.video_duration(outs[1]) > 2   # the trap is really there
    assert abs(media.video_duration(outs[1]) - 200.0) <= 0.1


def test_apply_reads_done_from_local_listing_on_server(tmp_path, double):
    cfg, st = scanned(tmp_path, double)
    d = {"rel": NAME, "status": "approved", "by": "test", "season": 1, "episodes": [1, 2],
         "cuts": [{"t": 200.0, "method": "copy"}]}
    st.put("decision", NAME, d)
    # stale summary from an earlier failed attempt; its per-file record was deleted to retry
    with open(os.path.join(st.db, "done.json"), "w") as f:
        json.dump({NAME: {"rel": NAME, "error": "old failure", "decision": d}}, f)
    split.apply(cfg, "downloads")
    assert "outputs" in st.get("done", NAME)
    assert "outputs" in st.done_index()[NAME]


def rec(dur, blacks=()):
    return {"duration": dur, "blacks": [list(b) for b in blacks]}


def series_index(extra):
    idx = {"Kid.Show.S01E0{}.1080p.WEB-DL.mkv".format(i): rec(1320) for i in range(1, 5)}
    idx.update(extra)
    return idx


def test_mislabelled_double_goes_to_review_with_reason():
    rel = "Kid.Show.S01E05.1080p.WEB-DL.mkv"
    a = split.analyze(series_index({rel: rec(2640, [(1319.5, 1.0)])}), {})[rel]
    assert a["status"] == "review"
    assert "filename says 1 episode(s), duration suggests 2" in a["reasons"]


def test_double_length_special_matching_sonarr_runtime_is_single():
    rel = "Kid.Show.S01E05.1080p.WEB-DL.mkv"
    meta = {rel: {"check": {"verdict": "no-titles"}, "runtime": {"1-5": 44}}}
    a = split.analyze(series_index({rel: rec(2640, [(1319.5, 1.0)])}), meta)[rel]
    assert a["status"] == "single" and a["n"] == 1


def test_exact_cut_copies_everything_after_the_next_keyframe(tmp_path):
    from tests.test_media import at, frames, smart_src, x264
    cfg = cfg_for(tmp_path)
    root, st = cfg.roots["downloads"], Store(cfg.stores["downloads"])
    os.makedirs(os.path.join(root, "d"), exist_ok=True)
    rel = "d/Show.S01E01E02.mkv"
    src = smart_src(os.path.join(root, rel), *x264())
    dec = {"rel": rel, "season": 1, "episodes": [1, 2], "cuts": [{"t": 6.5, "method": "exact"}]}
    outs = split.split_file(cfg, st, rel, dec)
    want, got = frames(src), frames(outs[1])
    tail = len(want) - at(src, 8.0)
    assert got[-tail:] == want[-tail:]
    assert got[:10] != want[at(src, 6.5):][:10]
