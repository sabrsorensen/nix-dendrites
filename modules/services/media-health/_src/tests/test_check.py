import json
import os
import subprocess

import pytest

from media_health import check
from media_health.config import Config
from tests.clips import make_clip


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + list(args), check=True)


VIDEO = ["-f", "lavfi", "-i", "testsrc=size=160x90:rate=10:duration=20"]


@pytest.fixture(scope="module")
def good(tmp_path_factory):
    return make_clip(tmp_path_factory.mktemp("c") / "good.mkv", 20)


def test_good_file_has_no_problems(good):
    r = check.check_file(good)
    assert r["problems"] == [] and r["issues"] == [] and r["container"] == "mkv"


def test_truncated_file_has_no_video_at_the_end(tmp_path, good):
    p = tmp_path / "cut.mkv"
    with open(good, "rb") as f:
        data = f.read()
    p.write_bytes(data[: len(data) * 6 // 10])
    probs = check.check_file(str(p))["problems"]
    assert any(x.startswith("no video in the last 3s") or x.startswith("end of file won't decode") for x in probs)


def test_mkvmerge_webvtt_is_an_unreadable_subtitle_track(tmp_path, good):
    vtt = tmp_path / "s.vtt"
    vtt.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhello\n")
    p = str(tmp_path / "vtt.mkv")
    subprocess.run(["mkvmerge", "-q", "-o", p, good, str(vtt)], check=True)
    assert any(x.startswith("unreadable subtitle track") for x in check.check_file(p)["problems"])


def test_video_only_has_no_audio_track(tmp_path):
    p = str(tmp_path / "v.mkv")
    ff(*VIDEO, "-c:v", "libx264", "-preset", "ultrafast", p)
    assert "no audio track" in check.check_file(p)["problems"]


def test_mp4_container_is_reported(tmp_path):
    p = str(tmp_path / "a.mp4")
    ff(*VIDEO, "-c:v", "libx264", "-preset", "ultrafast", p)
    assert check.check_file(p)["container"] == "mp4"


def test_end_gap_measures_container_past_last_video_frame(tmp_path, good):
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:18,000 --> 00:00:26,000\nruns on\n")
    p = str(tmp_path / "gap.mkv")
    subprocess.run(["mkvmerge", "-q", "-o", p, good, str(srt)], check=True)
    assert check.check_file(good)["end_gap"] < 0.3
    assert 5.5 < check.check_file(p)["end_gap"] < 6.5


def test_hi10p_is_an_issue(tmp_path):
    p = str(tmp_path / "h.mkv")
    ff(*VIDEO, "-f", "lavfi", "-i", "sine=duration=20", "-c:v", "libx264", "-preset", "ultrafast",
       "-pix_fmt", "yuv420p10le", "-c:a", "aac", p)
    assert any(x.startswith("10-bit H.264") for x in check.check_file(p)["issues"])


def test_run_is_incremental(tmp_path, good):
    lib = tmp_path / "lib"
    lib.mkdir()
    os.link(good, lib / "a.mkv")
    cfg = Config(data_root=str(tmp_path), stores={}, roots={}, jobs=2)
    res = str(tmp_path / "results.jsonl")
    assert check.run(cfg, [str(lib)], res) == 1
    assert check.run(cfg, [str(lib)], res) == 0
    rows = [json.loads(l) for l in open(res)]
    assert len(rows) == 1 and rows[0]["path"] == str(lib / "a.mkv")
    assert check.latest(res)[str(lib / "a.mkv")]["problems"] == []
