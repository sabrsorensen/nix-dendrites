"""Pause the media-health job units while Plex streams; resume after `idle_minutes` without one.
Pausing is SIGSTOP to every process in the unit (ffmpeg/mkvmerge children included), resuming SIGCONT.
Not systemd's freezer: a frozen unit can't be stopped or restarted, which broke deploys; a stop sends
SIGTERM + SIGCONT, so a paused unit still stops cleanly. Everything is resumed on start and on exit;
if Tautulli can't be reached, jobs are left as they are."""

import signal
import subprocess
import sys
import time

from .arr import Tautulli
from .cli import command
from .config import load


def heavy(sessions, freeze_on):
    """Streams that warrant pausing jobs: any stream, or only ones where Plex re-encodes video
    (direct play / direct stream / audio-only transcodes cost the server next to nothing)."""
    if freeze_on == "any":
        return sessions
    return [s for s in sessions if not isinstance(s, dict) or s.get("video_decision") == "transcode"]


def run(cfg, units, interval=30, idle_minutes=5, systemctl="systemctl", activity=None, polls=None,
        clock=time.time, log=print, freeze_on="any"):
    if activity is None:
        activity = Tautulli(cfg.tautulli_url, cfg.tautulli_key).activity

    signals = {"freeze": "SIGSTOP", "thaw": "SIGCONT"}

    def all_units(verb):
        for u in units:
            p = subprocess.run([systemctl, "kill", "--kill-whom=all", "--signal=" + signals[verb], u],
                               capture_output=True, text=True)
            if p.returncode and "not active" not in p.stderr and "not loaded" not in p.stderr:
                log("{} {} failed: {}".format(verb, u, p.stderr.strip()[-200:]))

    def stop(*_):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    all_units("thaw")
    log("governor started; thawed {}".format(", ".join(units)))
    paused, last_stream, n = False, 0.0, 0
    try:
        while polls is None or n < polls:
            n += 1
            try:
                sessions = heavy(activity(), freeze_on)
            except Exception as e:  # pylint: disable=broad-except
                log("Tautulli unreachable ({}) - leaving jobs as they are".format(e))
                time.sleep(interval)
                continue
            if sessions:
                last_stream = clock()
                all_units("freeze")          # every poll: also catches units started while paused
                if not paused:
                    log("streaming - froze jobs")
                    paused = True
            elif paused and clock() - last_stream >= idle_minutes * 60:
                all_units("thaw")
                log("idle {} min - thawed jobs".format(idle_minutes))
                paused = False
            time.sleep(interval)
    finally:
        all_units("thaw")
        log("governor stopping; thawed jobs")
        sys.stdout.flush()


@command("governor", "freeze job units while Plex is streaming")
def cmd_governor(args):
    cfg = load(args.config) if args.config else load()
    run(cfg, args.units, idle_minutes=cfg.governor_idle_minutes, freeze_on=cfg.governor_freeze_on)


cmd_governor.configure = lambda p: (p.add_argument("units", nargs="+"), p.add_argument("--config"))
