"""Playback monitor: Tautulli history (+ Plex log errors) -> problems tied to files.

  hang at the end   a play that reached the end but ran > 60 s longer than the file (Plex sat on
                    black) on a Samsung (Tizen) direct play -> mp4_end_hang for MP4s, else playback_unknown;
                    not when the same player had already started its next item by then (autoplay)
  early stop        a transcoded play of DTS/TrueHD audio that stopped before 90 % -> dts_audio
  Plex log error    an ERROR line naming a library file -> playback_unknown
"""

import json
import os
import re
import time

from .arr import Tautulli
from .cli import command
from .config import load
from .problems import Problem, record
from .store import Store

HANG_SECONDS = 60
PLEX_ROOT = "/data/"      # the Plex container sees the media root here
TRANSCODED_BAD_AUDIO = ("dca", "dts", "truehd")


def stuck_seconds(play, length):
    """How much longer a play that reached the end lasted than the file itself."""
    if (play.get("percent_complete") or 0) < 95:
        return 0
    return round((play.get("play_duration") or 0) - length)


def moved_on(play, length, player_starts):
    """True when the same player started something else before this play could have hung: autoplay of
    short episodes, where Tautulli's play_duration runs on past the next episode's start."""
    start = play.get("started") or 0
    return any(start < s < start + length + HANG_SECONDS for s in player_starts)


def local_path(cfg, plex_path):
    return os.path.join(cfg.data_root, plex_path[len(PLEX_ROOT):]) if plex_path.startswith(PLEX_ROOT) else plex_path


def _state(cfg):
    return os.path.join(cfg.state_dir, "monitor.json")


def run_once(cfg, tautulli=None, store=None, now=time.time, log=print):
    tautulli = tautulli or Tautulli(cfg.tautulli_url, cfg.tautulli_key)
    store = store or Store(cfg.stores.get("library") or next(iter(cfg.stores.values())))
    try:
        with open(_state(cfg)) as f:
            last = json.load(f)["last"]
    except (OSError, ValueError, KeyError):
        last = now() - 7 * 86400
    rows = [r for r in tautulli.history(after=time.strftime("%Y-%m-%d", time.localtime(last - 86400)))
            if (r.get("started") or 0) > last]
    found = []
    starts = {}
    for r in rows:
        starts.setdefault(r.get("player"), []).append(r.get("started") or 0)
    for r in rows:
        try:
            mi = tautulli.metadata(r["rating_key"])["media_info"][0]
            part = mi["parts"][0]
        except (KeyError, IndexError, TypeError, RuntimeError):
            continue
        path, length = local_path(cfg, part["file"]), int(part.get("duration") or 0) / 1000
        ev = {"player": r.get("player"), "playback_failure_at": r.get("started")}
        cls = None
        stuck = stuck_seconds(r, length)
        if moved_on(r, length, starts.get(r.get("player"), ())):
            stuck = 0
        if r.get("transcode_decision") == "direct play" and r.get("platform") == "Tizen" and stuck > HANG_SECONDS:
            cls, ev["stuck"] = ("mp4_end_hang" if mi.get("container") == "mp4" else "playback_unknown"), stuck
        elif r.get("transcode_decision") == "transcode" and (r.get("percent_complete") or 0) < 90 \
                and mi.get("audio_codec") in TRANSCODED_BAD_AUDIO:
            cls, ev["stopped_at"] = "dts_audio", r.get("percent_complete")
        if cls:
            found.append(record(store, Problem(path, cls, ev)))
    try:
        for line in (tautulli.plex_log(window=5000) or {}).get("data", []):
            if len(line) > 2 and line[1] == "ERROR":
                m = re.search(r"(/data/[^\"']+\.(?:mkv|mp4|avi|m4v))", line[2])
                if m:
                    found.append(record(store, Problem(local_path(cfg, m.group(1)), "playback_unknown",
                                                       {"plex_error": line[2].strip()[:300], "playback_failure_at": int(now())})))
    except Exception as e:  # pylint: disable=broad-except
        log("Plex log unavailable: {}".format(e))
    os.makedirs(cfg.state_dir, exist_ok=True)
    with open(_state(cfg), "w") as f:
        json.dump({"last": max([last] + [r.get("started") or 0 for r in rows])}, f)
    for p in found:
        log("{:18s} {}".format(p.cls, p.file))
    return found


@command("monitor", "turn recent Plex playback trouble into problems")
def cmd_monitor(args):
    run_once(load(args.config) if args.config else load())


cmd_monitor.configure = lambda p: p.add_argument("--config")
