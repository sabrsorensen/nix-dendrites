import os
import shutil
import subprocess

import pytest

from media_health import media, theme
from media_health.config import Config
from media_health.store import Store


def src_clip(path, open_gop=False, srt=None):
    """40 s, 25 fps, keyframe every 2 s, black 9.5-10.5 s (end of the theme)."""
    x264 = "bframes=3:keyint=50:min-keyint=50:scenecut=0" + (":open_gop=1" if open_gop else "")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=40",
           "-f", "lavfi", "-i", "sine=duration=40"] + (["-i", srt] if srt else []) + \
          ["-vf", "drawbox=enable='between(t,9.5,10.5)':color=black:t=fill", "-map", "0:v", "-map", "1:a"] + \
          (["-map", "2:s", "-c:s", "srt"] if srt else []) + \
          ["-c:v", "libx264", "-preset", "fast", "-x264-params", x264, "-c:a", "aac", str(path)]
    subprocess.run(cmd, check=True)
    return str(path)


def second_part(src, outdir):
    subprocess.run(["mkvmerge", "-q", "-o", os.path.join(outdir, "p.mkv"), "--split", "timestamps:00:00:19.990", src], check=True)
    return os.path.join(outdir, "p-002.mkv")


def test_theme_end_is_middle_of_black_nearest_target():
    rec = {"blacks": [[3.0, 0.5], [50.5, 1.0], [70.0, 0.4]]}
    assert theme.theme_end(rec) == 51.0
    assert theme.theme_end({"blacks": [[9.5, 1.0]]}, window=(5, 15), target=10) == 10.0
    assert theme.theme_end({"blacks": [[200.0, 1.0]]}) is None


def test_theme_clips_overrunning_subtitles(tmp_path):
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:09,000 --> 00:00:11,300\nends 1.3 s after the theme cut\n")
    src = src_clip(tmp_path / "src.mkv", srt=str(srt))
    part = second_part(src, str(tmp_path))
    new, d_theme = theme.add(src, part, 10.0, False, str(tmp_path / "w"))
    assert abs(media.video_duration(new) - (d_theme + media.video_duration(part))) <= 0.6


def store_with_split(tmp_path, src, part_name="Show.S01E02.mkv"):
    out = tmp_path / "out"
    os.makedirs(out / "d", exist_ok=True)
    part = second_part(src, str(tmp_path))
    shutil.copy(part, out / "d" / part_name)
    shutil.copy(src, out / "d" / "Show.S01E01.mkv")      # stands in for part 1
    rel = "d/" + os.path.basename(src)
    st = Store(str(out))
    st.write_index({rel: {"rel": rel, "duration": 40.0, "blacks": [[9.5, 1.0]]}})
    st.put("done", rel, {"rel": rel, "outputs": ["d/Show.S01E01.mkv", "d/" + part_name],
                         "decision": {"cuts": [{"t": 20.0, "method": "copy"}]}})
    cfg = Config(data_root=str(tmp_path), stores={"downloads": str(out)}, roots={"downloads": str(tmp_path / "src")})
    return cfg, st, rel, str(out / "d" / part_name)


def test_theme_reencodes_when_lossless_join_breaks(tmp_path):
    os.makedirs(tmp_path / "src/d")
    src = src_clip(tmp_path / "src/d/Show.S01E01E02.mkv", open_gop=True)
    with pytest.raises(RuntimeError, match="decode"):
        theme.add(src, second_part(src, str(tmp_path)), 10.0, False, str(tmp_path / "w0"))
    cfg, st, rel, part = store_with_split(tmp_path, src)
    before = media.video_duration(part)
    res = theme.run(cfg, "downloads", {"pattern": "Show", "theme_end": [5, 15], "target": 10})
    assert res == {"ok": 1, "failed": 0}
    assert abs(media.video_duration(part) - (before + 10.0)) <= 0.6
    assert st.get("done", rel)["theme_added"] == 10.0


def test_theme_skips_listed_episodes(tmp_path):
    os.makedirs(tmp_path / "src/d")
    src = src_clip(tmp_path / "src/d/Show.S01E01E02.mkv")
    cfg, st, rel, part = store_with_split(tmp_path, src)
    before = media.video_duration(part)
    res = theme.run(cfg, "downloads", {"pattern": "Show", "theme_end": [5, 15], "target": 10, "skip": ["S01E02"]})
    assert res == {"ok": 1, "failed": 0}
    assert abs(media.video_duration(part) - before) < 0.05


def test_theme_on_smart_cut_part_decodes_cleanly_throughout(tmp_path):
    os.makedirs(tmp_path / "src/d")
    src = src_clip(tmp_path / "src/d/Show.S01E01E02.mkv")
    cfg, st, rel, part = store_with_split(tmp_path, src)
    assert media.smart_segment(src, part, 18.5, None, media.keyframes(src)) == "smart"
    d = st.get("done", rel)
    d["decision"]["cuts"] = [{"t": 18.5, "method": "exact"}]
    st.put("done", rel, d)
    res = theme.run(cfg, "downloads", {"pattern": "Show", "theme_end": [5, 15], "target": 10})
    assert res == {"ok": 1, "failed": 0}
    p = media.run(["ffmpeg", "-v", "error", "-i", part, "-map", "0:v", "-f", "null", "-"])
    assert p.returncode == 0 and not p.stderr.strip()
    assert abs(media.video_duration(part) - 31.5) < 0.6
