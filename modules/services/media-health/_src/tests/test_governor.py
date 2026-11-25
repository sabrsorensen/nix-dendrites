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
        if "kill --kill-whom=all --signal=SIGSTOP b.service" in calls(log):
            break
        time.sleep(0.05)
    p.send_signal(signal.SIGTERM)
    assert p.wait(10) == 0
    c = calls(log)
    assert c[:2] == ["kill --kill-whom=all --signal=SIGCONT a.service", "kill --kill-whom=all --signal=SIGCONT b.service"]
    assert "kill --kill-whom=all --signal=SIGSTOP a.service" in c
    assert c[-2:] == ["kill --kill-whom=all --signal=SIGCONT a.service", "kill --kill-whom=all --signal=SIGCONT b.service"]


def test_tautulli_error_leaves_jobs_alone(tmp_path):
    sc, log = fake_systemctl(tmp_path)

    def broken():
        raise OSError("connection refused")
    governor.run(None, ["a.service"], interval=0, idle_minutes=0, systemctl=sc, activity=broken, polls=3)
    assert calls(log) == ["kill --kill-whom=all --signal=SIGCONT a.service", "kill --kill-whom=all --signal=SIGCONT a.service"]       # start + exit only


def test_thaws_after_idle_period(tmp_path):
    sc, log = fake_systemctl(tmp_path)
    seq = iter([["x"], [], [], []])
    clock = iter([0, 0, 100, 400, 400, 400])
    governor.run(None, ["a.service"], interval=0, idle_minutes=5, systemctl=sc, activity=lambda: next(seq),
                 polls=4, clock=lambda: next(clock))
    c = calls(log)
    assert c == ["kill --kill-whom=all --signal=SIGCONT a.service", "kill --kill-whom=all --signal=SIGSTOP a.service", "kill --kill-whom=all --signal=SIGCONT a.service", "kill --kill-whom=all --signal=SIGCONT a.service"]


def test_failed_freeze_is_logged_but_inactive_units_are_not(tmp_path):
    sc = tmp_path / "systemctl"
    sc.write_text('#!/bin/sh\ncase "$*" in\n'
                  '  *"SIGSTOP busy.service") echo "Failed to kill unit busy.service: Access denied" >&2; exit 1;;\n'
                  '  *"SIGSTOP idle.service") echo "Failed to kill unit idle.service: Unit idle.service is not active." >&2; exit 1;;\n'
                  'esac\n')
    sc.chmod(0o755)
    lines = []
    governor.run(None, ["busy.service", "idle.service"], interval=0, idle_minutes=10, systemctl=str(sc),
                 activity=lambda: ["x"], polls=1, log=lines.append)
    assert any("busy.service" in l and "Access denied" in l for l in lines)
    assert not any("idle.service" in l for l in lines if "not active" in l)


def test_direct_play_doesnt_freeze_but_a_video_transcode_does(tmp_path):
    sc, log = fake_systemctl(tmp_path)
    light = [{"full_title": "Moana", "video_decision": "direct play", "transcode_decision": "transcode"}]   # audio only
    governor.run(None, ["a.service"], interval=0, idle_minutes=10, systemctl=sc, activity=lambda: light,
                 polls=2, freeze_on="video_transcode")
    assert "kill --kill-whom=all --signal=SIGSTOP a.service" not in calls(log)
    heavy = light + [{"full_title": "Big", "video_decision": "transcode"}]
    governor.run(None, ["a.service"], interval=0, idle_minutes=10, systemctl=sc, activity=lambda: heavy,
                 polls=1, freeze_on="video_transcode")
    assert "kill --kill-whom=all --signal=SIGSTOP a.service" in calls(log)


def test_pausing_uses_signals_so_a_paused_unit_can_still_be_stopped(tmp_path):
    # systemd refuses to stop or restart a *frozen* unit (a deploy failed on it); SIGSTOPped
    # processes get SIGTERM + SIGCONT from a stop like any others.
    sc, log = fake_systemctl(tmp_path)
    governor.run(None, ["a.service"], interval=0, idle_minutes=10, systemctl=sc, activity=lambda: ["x"], polls=1)
    c = calls(log)
    assert "kill --kill-whom=all --signal=SIGSTOP a.service" in c
    assert not any(x.startswith(("freeze", "thaw")) for x in c)
