"""Read-only health + Samsung/Plex compatibility check, one pass per file
(merges media_check.py, compat.py and endgap.py).

problems: the file is broken or Plex can't read part of it
issues:   it plays, but forces transcodes / looks wrong on the TVs in this house
end_gap:  seconds the container runs past the last video frame (Plex sits on black at the end)
"""

import concurrent.futures as cf
import json
import os
import time

from . import media
from .cli import command
from .config import load

VIDEO_EXT = {".mkv", ".mp4", ".avi", ".m4v", ".ts", ".wmv", ".mov", ".mpg", ".mpeg", ".webm", ".flv"}
OLD_CODECS = ("mpeg2video", "vc1", "mpeg4", "msmpeg4v3", "wmv3", "msmpeg4v2", "h263")
IMAGE_SUBS = ("hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle")
CONTAINERS = {"matroska": "mkv", "mov": "mp4", "avi": "avi", "mpegts": "ts", "asf": "wmv", "flv": "flv", "mpeg": "mpg"}


def _probe(path):
    p = media.run(media.NICE + ["ffprobe", "-v", "error", "-show_entries",
                                "format=duration,format_name:stream=index,codec_type,codec_name,profile,field_order,"
                                "pix_fmt:stream_tags=title,language:stream_disposition=default,forced:"
                                "stream_side_data=dv_profile,dv_bl_signal_compatibility_id",
                                "-of", "json", path], timeout=300)
    try:
        return p, json.loads(p.stdout or "{}")
    except ValueError:
        return p, {}


def _tail_ends(path, dur):
    """Last packet end per stream type over the final 30 s."""
    out = media.run(media.NICE + ["ffprobe", "-v", "error", "-read_intervals", "{}%".format(max(0, dur - 30)),
                                  "-show_entries", "packet=stream_index,pts_time,duration_time:stream=index,codec_type",
                                  "-of", "json", path], timeout=300).stdout
    try:
        j = json.loads(out or "{}")
    except ValueError:
        return {}
    kinds = {s["index"]: s.get("codec_type") for s in j.get("streams", [])}
    last = {}
    for pk in j.get("packets", []):
        try:
            end = float(pk["pts_time"]) + float(pk.get("duration_time") or 0)
        except (KeyError, ValueError):
            continue
        k = kinds.get(pk.get("stream_index"))
        last[k] = max(last.get(k, 0.0), end)
    return last


def check_file(path):
    st = os.stat(path)
    rec = {"path": path, "size": st.st_size, "mtime": int(st.st_mtime), "problems": [], "issues": [],
           "end_gap": None, "container": None}
    probs, issues = rec["problems"], rec["issues"]
    if st.st_size == 0:
        probs.append("empty file")
        return rec
    p, info = _probe(path)
    streams, fmt = info.get("streams", []), info.get("format", {})
    if p.returncode or not fmt:
        probs.append("can't be opened: " + (p.stderr.strip().splitlines() or ["?"])[-1][:200])
        return rec
    first = (fmt.get("format_name") or "").split(",")[0]
    rec["container"] = CONTAINERS.get(first, first)
    rec["streams"] = [(s.get("codec_type"), s.get("codec_name")) for s in streams]
    for s in streams:
        if not s.get("codec_name") or s.get("codec_name") in ("none", "unknown"):
            probs.append("unreadable {} track #{} ({})".format(s.get("codec_type"), s.get("index"),
                                                               (s.get("tags") or {}).get("title", "")))
    if not any(s.get("codec_type") == "video" for s in streams):
        probs.append("no video track")
    if not any(s.get("codec_type") == "audio" for s in streams):
        probs.append("no audio track")
    try:
        rec["duration"] = float(fmt.get("duration"))
        if rec["duration"] < 10:
            probs.append("duration only {:.1f}s".format(rec["duration"]))
    except (TypeError, ValueError):
        probs.append("no duration")
    v = next((s for s in streams if s.get("codec_type") == "video" and s.get("codec_name") not in ("mjpeg", "png")), None)
    if v and v.get("codec_name") not in (None, "none", "unknown"):
        # a truncated file "decodes" with zero frames because the header still claims the full length
        t = media.run(media.NICE + ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-sseof", "-3", "-i", path,
                                    "-map", "0:v:0", "-f", "framecrc", "-"], timeout=300)
        frames = sum(1 for line in t.stdout.splitlines() if line and not line.startswith("#"))
        if t.returncode:
            probs.append("end of file won't decode: " + (t.stderr.strip().splitlines() or ["?"])[-1][:200])
        elif frames == 0:
            probs.append("no video in the last 3s (truncated?)")
    if v:
        for sd in v.get("side_data_list") or []:
            if "dv_profile" in sd:
                prof, compat = sd.get("dv_profile"), sd.get("dv_bl_signal_compatibility_id")
                if compat == 0:
                    issues.append("dolby vision profile {} with no HDR10/SDR fallback (wrong colours on Samsung)".format(prof))
                elif prof == 7:
                    issues.append("dolby vision profile 7 (Blu-ray dual layer; Samsung plays the HDR10 base)")
        if v.get("codec_name") in OLD_CODECS:
            issues.append("old video codec " + v["codec_name"])
        if v.get("field_order") not in (None, "progressive", "unknown"):
            issues.append("interlaced video (" + v["field_order"] + ")")
        if v.get("codec_name") == "h264" and "10" in (v.get("pix_fmt") or ""):
            issues.append("10-bit H.264 (most TVs can't decode)")
    for s in streams:
        if s.get("codec_type") == "subtitle" and s.get("codec_name") in IMAGE_SUBS:
            d = s.get("disposition") or {}
            if d.get("default") or d.get("forced"):
                issues.append("image subtitles ({}) set {} - forces a video transcode".format(
                    s["codec_name"], "forced" if d.get("forced") else "default"))
    if os.path.splitext(path)[1].lower() in (".avi", ".wmv", ".flv", ".mpg", ".mpeg"):
        issues.append("old container " + os.path.splitext(path)[1])
    if v and "duration" in rec:
        ends = _tail_ends(path, rec["duration"])
        if ends.get("video"):
            rec["end_gap"] = round(rec["duration"] - ends["video"], 3)
    return rec


def safe_check(path):
    try:
        return check_file(path)
    except Exception as e:  # pylint: disable=broad-except
        return {"path": path, "size": -1, "mtime": 0, "problems": ["check failed: {}".format(e)], "issues": []}


def walk(dirs):
    for d in dirs:
        for dirpath, dirnames, files in os.walk(d):
            dirnames[:] = [x for x in dirnames if not x.startswith(".")]
            for f in files:
                if os.path.splitext(f)[1].lower() in VIDEO_EXT and not f.startswith("._"):
                    yield os.path.join(dirpath, f)


def latest(results_path):
    """path -> newest record."""
    out = {}
    if os.path.exists(results_path):
        with open(results_path) as f:
            for line in f:
                try:
                    r = json.loads(line)
                    out[r["path"]] = r
                except (ValueError, KeyError):
                    pass
    return out


def run(cfg, roots, results_path, jobs=None, log=print):
    """Check every new or changed file under roots; append records. -> number checked."""
    done = latest(results_path)
    todo = []
    for path in walk(roots):
        try:
            st = os.stat(path)
        except OSError:
            continue
        r = done.get(path)
        if not (r and r["size"] == st.st_size and r["mtime"] == int(st.st_mtime)):
            todo.append(path)
    log("{} files to check ({} already checked)".format(len(todo), len(done)))
    os.makedirs(os.path.dirname(os.path.abspath(results_path)), exist_ok=True)
    n, t0 = 0, time.time()
    with open(results_path, "a") as out, cf.ThreadPoolExecutor(jobs or cfg.jobs) as ex:
        for rec in ex.map(safe_check, todo):
            n += 1
            out.write(json.dumps(rec) + "\n")
            out.flush()
            if rec["problems"]:
                log("PROBLEM {}: {}".format(rec["path"], "; ".join(rec["problems"])))
    log("checked {} files in {:.0f} min".format(n, (time.time() - t0) / 60))
    return n


@command("check", "health + compatibility check of the libraries (incremental)")
def cmd_check(args):
    cfg = load(args.config) if args.config else load()
    from .dedupe import roots as media_roots
    dirs = args.dirs or media_roots(cfg)[1]
    run(cfg, dirs, args.results or os.path.join(cfg.state_dir, "check.jsonl"), jobs=args.jobs)


cmd_check.configure = lambda p: (p.add_argument("dirs", nargs="*"), p.add_argument("--results"),
                                 p.add_argument("-j", "--jobs", type=int), p.add_argument("--config"))
