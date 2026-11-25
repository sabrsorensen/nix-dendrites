"""ffprobe / ffmpeg / mkvmerge primitives."""

import os
import re
import subprocess

NICE = ["nice", "-n", "15"]
RENDER_NODE = "/dev/dri/renderD128"
VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".ts", ".wmv"}
BLACK_RE = re.compile(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)")


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def probe_duration(path):
    p = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path])
    try:
        return float(p.stdout.strip())
    except ValueError:
        raise RuntimeError("ffprobe failed: " + p.stderr.strip()[-300:]) from None


def video_duration(path):
    """End of the last video frame (a subtitle cue can make the container outlast the picture)."""
    total = probe_duration(path)
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-read_intervals", "{}%".format(max(0, total - 30)),
               "-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", path]).stdout
    ends = []
    for line in out.splitlines():
        try:
            pts, dur = line.split(",")[:2]
            ends.append(float(pts) + (float(dur) if dur not in ("", "N/A") else 0))
        except ValueError:
            pass
    return max(ends) if ends else total


def vaapi_env():
    """os.environ if Intel VAAPI works here (the package wrapper sets LIBVA_*), else None."""
    if os.environ.get("MEDIA_HEALTH_NO_GPU") or not os.environ.get("LIBVA_DRIVER_NAME") \
            or not os.access(RENDER_NODE, os.R_OK | os.W_OK):
        return None
    p = run(["ffmpeg", "-v", "error", "-init_hw_device", "vaapi=va:" + RENDER_NODE, "-f", "lavfi",
             "-i", "nullsrc", "-t", "0.1", "-f", "null", "-"])
    return dict(os.environ) if p.returncode == 0 else None


def _blacks(stderr):
    return [[round(float(a), 3), round(float(b) - float(a), 3)] for a, b in BLACK_RE.findall(stderr)]


def black_detect(path, gpu=False):
    if gpu:
        p = run(NICE + ["ffmpeg", "-nostats", "-hide_banner", "-hwaccel", "vaapi", "-hwaccel_device", RENDER_NODE,
                        "-hwaccel_output_format", "vaapi", "-i", path, "-an", "-sn", "-dn", "-vf",
                        "scale_vaapi=w=320:h=180:format=nv12,hwdownload,format=nv12,blackdetect=d=0.2:pix_th=.1",
                        "-f", "null", "-"])
        if p.returncode == 0:
            return _blacks(p.stderr)
        # unsupported codec etc. -> CPU
    p = run(NICE + ["ffmpeg", "-nostats", "-hide_banner", "-threads", "1", "-skip_loop_filter", "all",
                    "-i", path, "-an", "-sn", "-dn", "-vf", "blackdetect=d=0.2:pix_th=.1", "-f", "null", "-"])
    if p.returncode:
        raise RuntimeError("blackdetect failed: " + p.stderr.strip()[-300:])
    return _blacks(p.stderr)


def keyframes(path):
    """Container keyframe timestamps (where mkvmerge can cut). Reads packets only."""
    p = run(NICE + ["ffprobe", "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "packet=pts_time,flags", "-of", "csv=p=0", path])
    out = []
    for line in p.stdout.splitlines():
        pts, _, flags = line.partition(",")
        if "K" in flags and pts not in ("", "N/A"):
            out.append(round(float(pts), 3))
    return sorted(out)


def place_cut(black, kfs):
    """A keyframe inside the black -> lossless 'copy' cut; otherwise 'exact' (re-encode the next part)."""
    s, d = black
    inside = [k for k in kfs if s <= k <= s + d]
    if inside:
        return {"t": min(inside, key=lambda k: abs(k - (s + d / 2))), "method": "copy"}
    return {"t": round(s + d / 2, 3), "method": "exact"}


def snap_method(t, kfs, tol=0.02):
    return "copy" if any(abs(k - t) <= tol for k in kfs) else "exact"


def ffmpeg_segment(src, out, start, length, reencode):
    """Copy (start on a keyframe) or re-encode one segment. Input seek gets close fast; the
    output-side seek trims stream-copied audio/subtitles exactly."""
    pre = max(0.0, start - 30) if reencode else start
    cmd = NICE + ["ffmpeg", "-v", "error", "-y", "-ss", str(pre), "-i", src]
    if start - pre > 0:
        cmd += ["-ss", str(start - pre)]
    if length is not None:
        cmd += ["-t", str(length)]
    cmd += ["-map", "0:v:0", "-map", "0:a?", "-map", "0:s?", "-c", "copy"]
    if not src.lower().endswith(".mkv"):
        cmd += ["-c:s", "srt"]
    if reencode:
        cmd += ["-c:v", "libx264", "-crf", "18", "-preset", "medium"]
    cmd.append(out)
    p = run(cmd)
    if p.returncode:
        raise RuntimeError("ffmpeg failed: " + p.stderr.strip()[-300:])


def fmt(s):
    return "{:02d}:{:02d}:{:05.2f}".format(int(s // 3600), int(s % 3600 // 60), s % 60)


def ts_str(s):
    return "{:02d}:{:02d}:{:06.3f}".format(int(s // 3600), int(s % 3600 // 60), s % 60)
