import subprocess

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


def smart_src(path, *vopts, seconds=24):
    """24 s, 24000/1001 fps, keyframe every 4.004 s, B-frames: like a web download."""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi",
                    "-i", "testsrc2=size=320x180:rate=24000/1001:duration={}".format(seconds),
                    "-f", "lavfi", "-i", "sine=duration={}".format(seconds), "-map", "0:v", "-map", "1:a", *vopts, "-c:a", "aac", str(path)], check=True)
    return str(path)


def x264(og=0):
    return ["-c:v", "libx264", "-preset", "fast", "-x264-params",
            "bframes=3:ref=4:keyint=96:min-keyint=96:scenecut=0:open_gop={}".format(og)]


def frames(path):
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-map", "0:v", "-fps_mode", "passthrough", "-f", "framemd5", "-"],
                         capture_output=True, text=True, check=True)
    assert not [line for line in out.stderr.splitlines() if line.strip()]
    return [line.split(",")[-1].strip() for line in out.stdout.splitlines() if line[:1] != "#"]


@pytest.fixture(scope="module")
def closed(tmp_path_factory):
    return smart_src(tmp_path_factory.mktemp("s") / "c.mkv", *x264())


def at(path, t):
    """Index of the first source frame shown at or after t."""
    return sum(p < t for p in media.frame_times(path))


def test_smart_segment_reencodes_only_up_to_next_keyframe(tmp_path, closed):
    out = str(tmp_path / "o.mkv")
    assert media.smart_segment(closed, out, 6.5, None, media.keyframes(closed)) == "smart"
    src, got = frames(closed), frames(out)
    assert len(got) == len(src) - at(closed, 6.5)
    tail = len(src) - at(closed, 8.0)
    assert got[-tail:] == src[-tail:]                     # everything from the 8.008 s keyframe is untouched
    assert got[:10] != src[at(closed, 6.5):][:10]         # the head really was re-encoded


def test_smart_segment_middle_part_stops_at_length(tmp_path, closed):
    out = str(tmp_path / "o.mkv")
    assert media.smart_segment(closed, out, 6.5, 9.5, media.keyframes(closed)) == "smart"
    src, got = frames(closed), frames(out)
    assert abs(len(got) - (at(closed, 16.0) - at(closed, 6.5))) <= 3     # a copied end is cut in decoding order
    first = at(closed, 8.0) - at(closed, 6.5)
    assert got[first:first + 24] == src[at(closed, 8.0):][:24]


def test_smart_segment_keeps_audio_in_step(tmp_path, closed):
    out = str(tmp_path / "o.mkv")
    media.smart_segment(closed, out, 6.5, None, media.keyframes(closed))
    pr = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time", "-of", "csv=p=0", out],
                        capture_output=True, text=True, check=True).stdout.split()
    starts = {line.split(",")[0]: float(line.split(",")[1]) for line in pr}
    assert abs(starts["video"] - starts["audio"]) < 0.05


@pytest.mark.parametrize("vopts", [x264(og=1), ["-c:v", "mpeg4"], ["-c:v", "libx264", "-g", "9999"]])
def test_smart_segment_falls_back_to_full_reencode(tmp_path, vopts):
    src = smart_src(tmp_path / "s.mkv", *vopts)
    out = str(tmp_path / "o.mkv")
    assert media.smart_segment(src, out, 6.5, None, media.keyframes(src)) == "full"
    assert abs(len(frames(out)) - (len(media.frame_times(src)) - at(src, 6.5))) <= 1


def test_smart_segment_leaves_no_temporary_files(tmp_path, closed):
    media.smart_segment(closed, str(tmp_path / "o.mkv"), 6.5, None, media.keyframes(closed))
    assert [p.name for p in tmp_path.iterdir()] == ["o.mkv"]


def test_smart_segment_keeps_timing_of_source_without_b_frames(tmp_path):
    # MKV keeps times in whole milliseconds; re-encoding at that precision put pictures out of order
    # one missing frame makes the average frame rate odd; the encoder used that as its time grid
    mkv = smart_src(tmp_path / "s.mkv", "-vf", "select='not(eq(n\\,100))'", "-fps_mode", "passthrough",
                    "-c:v", "libx264", "-preset", "fast", "-bf", "0",
                    "-x264-params", "keyint=96:min-keyint=96:scenecut=0", seconds=60)
    src = str(tmp_path / "s.mp4")           # like the web files that broke: millisecond times in a 1/16000 track
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", mkv, "-c", "copy", "-video_track_timescale", "16000", src], check=True)
    out = str(tmp_path / "o.mkv")
    # past 30 s the head is seeked to: the rounding showed only there
    assert media.smart_segment(src, out, 41.5, None, media.keyframes(src)) == "smart"
    t = media.frame_times(out)
    assert all(0.03 < b - a < 0.05 for a, b in zip(t, t[1:]))


def test_smart_segment_keeps_video_language(tmp_path):
    src = smart_src(tmp_path / "s.mkv", *x264(), "-metadata:s:v:0", "language=eng", "-metadata:s:a:0", "language=fre")
    out = str(tmp_path / "o.mkv")
    assert media.smart_segment(src, out, 6.5, None, media.keyframes(src)) == "smart"
    lang = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream_tags=language",
                           "-of", "csv=p=0", out], capture_output=True, text=True, check=True).stdout.split()
    assert lang == ["eng", "fre"]


def cue_times(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "s:0", "-show_entries", "packet=pts_time",
                          "-of", "csv=p=0", path], capture_output=True, text=True, check=True).stdout
    return [round(float(x.strip(",")), 2) for x in out.split()]


@pytest.mark.parametrize("ext", ["mkv", "mp4"])
def test_smart_segment_keeps_subtitles_in_step(tmp_path, ext):
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:45,000 --> 00:00:46,000\nfirst\n\n2\n00:00:55,000 --> 00:00:56,000\nsecond\n")
    src = str(tmp_path / ("s." + ext))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24000/1001:duration=60",
                    "-f", "lavfi", "-i", "sine=duration=60", "-i", str(srt), "-map", "0:v", "-map", "1:a", "-map", "2:s"]
                   + x264() + ["-c:a", "aac", "-c:s", "srt" if ext == "mkv" else "mov_text", src], check=True)
    out = str(tmp_path / "o.mkv")
    # past 30 s: the audio and subtitles are cut with a seek before the start
    assert media.smart_segment(src, out, 41.5, None, media.keyframes(src)) == "smart"
    assert [abs(a - b) < 0.1 for a, b in zip(cue_times(out), [3.5, 13.5])] == [True, True]
