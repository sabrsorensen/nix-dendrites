import hashlib
import json
import os
import subprocess

import pytest

from media_health import fix, media


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y"] + list(args), check=True)


VIDEO = ["-f", "lavfi", "-i", "testsrc=size=160x90:rate=10:duration=8"]
TONE = ["-f", "lavfi", "-i", "sine=frequency=440:duration=8:sample_rate=48000"]


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_HEALTH_NO_GPU", "1")
    return fix.Context(stage=str(tmp_path / "stage"), undo_dir=str(tmp_path / "undo"),
                       log=str(tmp_path / "fix.jsonl"), reserve=0)


def tracks(path):
    return fix.identify(path)["tracks"]


def audio(path):
    return [(t["properties"]["codec_id"], bool(t["properties"].get("default_track")))
            for t in tracks(path) if t["type"] == "audio"]


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha1(f.read()).hexdigest()


def dts_file(path, with_ac3=False):
    args = VIDEO + TONE + (TONE if with_ac3 else []) + ["-map", "0:v", "-map", "1:a"] + \
        (["-map", "2:a"] if with_ac3 else []) + ["-c:v", "libx264", "-preset", "ultrafast",
                                                  "-c:a:0", "dca", "-strict", "-2", "-ac", "2"]
    if with_ac3:
        args += ["-c:a:1", "ac3", "-disposition:a:1", "0", "-metadata:s:a:1", "language=eng"]
    ff(*args, "-metadata:s:a:0", "language=eng", "-disposition:a:0", "default", str(path))
    return str(path)


def vtt_file(path, tmp_path):
    vtt = tmp_path / "s.vtt"
    vtt.write_text("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhello\n\n00:00:03.000 --> 00:00:04.000\n<c.yellow>there</c>\n")
    av = str(path) + ".av.mkv"
    ff(*VIDEO, *TONE, "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", av)
    # mkvmerge stores .vtt as S_TEXT/WEBVTT - the form found in the library (ffmpeg can't read it)
    subprocess.run(["mkvmerge", "-q", "-o", str(path), av, str(vtt)], check=True)
    return str(path)


def test_vtt_with_style_block_and_no_blank_after_header_keeps_every_cue():
    lines = ["WEBVTT", "STYLE", "::cue { color: yellow }", "", "NOTE hello", "",
             "00:01.000 --> 00:02.000 align:start", "<v Bob>one</v>", "",
             "01:00:03.500 --> 01:00:04.000", "<i>two</i> &amp; more", "",
             "00:05.000 --> 00:06.000", "three"]
    srt = fix.vtt_to_srt(lines)
    assert srt.count("-->") == 3
    assert "00:00:01,000 --> 00:00:02,000\none" in srt
    assert "<i>two</i> & more" in srt
    assert fix.vtt_to_srt(["WEBVTT", "00:00:01.000 --> 00:00:02.000", "x"]).count("-->") == 1


def test_dts_default_gains_ac3_default_and_keeps_dts(tmp_path, ctx):
    p = dts_file(tmp_path / "a.mkv")
    assert fix.process(p, ctx)["result"] == "fixed"
    assert audio(p) == [("A_AC3", True), ("A_DTS", False)]


def test_existing_ac3_is_promoted_instead_of_adding_one(tmp_path, ctx):
    p = dts_file(tmp_path / "a.mkv", with_ac3=True)
    res = fix.process(p, ctx)
    assert res["result"] == "fixed" and "make existing" in res["actions"][0]
    assert audio(p) == [("A_AC3", True), ("A_DTS", False)]


def test_fix_preserves_hardlinked_original(tmp_path, ctx):
    p = dts_file(tmp_path / "lib.mkv")
    seed = str(tmp_path / "seeding.mkv")
    os.link(p, seed)
    ino, digest = os.stat(seed).st_ino, sha(seed)
    assert fix.process(p, ctx)["result"] == "fixed"
    assert os.stat(seed).st_ino == ino and sha(seed) == digest
    assert os.stat(p).st_ino != ino


def test_webvtt_converted_then_undo_restores_it(tmp_path, ctx):
    p = vtt_file(tmp_path / "a.mkv", tmp_path)
    assert [t["properties"]["codec_id"] for t in tracks(p) if t["type"] == "subtitles"] == ["S_TEXT/WEBVTT"]
    assert fix.process(p, ctx)["result"] == "fixed"
    assert [t["properties"]["codec_id"] for t in tracks(p) if t["type"] == "subtitles"] == ["S_TEXT/UTF8"]
    fix.undo(p, ctx)
    assert [t["properties"]["codec_id"] for t in tracks(p) if t["type"] == "subtitles"] == ["S_TEXT/WEBVTT"]


def test_mp4_with_mov_text_and_data_track_remuxes_to_mkv(tmp_path, ctx):
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\nhello\n")
    p = str(tmp_path / "Show.S01E01.mp4")
    ff(*VIDEO, *TONE, "-i", str(srt), "-map", "0:v", "-map", "1:a", "-map", "2:s", "-c:v", "libx264",
       "-preset", "ultrafast", "-c:a", "aac", "-c:s", "mov_text", "-timecode", "00:00:00:00", p)
    assert "data" in media.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", p]).stdout
    before = media.video_duration(p)
    res = fix.process(p, ctx)
    new = str(tmp_path / "Show.S01E01.mkv")
    assert res["result"] == "fixed" and res["new_path"] == new
    assert not os.path.exists(p) and os.path.exists(new)
    assert [t["properties"]["codec_id"] for t in tracks(new) if t["type"] == "subtitles"] == ["S_TEXT/UTF8"]
    assert abs(media.video_duration(new) - before) < 0.15
    fix.undo(new, ctx)
    assert os.path.exists(p) and not os.path.exists(new)


def test_hi10p_becomes_10bit_hevc(tmp_path, ctx):
    p = str(tmp_path / "a.mkv")
    ff(*VIDEO, *TONE, "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "ultrafast",
       "-pix_fmt", "yuv420p10le", "-c:a", "aac", p)
    assert "hi10p" in fix.plan_file(p)["kinds"]
    assert fix.process(p, ctx)["result"] == "fixed"
    out = media.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,pix_fmt",
                     "-of", "csv=p=0", p]).stdout.strip()
    assert out == "hevc,yuv420p10le"


def test_nothing_to_do_leaves_file_alone(tmp_path, ctx):
    p = str(tmp_path / "a.mkv")
    ff(*VIDEO, *TONE, "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", p)
    digest = sha(p)
    assert fix.process(p, ctx)["result"] == "nothing to do" and sha(p) == digest
    assert json.loads(open(ctx.log).read().splitlines()[-1])["result"] == "nothing to do" if os.path.exists(ctx.log) else True


def test_remux_original_survives_the_trash_purge(tmp_path, ctx):
    from media_health import heal
    p = str(tmp_path / "Old.S01E01.mp4")
    ff(*VIDEO, *TONE, "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", p)
    year_ago = os.stat(p).st_mtime - 365 * 86400
    os.utime(p, (year_ago, year_ago))
    assert fix.process(p, ctx)["result"] == "fixed"
    heal.purge_trash(ctx.stage, days=14)
    fix.undo(str(tmp_path / "Old.S01E01.mkv"), ctx)
    assert os.path.exists(p)


def test_reserve_comes_from_the_config():
    from media_health.config import Config
    cfg = Config(data_root="/m", stores={}, roots={}, state_dir="/s", min_free_gb=3000)
    assert fix.context(cfg).reserve == 3000e9
    assert fix.context(Config(data_root="/m", stores={}, roots={})).reserve == 200e9


def test_fix_is_skipped_below_the_reserve(tmp_path, ctx, monkeypatch):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x" * 1000)
    ctx.reserve = 3000e9
    monkeypatch.setattr(fix, "plan_file", lambda path: {"kinds": ["remux_mp4"], "actions": []})
    monkeypatch.setattr(fix.shutil, "disk_usage", lambda p: type("U", (), {"free": 2999e9})())
    assert fix.process(str(f), ctx)["result"] == fix.LOW_DISK
    assert f.read_bytes() == b"x" * 1000
