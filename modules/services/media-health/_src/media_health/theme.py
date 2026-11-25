"""Prepend a show's opening theme (start of the original broadcast file up to the first story's title
card) to the later stories split out of it (from add_theme.py).

Each part is rebuilt in a temp dir, verified (length = theme + part, the join decodes with no decoder
errors, same tracks) and renamed over the split output. Lossless parts get the theme joined without
re-encoding; re-encoded parts get a theme encoded with the same settings. An open-GOP source makes a
lossless join undecodable, so that part is re-encoded from the source and joined again."""

import json
import os
import re
import shutil

from . import media
from .cli import command
from .config import load
from .store import Store

TS = re.compile(r"(\d+):(\d+):(\d+)[,.](\d+)")


def theme_end(rec, window=(38, 75), target=51):
    """Midpoint of the black closest to `target` whose end lies in `window` (~51 s for SpongeBob)."""
    near = [x for x in rec.get("blacks", []) if window[0] <= x[0] + x[1] <= window[1]]
    if not near:
        return None
    blk = min(near, key=lambda x: abs(x[0] + x[1] - target))
    return round(blk[0] + blk[1] / 2, 3)


def _sec(t):
    h, m, s, ms = (int(x) for x in TS.match(t).groups())
    return h * 3600 + m * 60 + s + ms / 1000


def _ts(x):
    ms = int(round(x * 1000))
    return "{:02d}:{:02d}:{:02d},{:03d}".format(ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)


def clip_subtitles(theme, work):
    """A subtitle still on screen at the cut makes mkvmerge start the appended part late (a gap).
    Trim every text subtitle in the theme piece to end with its video."""
    info = json.loads(media.run(["mkvmerge", "-J", theme]).stdout)
    subs = [t for t in info["tracks"] if t["type"] == "subtitles"]
    if not subs:
        return theme
    if any(t["properties"].get("codec_id") != "S_TEXT/UTF8" for t in subs):
        raise RuntimeError("non-SRT subtitles in theme piece - not handled")
    v_end = media.video_duration(theme)
    out = os.path.join(work, "theme2.mkv")
    cmd = ["mkvmerge", "-q", "-o", out, "--no-subtitles", theme]
    for t in subs:
        srt = os.path.join(work, "s{}.srt".format(t["id"]))
        p = media.run(["mkvextract", "tracks", theme, "{}:{}".format(t["id"], srt)])
        if p.returncode >= 2:
            raise RuntimeError("mkvextract failed: " + p.stdout[-200:])
        with open(srt, encoding="utf-8-sig", errors="replace") as f:
            blocks = [b for b in re.split(r"\n\s*\n", f.read().strip()) if "-->" in b]
        kept = []
        for blk in blocks:
            lines = blk.splitlines()
            i = next(k for k, l in enumerate(lines) if "-->" in l)
            a, b = [x.strip() for x in lines[i].split("-->")]
            start, end = _sec(a), _sec(b.split()[0])
            if start >= v_end - 0.05:
                continue
            kept.append("{}\n{} --> {}\n{}".format(len(kept) + 1, _ts(start), _ts(min(end, v_end - 0.02)),
                                                   "\n".join(lines[i + 1:])))
        with open(srt, "w", encoding="utf-8") as f:
            # an empty track still has to exist for the join
            f.write("\n\n".join(kept) + "\n" if kept else "1\n00:00:00,000 --> 00:00:00,010\n \n")
        pr = t["properties"]
        cmd += ["--language", "0:" + (pr.get("language_ietf") or pr.get("language") or "und"),
                "--default-track-flag", "0:" + ("1" if pr.get("default_track") else "0"),
                "--forced-display-flag", "0:" + ("1" if pr.get("forced_track") else "0")]
        if pr.get("track_name"):
            cmd += ["--track-name", "0:" + pr["track_name"]]
        cmd.append(srt)
    p = media.run(cmd)
    if p.returncode >= 2:
        raise RuntimeError("rebuilding theme piece failed: " + p.stdout[-300:])
    return out


def _streams(path):
    j = json.loads(media.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name",
                              "-of", "json", path]).stdout or "{}")
    return [(s.get("codec_type"), s.get("codec_name")) for s in j.get("streams", []) if s.get("codec_type") in ("video", "audio")]


def add(src, part, t_end, reencoded, work):
    """-> (joined file in work, theme length). Raises RuntimeError on any failed check."""
    os.makedirs(work, exist_ok=True)
    piece, new = os.path.join(work, "theme.mkv"), os.path.join(work, "new.mkv")
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", src, "-t", str(t_end), "-map", "0:v:0", "-map", "0:a?", "-map", "0:s?", "-c", "copy"]
    if reencoded:   # same settings as media.ffmpeg_segment so the pieces join
        cmd += ["-c:v", "libx264", "-crf", "18", "-preset", "medium"]
    p = media.run(media.NICE + cmd + [piece])
    if p.returncode:
        raise RuntimeError("theme piece failed: " + p.stderr[-300:])
    piece = clip_subtitles(piece, work)
    p = media.run(media.NICE + ["mkvmerge", "-q", "-o", new, piece, "+", part])
    if p.returncode >= 2:
        raise RuntimeError("join failed: " + (p.stdout + p.stderr)[-300:])
    d_theme, d_part, d_new = media.video_duration(piece), media.video_duration(part), media.video_duration(new)
    if abs(d_new - (d_theme + d_part)) > 0.6:
        raise RuntimeError("length {:.2f} != {:.2f} + {:.2f}".format(d_new, d_theme, d_part))
    if _streams(new) != _streams(part):
        raise RuntimeError("tracks differ: {} vs {}".format(_streams(new), _streams(part)))
    # any decoder complaint counts: open-GOP joins log errors yet ffmpeg still exits 0
    p = media.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-ss", str(max(0, d_theme - 3)), "-t", "6",
                   "-i", new, "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"])
    if p.returncode or p.stderr.strip():
        raise RuntimeError("join doesn't decode cleanly: " + p.stderr.strip()[-300:])
    return new, d_theme


def run(cfg, store_name, series_cfg, skip=(), limit=0, log=print):
    """Give every finished multi-part split matching series_cfg["pattern"] the theme. -> {ok, failed}"""
    root, store = cfg.roots[store_name], Store(cfg.stores[store_name])
    idx, pat = store.index(), re.compile(series_cfg["pattern"])
    skip = {s.upper() for s in list(skip) + list(series_cfg.get("skip", []))}
    window = tuple(series_cfg.get("theme_end", (38, 75)))
    target = series_cfg.get("target", sum(window) / 2)
    todo = [(rel, d) for rel, d in sorted(store.all("done").items())
            if pat.search(rel) and len(d.get("outputs", [])) > 1 and not d.get("theme_added")]
    if limit:
        todo = todo[:limit]
    ok = failed = 0
    for rel, d in todo:
        src = os.path.join(root, rel)
        t_end = theme_end(idx.get(rel, {}), window, target)
        if t_end is None:
            log("SKIP (no theme end found) " + rel)
            continue
        cuts = sorted(d["decision"]["cuts"], key=lambda c: c["t"])
        try:
            for k, o in enumerate(d["outputs"][1:], 1):
                part = os.path.join(store.out, o)
                m = re.search(r"S\d+E\d+", os.path.basename(o), re.I)
                if m and m.group(0).upper() in skip:
                    log("  skip (has its own intro): " + os.path.basename(o))
                    continue
                reenc = cuts[k - 1]["method"] == "exact"
                work = os.path.join(store.db, "tmp", "theme-" + Store.key(o))
                shutil.rmtree(work, ignore_errors=True)
                try:
                    new, _ = add(src, part, t_end, reenc, work)
                except RuntimeError as e:
                    if reenc or "decode" not in str(e):
                        raise
                    # open-GOP: re-encode just this story from the source, then join
                    shutil.rmtree(work, ignore_errors=True)
                    os.makedirs(work)
                    start = cuts[k - 1]["t"]
                    length = (cuts[k]["t"] - start) if k < len(cuts) else None
                    fresh = os.path.join(work, "part.mkv")
                    media.ffmpeg_segment(src, fresh, start, length, True)
                    if abs(media.video_duration(fresh) - media.video_duration(part)) > 1.0:
                        raise RuntimeError("re-encoded part length differs from the split part") from e
                    new, _ = add(src, fresh, t_end, True, os.path.join(work, "j"))
                os.chmod(new, os.stat(part).st_mode & 0o7777)
                os.replace(new, part)
                shutil.rmtree(work, ignore_errors=True)
            d["theme_added"] = t_end
            store.put("done", rel, d)
            ok += 1
            log("OK   {} - theme {:.1f}s".format(rel, t_end))
        except Exception as e:  # pylint: disable=broad-except
            failed += 1
            log("FAIL {} - {}".format(rel, e))
    store.write_done_index()
    return {"ok": ok, "failed": failed}


@command("theme", "prepend the opening theme to later parts of split files (series from config)")
def cmd_theme(args):
    cfg = load(args.config) if args.config else load()
    for series in cfg.theme_series:
        run(cfg, args.store, series, limit=args.limit)


cmd_theme.configure = lambda p: (p.add_argument("--store", default="downloads"), p.add_argument("--limit", type=int, default=0),
                                 p.add_argument("--config"))
