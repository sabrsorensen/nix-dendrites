import os

from media_health import monitor
from media_health.config import Config
from media_health.problems import load_all
from media_health.store import Store

S2E28 = {"play_duration": 929, "percent_complete": 100}
S3E34 = {"play_duration": 733, "percent_complete": 100}


def test_stuck_seconds_on_the_spongebob_history():
    assert monitor.stuck_seconds(S2E28, 736) == 193
    assert monitor.stuck_seconds(S3E34, 732) == 1
    assert monitor.stuck_seconds({"play_duration": 300, "percent_complete": 45}, 736) == 0


class FakeTautulli:
    def __init__(self, rows, meta, log=()):
        self.rows, self.meta, self.log = rows, meta, list(log)

    def history(self, **kw):
        return self.rows

    def metadata(self, rk):
        return self.meta[rk]

    def plex_log(self, window=1000):
        return {"data": self.log}


def meta(path, seconds, container="mkv", audio="aac"):
    return {"media_info": [{"container": container, "audio_codec": audio,
                            "parts": [{"file": path, "duration": str(seconds * 1000)}]}]}


def test_run_once_turns_bad_plays_into_problems(tmp_path):
    cfg = Config(data_root=str(tmp_path / "media"), stores={"library": str(tmp_path / "lib")}, roots={},
                 state_dir=str(tmp_path / "state"))
    st = Store(cfg.stores["library"])
    rows = [
        dict(S2E28, rating_key=1, started=1000, platform="Tizen", transcode_decision="direct play", player="TV 2021"),
        dict(S3E34, rating_key=2, started=3000, platform="Tizen", transcode_decision="direct play", player="TV 2021"),
        dict(play_duration=200, percent_complete=30, rating_key=3, started=5000, platform="Tizen",
             transcode_decision="transcode", player="TV 2021"),
        dict(S2E28, rating_key=4, started=12000, platform="Tizen", transcode_decision="direct play", player="TV 2021"),
    ]
    t = FakeTautulli(rows, {1: meta("/data/tv_shows/SB/Season 2/e28.mkv", 736),
                            2: meta("/data/tv_shows/SB/Season 3/e34.mkv", 732),
                            3: meta("/data/movies/M/m.mkv", 6000, audio="dca"),
                            4: meta("/data/tv_shows/SB/Season 5/e8.mp4", 736, container="mp4")})
    monitor.run_once(cfg, tautulli=t, store=st, now=lambda: 20000)
    got = {(os.path.basename(p.file), p.cls) for p in load_all(st)}
    assert got == {("e28.mkv", "playback_unknown"), ("m.mkv", "dts_audio"), ("e8.mp4", "mp4_end_hang")}
    assert all(p.file.startswith(cfg.data_root) and p.evidence["playback_failure_at"] for p in load_all(st))
    # nothing new is recorded twice
    monitor.run_once(cfg, tautulli=t, store=st, now=lambda: 30000)
    assert len(load_all(st)) == 3


def test_autoplay_that_moved_on_is_not_a_hang(tmp_path):
    """Colourblocks on the TV 2021: 300 s episodes, autoplay started the next one every ~317 s, yet
    Tautulli reported each play as ~601 s long. A player that started its next item before this one
    could have hung didn't hang; the last play of the run (nothing after it) is still judged alone."""
    cfg = Config(data_root=str(tmp_path / "media"), stores={"library": str(tmp_path / "lib")}, roots={},
                 state_dir=str(tmp_path / "state"))
    st = Store(cfg.stores["library"])
    tv = dict(play_duration=601, percent_complete=100, platform="Tizen", transcode_decision="direct play")
    rows = [dict(tv, rating_key=k, started=1000 + 317 * k, player="TV 2021") for k in range(3)]
    rows.append(dict(tv, rating_key=9, started=1000 + 317, player="Bedroom TV"))   # another TV doesn't count
    t = FakeTautulli(rows, {k: meta("/data/tv_shows/CB/e%d.mkv" % k, 300) for k in (0, 1, 2, 9)})
    monitor.run_once(cfg, tautulli=t, store=st, now=lambda: 9000)
    assert sorted(os.path.basename(p.file) for p in load_all(st)) == ["e2.mkv", "e9.mkv"]
