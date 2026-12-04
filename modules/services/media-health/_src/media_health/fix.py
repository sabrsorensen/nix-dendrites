"""Compatibility fixes for files Samsung TVs / Plex struggle with (from media_fix.py).

Only what a file needs:
  vtt        WebVTT subtitles (unreadable by ffmpeg/Plex) -> SRT, flags/names kept
  ac3        DTS/TrueHD default audio -> an AC3 track converted from it becomes the default; originals kept
  promote    ...or, when a same-language AC3/E-AC3/AAC track exists, that one becomes the default
  remux_mp4  MP4 -> MKV (Plex/Samsung hang at the end of ffmpeg-written MP4s); timed text -> SRT
  hi10p      10-bit H.264 (no hardware decode anywhere) -> 10-bit HEVC (VAAPI, else libx265)

The final file is written by mkvmerge, verified (tracks, duration, size, audio decodes) and renamed over
the original - a rename, so a hardlinked seeding copy keeps the old bytes. Lossless fixes keep an undo
recipe; for remux_mp4/hi10p the original itself is moved to <stage>/trash (same filesystem, no copy).
"""

import concurrent.futures as cf
import hashlib
import json
import os
import re
import shutil
import time
from dataclasses import dataclass

from . import media
from .cli import command
from .config import load

FIX_AUDIO = {"A_DTS", "A_TRUEHD"}
OK_AUDIO = {"A_AC3", "A_EAC3", "A_AAC"}
LOW_DISK = "skipped: low disk space"
HEVC = "HEVC/H.265/MPEG-H"   # mkvmerge codec names are the same in every container; codec_id is MKV-only


@dataclass
class Context:
    stage: str               # work dir on the same filesystem as the media
    undo_dir: str
    log: str
    reserve: float = 200e9   # free space to leave on the media filesystem


def context(cfg):
    return Context(stage=os.path.join(cfg.data_root, ".media-health", "stage"),
                   undo_dir=os.path.join(cfg.state_dir, "undo"), log=os.path.join(cfg.state_dir, "fix-log.jsonl"),
                   reserve=cfg.min_free_gb * 1e9)


def _key(path):
    return hashlib.sha1(path.encode()).hexdigest()[:16]


def identify(path):
    p = media.run(["mkvmerge", "-J", path])
    if p.returncode >= 2:
        raise RuntimeError("mkvmerge -J failed: " + p.stdout[-300:])
    return json.loads(p.stdout)


def _codec(t):
    return (t["properties"].get("codec_id") or "").split("/")[0]


def _lang(pr):
    return pr.get("language_ietf") or pr.get("language") or "und"


def plan_file(path, info=None):
    """-> {path, kinds, actions, vtt, ac3_from, promote, info}; empty kinds = nothing to do."""
    info = info or identify(path)
    tracks = info["tracks"]
    audio = [t for t in tracks if t["type"] == "audio"]
    default_audio = next((t for t in audio if t["properties"].get("default_track")), audio[0] if audio else None)
    vtt = [t for t in tracks if t["type"] == "subtitles" and t["properties"].get("codec_id") == "S_TEXT/WEBVTT"]
    kinds, actions, add_ac3, promote = [], [], None, None
    if vtt:
        kinds.append("vtt")
        actions.append("convert {} WebVTT subtitle track(s) to SRT".format(len(vtt)))
    if default_audio and _codec(default_audio) in FIX_AUDIO:
        lang = default_audio["properties"].get("language")
        ok = [t for t in audio if _codec(t) in OK_AUDIO and t["properties"].get("language") == lang]
        if ok:
            promote = max(ok, key=lambda t: t["properties"].get("audio_channels", 2))
            kinds.append("promote")
            actions.append("make existing {} {}ch track the default instead of {}".format(
                promote["codec"], promote["properties"].get("audio_channels"), default_audio["codec"]))
        else:
            add_ac3 = default_audio
            kinds.append("ac3")
            actions.append("add AC3 {}ch default audio from {}".format(
                min(6, default_audio["properties"].get("audio_channels", 2)), default_audio["codec"]))
    if info.get("container", {}).get("type") in ("MP4/QuickTime", "QuickTime/MP4"):
        kinds.append("remux_mp4")
        actions.append("remux MP4 to MKV")
    v = media.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name,pix_fmt",
                   "-of", "csv=p=0", path]).stdout.strip().split(",")
    if len(v) == 2 and v[0] == "h264" and "10" in v[1]:
        kinds.append("hi10p")
        actions.append("re-encode 10-bit H.264 to 10-bit HEVC")
    return {"path": path, "kinds": kinds, "actions": actions, "vtt": [t["id"] for t in vtt],
            "ac3_from": add_ac3["id"] if add_ac3 else None, "promote": promote["id"] if promote else None, "info": info}


TS = re.compile(r"((?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})\s*-->\s*((?:\d+:)?\d{1,2}:\d{2}[.,]\d{1,3})")


def vtt_to_srt(lines):
    """Forgiving WebVTT -> SRT: skips STYLE/NOTE/REGION blocks and cue settings, copes with missing
    blank lines and mm:ss timestamps, strips styling tags except <i>."""
    def ts(t):
        parts = t.replace(",", ".").split(":")
        h, m, rest = parts if len(parts) == 3 else ["0"] + parts
        sec, _, ms = rest.partition(".")
        return "{:02d}:{:02d}:{:02d},{:03d}".format(int(h), int(m), int(sec), int((ms + "00")[:3]))
    cues, cur = [], None
    for line in lines:
        m = TS.search(line)
        if m:
            cur = [ts(m.group(1)) + " --> " + ts(m.group(2)), []]
            cues.append(cur)
        elif cur is not None and line.strip():
            text = re.sub(r"</?(?!i>|/i>)[a-zA-Z][^>]*>", "", line)
            cur[1].append(text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&nbsp;", " "))
        elif cur is not None:
            cur = None
    return "\n".join("{}\n{}\n{}\n".format(n, timing, "\n".join(text) if text else " ")
                     for n, (timing, text) in enumerate(cues, 1))


def _sub_opts(pr):
    opts = ["--language", "0:" + _lang(pr),
            "--default-track-flag", "0:" + ("1" if pr.get("default_track") else "0"),
            "--forced-display-flag", "0:" + ("1" if pr.get("forced_track") else "0")]
    if pr.get("track_name"):
        opts += ["--track-name", "0:" + pr["track_name"]]
    if pr.get("flag_hearing_impaired"):
        opts += ["--hearing-impaired-flag", "0:1"]
    return opts


def _encode_hevc(src, out):
    gpu = media.vaapi_env()
    if gpu:
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-vaapi_device", media.RENDER_NODE, "-i", src,
               "-map", "0:v:0", "-vf", "format=p010,hwupload", "-c:v", "hevc_vaapi", "-profile:v", "main10",
               "-qp", "22", out]
        if media.run(media.NICE + cmd, env=gpu).returncode == 0:
            return
    p = media.run(media.NICE + ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, "-map", "0:v:0",
                                "-c:v", "libx265", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p10le",
                                "-x265-params", "log-level=error", out])
    if p.returncode:
        raise RuntimeError("HEVC encode failed: " + p.stderr[-300:])


def build(plan, ctx):
    """Write the fixed file into the stage; -> (fixed path, work dir). Raises on any problem."""
    src, info = plan["path"], plan["info"]
    work = os.path.join(ctx.stage, _key(src))
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    tracks = {t["id"]: t for t in info["tracks"]}
    cmd, fileno, extra_refs = ["mkvmerge", "-q", "-o", os.path.join(work, "fixed.mkv")], 1, {}
    extra_inputs = []
    srt_files = []
    if plan["vtt"]:
        p = media.run(media.NICE + ["mkvextract", "tracks", src] + ["{}:{}/{}.vtt".format(i, work, i) for i in plan["vtt"]])
        if p.returncode >= 2:
            raise RuntimeError("mkvextract failed: " + p.stdout[-300:])
        for i in plan["vtt"]:
            with open("{}/{}.vtt".format(work, i), encoding="utf-8-sig", errors="replace") as f:
                lines = f.read().splitlines()
            srt = vtt_to_srt(lines)
            if sum("-->" in l for l in lines) != srt.count("-->"):
                raise RuntimeError("subtitle {} lost cues".format(i))
            with open("{}/{}.srt".format(work, i), "w", encoding="utf-8") as f:
                f.write(srt)
            srt_files.append(("{}/{}.srt".format(work, i), _sub_opts(tracks[i]["properties"])))
    ac3 = None
    if plan["ac3_from"] is not None:
        t = tracks[plan["ac3_from"]]
        a_index = [x["id"] for x in info["tracks"] if x["type"] == "audio"].index(t["id"])
        ch = min(6, t["properties"].get("audio_channels", 2))
        ac3 = os.path.join(work, "ac3.mka")      # .mka keeps timestamps / start offset
        p = media.run(media.NICE + ["ffmpeg", "-nostdin", "-v", "error", "-y", "-copyts", "-i", src,
                                    "-map", "0:a:{}".format(a_index), "-c:a", "ac3",
                                    "-b:a", "640k" if ch > 2 else "256k", "-ac", str(ch), ac3])
        if p.returncode:
            raise RuntimeError("AC3 encode failed: " + p.stderr[-300:])
    hevc = None
    if "hi10p" in plan["kinds"]:
        hevc = os.path.join(work, "video.mkv")
        _encode_hevc(src, hevc)
    # source with its options
    src_opts = []
    if hevc:
        src_opts += ["--no-video"]
    if plan["vtt"]:
        keep = [str(t["id"]) for t in info["tracks"] if t["type"] == "subtitles" and t["id"] not in plan["vtt"]]
        src_opts += ["--subtitle-tracks", ",".join(keep)] if keep else ["--no-subtitles"]
    if ac3 or plan["promote"] is not None:
        for t in info["tracks"]:
            if t["type"] == "audio":
                src_opts += ["--default-track-flag", "{}:{}".format(t["id"], 1 if t["id"] == plan["promote"] else 0)]
    cmd += src_opts + [src]
    if hevc:
        extra_inputs.append(("video", [], hevc))
    if ac3:
        pr = tracks[plan["ac3_from"]]["properties"]
        layout = "5.1" if min(6, pr.get("audio_channels", 2)) == 6 else "2.0"
        extra_inputs.append(("ac3", ["--language", "0:" + _lang(pr), "--track-name", "0:AC3 {} (compatibility)".format(layout),
                                     "--default-track-flag", "0:1"], ac3))
    for n, (srt, opts) in enumerate(srt_files):
        extra_inputs.append(("srt{}".format(n), opts, srt))
    for name, opts, path in extra_inputs:
        cmd += opts + [path]
        extra_refs[name] = "{}:0".format(fileno)
        fileno += 1
    vids = [extra_refs["video"]] if hevc else ["0:{}".format(t["id"]) for t in info["tracks"] if t["type"] == "video"]
    auds = [t["id"] for t in info["tracks"] if t["type"] == "audio"]
    if plan["promote"] is not None:
        auds = [plan["promote"]] + [a for a in auds if a != plan["promote"]]
    subs = [t["id"] for t in info["tracks"] if t["type"] == "subtitles" and t["id"] not in plan["vtt"]]
    others = [t["id"] for t in info["tracks"] if t["type"] not in ("video", "audio", "subtitles")]
    order = vids + ([extra_refs["ac3"]] if ac3 else []) + ["0:{}".format(i) for i in auds] + \
        ["0:{}".format(i) for i in subs] + [extra_refs["srt{}".format(n)] for n in range(len(srt_files))] + \
        ["0:{}".format(i) for i in others]
    cmd += ["--track-order", ",".join(order)]
    p = media.run(media.NICE + cmd)
    if p.returncode >= 2:
        raise RuntimeError("mkvmerge failed: " + (p.stdout + p.stderr)[-400:])
    out = os.path.join(work, "fixed.mkv")
    verify(plan, out, ac3, hevc)
    return out, work


def verify(plan, out, ac3, hevc):
    src, info = plan["path"], plan["info"]
    old_t, new_t = info["tracks"], identify(out)["tracks"]
    old_vids = [t for t in old_t if t["type"] == "video"]
    want = len(old_t) + (1 if ac3 else 0) - (len(old_vids) - 1 if hevc else 0)
    if len(new_t) != want:
        raise RuntimeError("track count {} != expected {}".format(len(new_t), want))
    for kind in ("video", "audio"):
        o = [t["codec"] for t in old_t if t["type"] == kind]
        n = [t["codec"] for t in new_t if t["type"] == kind]
        if kind == "video" and hevc:
            o = [HEVC]
        if ac3 and kind == "audio":
            if not n[0].startswith("AC-3"):
                raise RuntimeError("AC3 is not the first audio track")
            n = n[1:]
        if kind == "audio" and plan["promote"] is not None:
            o, n = sorted(o), sorted(n)
            first = next(t for t in new_t if t["type"] == "audio")
            if not first["properties"].get("default_track") or _codec(first) not in OK_AUDIO:
                raise RuntimeError("promoted track is not the first default audio")
        if o != n:
            raise RuntimeError("{} tracks changed: {} -> {}".format(kind, o, n))
    if any(t["properties"].get("codec_id") == "S_TEXT/WEBVTT" for t in new_t):
        raise RuntimeError("WebVTT still present")
    d0, d1 = media.video_duration(src), media.video_duration(out)
    if abs(d0 - d1) > 1.0:
        raise RuntimeError("video length {:.2f} -> {:.2f}".format(d0, d1))
    if not hevc:
        s0, s1 = os.path.getsize(src), os.path.getsize(out)
        s0 += os.path.getsize(ac3) if ac3 else 0
        if not s0 * 0.97 - 50e6 < s1 < s0 * 1.03 + 50e6:
            raise RuntimeError("size {} -> {} (expected about {})".format(os.path.getsize(src), s1, s0))
    p = media.run(media.NICE + ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", out, "-map", "0:v:0",
                                "-map", "0:a:0?", "-t", "60", "-f", "null", "-"])
    if p.returncode:
        raise RuntimeError("fixed file doesn't decode: " + p.stderr[-300:])


def install(plan, fixed, work, ctx):
    """Rename the fixed file into place keeping mode/group; record how to undo it."""
    src = plan["path"]
    st = os.stat(src)
    new_path = os.path.splitext(src)[0] + ".mkv" if "remux_mp4" in plan["kinds"] else src
    if new_path != src and os.path.exists(new_path):
        raise RuntimeError("{} already exists".format(new_path))
    os.makedirs(ctx.undo_dir, exist_ok=True)
    undo = {"path": new_path, "orig_path": src, "at": int(time.time()), "orig_size": st.st_size,
            "actions": plan["actions"], "kinds": plan["kinds"], "added_ac3": plan["ac3_from"] is not None,
            "promoted": plan["promote"], "vtt_files": [], "trash": None}
    for i in plan["vtt"]:
        dst = os.path.join(ctx.undo_dir, "{}-{}.vtt".format(_key(new_path), i))
        shutil.copy(os.path.join(work, "{}.vtt".format(i)), dst)
        undo["vtt_files"].append(dst)
    os.chmod(fixed, st.st_mode & 0o7777)
    try:
        os.chown(fixed, -1, st.st_gid)
    except PermissionError:
        pass
    if {"remux_mp4", "hi10p"} & set(plan["kinds"]):
        trash = os.path.join(ctx.stage, "trash", _key(src))
        os.makedirs(trash, exist_ok=True)
        undo["trash"] = os.path.join(trash, os.path.basename(src))
        os.link(src, undo["trash"])                 # keep the original bytes (no copy)
        os.utime(trash)                             # the purge clock starts now
    with open(os.path.join(ctx.undo_dir, _key(new_path) + ".json"), "w") as f:
        json.dump(undo, f, indent=1)
    os.replace(fixed, new_path)
    if new_path != src:
        os.remove(src)
    shutil.rmtree(work, ignore_errors=True)
    return new_path


def process(path, ctx, dry=False):
    t0 = time.time()
    try:
        plan = plan_file(path)
        if not plan["kinds"]:
            return {"path": path, "result": "nothing to do"}
        if dry:
            return {"path": path, "result": "would", "actions": plan["actions"]}
        if not os.access(os.path.dirname(path), os.W_OK):
            return {"path": path, "result": "needs permission (folder not writable)", "actions": plan["actions"]}
        os.makedirs(ctx.stage, exist_ok=True)
        if shutil.disk_usage(ctx.stage).free < os.path.getsize(path) * 1.2 + ctx.reserve:
            return {"path": path, "result": LOW_DISK}
        fixed, work = build(plan, ctx)
        new_path = install(plan, fixed, work, ctx)
        return {"path": path, "new_path": new_path, "result": "fixed", "kinds": plan["kinds"],
                "actions": plan["actions"], "secs": round(time.time() - t0)}
    except Exception as e:  # pylint: disable=broad-except
        return {"path": path, "result": "FAILED", "error": str(e)[:500]}


def undo(path, ctx):
    with open(os.path.join(ctx.undo_dir, _key(path) + ".json")) as f:
        rec = json.load(f)
    if rec.get("trash"):
        st = os.stat(path)
        os.chmod(rec["trash"], st.st_mode & 0o7777)
        os.replace(rec["trash"], rec["orig_path"])
        if rec["orig_path"] != path:
            os.remove(path)
        return rec["orig_path"]
    info = identify(path)
    work = os.path.join(ctx.stage, "undo-" + _key(path))
    os.makedirs(work, exist_ok=True)
    out = os.path.join(work, "restored.mkv")
    cmd = ["mkvmerge", "-q", "-o", out]
    audio = [t for t in info["tracks"] if t["type"] == "audio"]
    if rec["added_ac3"] and audio and audio[0]["properties"].get("codec_id") == "A_AC3":
        cmd += ["--audio-tracks", "!{}".format(audio[0]["id"]), "--default-track-flag", "{}:1".format(audio[1]["id"])]
    srts = [t for t in info["tracks"] if t["type"] == "subtitles" and t["properties"].get("codec_id") == "S_TEXT/UTF8"]
    tail = []
    if rec["vtt_files"] and srts:
        added = srts[-len(rec["vtt_files"]):]
        keep = [str(t["id"]) for t in info["tracks"] if t["type"] == "subtitles" and t not in added]
        cmd += ["--subtitle-tracks", ",".join(keep)] if keep else ["--no-subtitles"]
        for t, vtt in zip(added, rec["vtt_files"]):
            tail += ["--language", "0:" + _lang(t["properties"])]
            if t["properties"].get("track_name"):
                tail += ["--track-name", "0:" + t["properties"]["track_name"]]
            tail.append(vtt)
    if rec.get("promoted") is not None and not rec["added_ac3"]:
        orig = next((t for t in audio if _codec(t) in FIX_AUDIO), None)
        if orig:
            for t in audio:
                cmd += ["--default-track-flag", "{}:{}".format(t["id"], 1 if t is orig else 0)]
            order = [t["id"] for t in info["tracks"]]
            first = order.index(audio[0]["id"])
            order.remove(orig["id"])
            order.insert(first, orig["id"])
            tail += ["--track-order", ",".join("0:{}".format(i) for i in order)]
    p = media.run(cmd + [path] + tail)
    if p.returncode >= 2:
        raise RuntimeError(p.stdout[-300:])
    os.chmod(out, os.stat(path).st_mode & 0o7777)
    os.replace(out, path)
    shutil.rmtree(work, ignore_errors=True)
    return path


def apply(cfg, paths, jobs=3, dry=False, log=print):
    ctx = context(cfg)
    os.makedirs(os.path.dirname(ctx.log), exist_ok=True)
    results = []
    with open(ctx.log, "a") as lf, cf.ThreadPoolExecutor(1 if dry else jobs) as ex:
        for i, res in enumerate(ex.map(lambda p: process(p, ctx, dry), paths), 1):
            results.append(res)
            if not dry:
                lf.write(json.dumps(dict(res, at=int(time.time()))) + "\n")
                lf.flush()
            log("[{}/{}] {:12s} {}  {}".format(i, len(paths), res["result"][:12], res["path"],
                                               "; ".join(res.get("actions", [])) or res.get("error", "")))
    return results


@command("fix", "plan/apply/undo compatibility fixes on files (paths or a JSON list)")
def cmd_fix(args):
    cfg = load(args.config) if args.config else load()
    if args.action == "undo":
        for p in args.items:
            log_path = undo(os.path.abspath(p), context(cfg))
            print("restored", log_path)
        return
    paths = []
    for it in args.items:
        if it.endswith(".json"):
            with open(it) as f:
                paths += json.load(f)
        else:
            paths.append(os.path.abspath(it))
    apply(cfg, paths[:args.limit] if args.limit else paths, jobs=args.jobs, dry=args.action == "plan")


cmd_fix.configure = lambda p: (p.add_argument("action", choices=["plan", "apply", "undo"]), p.add_argument("items", nargs="+"),
                               p.add_argument("-j", "--jobs", type=int, default=3), p.add_argument("--limit", type=int, default=0),
                               p.add_argument("--config"))
