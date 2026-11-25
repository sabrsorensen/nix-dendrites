import os
import signal
import subprocess
import sys
import time

from media_health import governor


def fake_systemctl(tmp_path):
    log = tmp_path / "calls.log"
    sc = tmp_path / "systemctl"
    sc.write_text("#!/bin/sh\necho \"$@\" >> {}\n".format(log))
    sc.chmod(0o755)
    return str(sc), log


def calls(log):
    return log.read_text().split("\n")[:-1] if log.exists() else []


def test_governor_thaws_on_exit_and_start(tmp_path):
    sc, log = fake_systemctl(tmp_path)
    code = ("from media_health import governor; governor.run(None, ['a.service', 'b.service'], interval=0.1, "
            "idle_minutes=10, systemctl={!r}, activity=lambda: ['someone watching'])").format(sc)
    p = subprocess.Popen([sys.executable, "-c", code], cwd=os.path.dirname(os.path.dirname(__file__)))
    for _ in range(100):
        if "freeze b.service" in calls(log):
            break
        time.sleep(0.05)
    p.send_signal(signal.SIGTERM)
    assert p.wait(10) == 0
    c = calls(log)
    assert c[:2] == ["thaw a.service", "thaw b.service"]
    assert "freeze a.service" in c
    assert c[-2:] == ["thaw a.service", "thaw b.service"]


def test_tautulli_error_leaves_jobs_alone(tmp_path):
    sc, log = fake_systemctl(tmp_path)

    def broken():
        raise OSError("connection refused")
    governor.run(None, ["a.service"], interval=0, idle_minutes=0, systemctl=sc, activity=broken, polls=3)
    assert calls(log) == ["thaw a.service", "thaw a.service"]       # start + exit only


def test_thaws_after_idle_period(tmp_path):
    sc, log = fake_systemctl(tmp_path)
    seq = iter([["x"], [], [], []])
    clock = iter([0, 0, 100, 400, 400, 400])
    governor.run(None, ["a.service"], interval=0, idle_minutes=5, systemctl=sc, activity=lambda: next(seq),
                 polls=4, clock=lambda: next(clock))
    c = calls(log)
    assert c == ["thaw a.service", "freeze a.service", "thaw a.service", "thaw a.service"]


def test_failed_freeze_is_logged_but_inactive_units_are_not(tmp_path):
    sc = tmp_path / "systemctl"
    sc.write_text('#!/bin/sh\ncase "$1 $2" in\n'
                  '  "freeze busy.service") echo "Failed to freeze unit busy.service: Unit has a pending job." >&2; exit 1;;\n'
                  '  "freeze idle.service") echo "Failed to freeze unit idle.service: Unit idle.service is not active." >&2; exit 1;;\n'
                  'esac\n')
    sc.chmod(0o755)
    lines = []
    governor.run(None, ["busy.service", "idle.service"], interval=0, idle_minutes=10, systemctl=str(sc),
                 activity=lambda: ["x"], polls=1, log=lines.append)
    assert any("busy.service" in l and "pending job" in l for l in lines)
    assert not any("idle.service" in l for l in lines if "not active" in l)


def test_direct_play_doesnt_freeze_but_a_video_transcode_does(tmp_path):
    sc, log = fake_systemctl(tmp_path)
    light = [{"full_title": "Moana", "video_decision": "direct play", "transcode_decision": "transcode"}]   # audio only
    governor.run(None, ["a.service"], interval=0, idle_minutes=10, systemctl=sc, activity=lambda: light,
                 polls=2, freeze_on="video_transcode")
    assert "freeze a.service" not in calls(log)
    heavy = light + [{"full_title": "Big", "video_decision": "transcode"}]
    governor.run(None, ["a.service"], interval=0, idle_minutes=10, systemctl=sc, activity=lambda: heavy,
                 polls=1, freeze_on="video_transcode")
    assert "freeze a.service" in calls(log)
