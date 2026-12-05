"""ffprobe / ffmpeg / mkvmerge primitives."""

import json
import os
import re
import shutil
import subprocess
import tempfile

NICE = ["nice", "-n", "15"]
SEEK_PAST = 0.25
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
    """A keyframe inside the black -> lossless 'copy' cut; otherwise 'exact' (re-encode up to the next keyframe)."""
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


def frame_times(path):
    """Display time of every video frame, in order. Reads packets only."""
    out = run(NICE + ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                      "-of", "csv=p=0", path]).stdout
    return sorted(float(x) for x in (line.strip().strip(",") for line in out.splitlines()) if x not in ("", "N/A"))


def _ff(args):
    p = run(NICE + ["ffmpeg", "-v", "error", "-y", "-nostdin"] + args)
    if p.returncode:
        raise RuntimeError("ffmpeg failed: " + p.stderr.strip()[-300:])
    return p


def _picture_hashes(args):
    p = _ff(args + ["-map", "0:v:0", "-fps_mode", "passthrough", "-f", "framemd5", "-"])
    if p.stderr.strip():
        raise RuntimeError("doesn't decode cleanly: " + p.stderr.strip()[-300:])
    return [line.split(",")[-1].strip() for line in p.stdout.splitlines() if line[:1] != "#"]


def _has_subtitles(path):
    return bool(run(["ffprobe", "-v", "error", "-select_streams", "s", "-show_entries", "stream=index", "-of", "csv=p=0",
                     path]).stdout.strip())


def _smart_join(src, out, start, length, kf, times, work):
    """Re-encode [start, kf), copy the rest. Raises RuntimeError if the result doesn't check out."""
    end = float("inf") if length is None else start + length
    want = [t - start for t in times if start - 0.001 <= t < end - 0.001]
    n_head = sum(start - 0.001 <= t < kf - 0.001 for t in times)
    if not n_head:
        raise RuntimeError("nothing to re-encode")
    pre = max(0.0, start - 30)
    # MPEG-TS pieces with the decoder settings repeated at each keyframe: the two halves have different ones
    ts = ["-bsf:v", "h264_mp4toannexb,dump_extra=freq=keyframe", "-f", "mpegts"]
    head, tail, video, rest = (os.path.join(work, n) for n in ("head.ts", "tail.ts", "video.mkv", "rest.mkv"))
    _ff(["-ss", str(pre), "-i", src, "-ss", str(max(0.0, start - pre - 0.001)), "-map", "0:v:0", "-fps_mode", "passthrough",
         "-frames:v", str(n_head), "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-x264-params", "sps-id=1",
         # a coarser time grid (ms, or 1/average-rate) can pull two pictures onto one time: keep the source's own times
         "-enc_time_base", "1/90000"] + ts + [head])
    # ffmpeg seeks a few frames early when there are B-frames, so aim past the keyframe to land on it
    _ff(["-ss", str(kf + SEEK_PAST), "-i", src] + ([] if length is None else ["-t", str(end - kf - SEEK_PAST)])
        + ["-map", "0:v:0", "-c", "copy"] + ts + [tail])
    listing = os.path.join(work, "list.txt")
    with open(listing, "w", encoding="utf-8") as f:
        f.write("file head.ts\nfile tail.ts\n")
    # the MPEG-TS pieces drop the video track's tags (language, name): take them from the source
    _ff(["-f", "concat", "-i", listing, "-i", src, "-map", "0:v:0", "-map_metadata:s:v:0", "1:s:v:0", "-c", "copy", video])
    # MP4 subtitles have to become SRT for MKV. Converting while cutting ignores the output-side seek (they came out
    # 30 s late), so convert the whole track first and cut the copy like the audio.
    subs, k = src, 0
    if not src.lower().endswith(".mkv") and _has_subtitles(src):
        subs, k = os.path.join(work, "subs.mkv"), 1
        _ff(["-i", src, "-map", "0:s", "-c:s", "srt", subs])
    _ff(["-ss", str(pre), "-i", src] + (["-ss", str(pre), "-i", subs] if k else []) + ["-ss", str(start - pre)]
        + ([] if length is None else ["-t", str(length)])
        + ["-map", "0:a?", "-map", "{}:s?".format(k), "-c", "copy", rest])
    joined = os.path.join(work, "joined.mkv")
    _ff(["-i", video, "-i", rest, "-map", "0:v:0", "-map", "1:a?", "-map", "1:s?", "-map_chapters", "1",
         "-map_metadata", "1", "-c", "copy", joined])
    got = frame_times(joined)
    if abs(len(got) - len(want)) > (0 if length is None else 3):
        raise RuntimeError("{} frames, expected {}".format(len(got), len(want)))
    # a copied end is cut in decoding order, so the last few pictures of a middle part can have a small gap
    same = zip(got, want) if length is None else list(zip(got, want))[:-4]
    if any(abs((g - got[0]) - (w - want[0])) > 0.02 for g, w in same):
        raise RuntimeError("frame times moved")
    # the copied pictures must come out identical right from the join
    n = min(48, len(got) - n_head - 3)
    new = _picture_hashes(["-i", joined, "-frames:v", str(n_head + n)])[n_head:]
    old = _picture_hashes(["-ss", str(max(0.0, kf - 0.001)), "-i", src, "-frames:v", str(n)])
    if n < 1 or new != old:
        raise RuntimeError("pictures after the join differ from the source")
    shutil.move(joined, out)


def smart_segment(src, out, start, length, kfs):
    """One segment starting anywhere: re-encode only up to the next keyframe and copy the rest. Falls back to
    re-encoding the whole segment when that can't be done cleanly. -> "smart" or "full"."""
    end = float("inf") if length is None else start + length
    v = json.loads(run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,field_order",
                        "-of", "json", src]).stdout or "{}").get("streams", [{}])[0]
    usable = [k for k in kfs if start + 0.1 < k < end - 5][:3]
    if v.get("codec_name") == "h264" and v.get("field_order", "progressive") in ("progressive", "unknown") and usable:
        times = frame_times(src)
        for kf in usable:       # a keyframe later pictures reach back across (open GOP) fails the checks; try the next
            work = tempfile.mkdtemp(prefix="smart-", dir=os.path.dirname(out))
            try:
                _smart_join(src, out, start, length, kf, times, work)
                return "smart"
            except RuntimeError:
                pass
            finally:
                shutil.rmtree(work, ignore_errors=True)
    ffmpeg_segment(src, out, start, length, True)
    return "full"


def fmt(s):
    return "{:02d}:{:02d}:{:05.2f}".format(int(s // 3600), int(s % 3600 // 60), s % 60)


def ts_str(s):
    return "{:02d}:{:02d}:{:06.3f}".format(int(s // 3600), int(s % 3600 // 60), s % 60)
