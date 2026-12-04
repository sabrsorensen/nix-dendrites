import os
import time

import pytest

from media_health import fix, heal
from media_health.config import Config
from media_health.problems import Problem, load_all, record
from media_health.store import Store
from tests.fakearr import FakeGotify, FakeRadarr, FakeSonarr

DAY = 86400


@pytest.fixture
def env(tmp_path):
    root = str(tmp_path / "media")
    os.makedirs(root + "/tv_shows/Show/Season 1")
    os.makedirs(root + "/4k_shows/Big/Season 1")
    os.makedirs(root + "/movies/M (2020)")
    cfg = Config(data_root=root, stores={"library": str(tmp_path / "split-library")}, roots={"library": root},
                 state_dir=str(tmp_path / "state"), probation=True, auto_redownload=False, btn_indexer_id=1)
    st = Store(cfg.stores["library"])
    son = FakeSonarr("sonarr", root + "/tv_shows")
    son4k = FakeSonarr("sonarr4k", root + "/4k_shows", series_id=70)
    rad = FakeRadarr("radarr", root + "/movies")
    got = FakeGotify()
    calls = {"fix": [], "scan": [], "verify": []}

    def fix_process(path, ctx):
        calls["fix"].append(path)
        new = os.path.splitext(path)[0] + ".mkv"
        return {"path": path, "new_path": new, "result": "fixed"}

    def scan(cfg_, store_name, list_file=None, **kw):
        calls["scan"].append((store_name, open(list_file).read().split()))

    verdicts = {}

    def verify(part, expected, titles, start=0.0):
        calls["verify"].append((os.path.basename(part), expected, start))
        return verdicts.get(os.path.basename(part), {"verdict": "match", "best": expected, "read": expected})

    h = heal.Healer(cfg, st, clients=[son, son4k, rad], gotify=got, fix_process=fix_process, scan=scan, verify=verify,
                    fix_ctx=None, now=lambda: 10 * DAY)
    return type("E", (), dict(cfg=cfg, st=st, son=son, son4k=son4k, rad=rad, got=got, calls=calls, h=h,
                              root=root, verdicts=verdicts))()


def test_priority_failed_playback_first_then_watched_then_age():
    a = Problem("/m/tv_shows/Quiet/Season 1/a.mkv", "dts_audio", {}, created=5)
    b = Problem("/m/tv_shows/Bluey (2018)/Season 1/b.mkv", "dts_audio", {}, created=9)
    c = Problem("/m/tv_shows/Other/Season 1/c.mkv", "dts_audio", {}, created=1)
    failed = {"/m/tv_shows/Other/Season 1/c.mkv"}
    order = heal.order([a, b, c], failed, {"bluey"})
    assert [p.file[-5:] for p in order] == ["c.mkv", "b.mkv", "a.mkv"]
    assert heal.priority(c, failed, {"bluey"}) > heal.priority(b, failed, {"bluey"}) > heal.priority(a, failed, {"bluey"})


def test_approved_items_rank_above_watched_series_but_below_failed_playback():
    imp = Problem("/dl/sonarr/Show.S01.pack/Show.S01E01E02.mkv", "import_split", {}, created=50)
    watched = Problem("/m/tv_shows/Bluey (2018)/Season 1/b.mkv", "mp4_end_hang", {}, created=1)
    failed = Problem("/m/tv_shows/Other/Season 1/c.mkv", "dts_audio", {}, created=2)
    order = heal.order([watched, imp, failed], {failed.file}, {"bluey"}, approved={imp.key})
    assert [p.file[-5:] for p in order] == ["c.mkv", "2.mkv", "b.mkv"]


def test_run_takes_approved_imports_before_watched_series_fixes(env):
    fixes = [env.root + "/tv_shows/Show/Season 1/Show - S01E{:02d}.mp4".format(i + 1) for i in range(3)]
    for i, f in enumerate(fixes):
        record(env.st, Problem(f, "mp4_end_hang", {}, created=i + 1))
    imp = Problem(env.root + "/downloads/Show.S01E04E05.mkv", "import_split", {"store": "library", "rel": "x.mkv"}, created=99)
    record(env.st, imp)
    env.st.put("approvals", imp.key, {"rel": imp.key, "decision": "approve", "by": "test", "at": 1})
    env.h.run(1, watched_series={"show"})
    assert env.calls["fix"] == []
    assert {p.key: p.state for p in load_all(env.st)}[imp.key] != "new"


def test_lossless_fix_class_runs_fix_and_rescans_owner(env):
    f = env.root + "/movies/M (2020)/M.mkv"
    record(env.st, Problem(f, "dts_audio", {}))
    env.h.run(10)
    assert env.calls["fix"] == [f]
    assert env.rad.calls == [("rescan_movie", 12)]
    assert load_all(env.st)[0].state == "fixed"


def test_low_disk_space_leaves_the_fix_waiting(env):
    f = env.root + "/movies/M (2020)/M.mkv"
    record(env.st, Problem(f, "dts_audio", {}))
    env.h.fix_process = lambda path, ctx: {"path": path, "result": fix.LOW_DISK}
    assert env.h.run(10)[0][1] == "new"
    p = load_all(env.st)[0]
    assert p.state == "new" and "error" not in p.evidence
    assert env.rad.calls == []


def test_mp4_remux_triggers_rescan_on_instance_from_path(env):
    f = env.root + "/4k_shows/Big/Season 1/Big.S01E01.mp4"
    record(env.st, Problem(f, "mp4_end_hang", {}))
    env.h.run(10)
    assert ("rescan", 70) in env.son4k.calls
    assert not any(c[0] == "rescan" for c in env.son.calls)


def split_problem(env, parts=("Show.S01E04.mkv", "Show.S01E05.mkv")):
    out = env.cfg.stores["library"] + "/tv_shows/Show/Season 1"
    os.makedirs(out, exist_ok=True)
    for p in parts:
        open(os.path.join(out, p), "w").close()
    env.son.eps = [{"id": 41, "s": 1, "e": 4, "title": "Four", "file_id": 9, "file": "/x/old.mkv"},
                   {"id": 51, "s": 1, "e": 5, "title": "Five", "file_id": 9, "file": "/x/old.mkv"}]
    rel = "tv_shows/Show/Season 1/Show.S01E04E05.mkv"
    env.st.put("done", rel, {"rel": rel, "outputs": ["tv_shows/Show/Season 1/" + p for p in parts],
                             "decision": {"season": 1, "episodes": [4, 5], "cuts": [{"t": 660, "method": "copy"}]},
                             "theme_added": 51.0})
    env.st.write_sonarr({rel: {"sonarr": {"instance": "sonarr", "id": 7}}})
    return record(env.st, Problem(env.root + "/" + rel, "import_split", {"store": "library", "rel": rel, "old_file_id": 9}))


def test_split_part_staged_only_when_title_card_matches(env):
    split_problem(env)
    env.verdicts["Show.S01E05.mkv"] = {"verdict": "mismatch", "best": "Seven", "read": "Seven"}
    env.h.run(10)
    p = load_all(env.st)[0]
    assert p.state == "flagged" and "Show.S01E05.mkv" in p.evidence["cards"]["mismatch"]
    assert not any(c[0] == "manual_import" for c in env.son.calls)
    # the later part's card is read after the prepended theme
    assert ("Show.S01E05.mkv", "Five", 51.0) in env.calls["verify"]


def test_probation_blocks_import_until_approved(env):
    p = split_problem(env)
    env.h.run(10)
    assert load_all(env.st)[0].state == "awaiting_approval"
    assert len(env.got.sent) == 1
    assert not any(c[0] == "manual_import" for c in env.son.calls)
    env.h.run(10)
    assert len(env.got.sent) == 1                      # asked once, not every run
    env.st.put("approvals", p.key, {"rel": p.key, "decision": "approve", "by": "sam", "at": 1})
    env.h.run(10)
    imports = [c for c in env.son.calls if c[0] == "manual_import"]
    assert len(imports) == 1
    assert [f["episodeIds"] for f in imports[0][1]] == [[41], [51]]
    assert load_all(env.st)[0].state == "fixed"


def test_rejected_import_is_not_imported(env):
    p = split_problem(env)
    env.h.run(10)
    env.st.put("approvals", p.key, {"rel": p.key, "decision": "reject", "by": "sam", "at": 1})
    env.h.run(10)
    assert load_all(env.st)[0].state == "rejected"
    assert not any(c[0] == "manual_import" for c in env.son.calls)


def test_import_verified_after_manual_import(env):
    env.cfg.probation = False
    env.son.import_works = False                      # Sonarr accepts the command but nothing changes
    split_problem(env)
    env.h.run(10)
    p = load_all(env.st)[0]
    assert p.state == "failed" and "still" in p.evidence["error"]
    assert len(env.got.sent) == 1


def test_auto_redownload_false_never_grabs(env):
    env.cfg.probation = False
    env.son.eps = [{"id": 41, "s": 1, "e": 4, "title": "Four", "file_id": 9, "file": "/x/a.mkv"}]
    env.son.releases_ = [{"guid": "g", "indexerId": 1, "rejected": False}]
    f = env.root + "/tv_shows/Show/Season 1/Show - S01E04.mkv"
    record(env.st, Problem(f, "broken_no_source", {"problems": ["no video in the last 3s"]}))
    env.h.run(10)
    assert not any(c[0] == "grab" for c in env.son.calls)
    assert load_all(env.st)[0].state == "awaiting_approval"


def test_redownload_when_allowed_grabs_btn_only(env):
    env.cfg.probation, env.cfg.auto_redownload = False, True
    env.son.eps = [{"id": 41, "s": 1, "e": 4, "title": "Four", "file_id": 9, "file": "/x/a.mkv"}]
    env.son.releases_ = [{"guid": "x", "indexerId": 2, "rejected": False}, {"guid": "b", "indexerId": 1, "rejected": False}]
    f = env.root + "/tv_shows/Show/Season 1/Show - S01E04.mkv"
    record(env.st, Problem(f, "broken_no_source", {}))
    env.h.run(10)
    assert [c for c in env.son.calls if c[0] == "grab"] == [("grab", "b")]


def test_paired_pack_removed_from_queue_keeping_client_and_split(env):
    dl = env.root + "/downloads/completed/sonarr/Show.S01.Pack/Show.S01E01E02.mkv"
    record(env.st, Problem(dl, "paired_pack", {"instance": "sonarr", "queue_id": 77, "store": "downloads",
                                               "rels": ["Show.S01.Pack/Show.S01E01E02.mkv"]}))
    env.h.run(10)
    assert ("remove_from_queue", 77) in env.son.calls
    assert env.calls["scan"] == [("downloads", ["Show.S01.Pack/Show.S01E01E02.mkv"])]
    assert load_all(env.st)[0].state == "fixed"


def test_unknown_playback_problem_is_flagged_with_one_notification(env):
    f = env.root + "/tv_shows/Show/Season 1/x.mkv"
    record(env.st, Problem(f, "playback_unknown", {"player": "TV 2021", "stopped_at": 0.4}))
    env.h.run(10)
    env.h.run(10)
    assert load_all(env.st)[0].state == "flagged"
    assert len(env.got.sent) == 1


def test_purge_trash_removes_old_originals(tmp_path):
    old = tmp_path / "trash" / "a" / "x.mp4"
    new = tmp_path / "trash" / "b" / "y.mp4"
    for p in (old, new):
        p.parent.mkdir(parents=True)
        p.write_text("x")
    os.utime(old.parent, (time.time() - 20 * DAY,) * 2)     # trashed 20 days ago (the per-file dir)
    heal.purge_trash(str(tmp_path), days=14)
    assert not old.exists() and new.exists()


def test_collect_turns_check_results_and_done_splits_into_problems(env):
    lib = env.root + "/tv_shows/Show/Season 1/"
    results = [
        {"path": lib + "a.mkv", "problems": ["unreadable subtitle track #2 ()"], "issues": [], "container": "mkv",
         "streams": [["video", "h264"], ["audio", "aac"], ["subtitle", None]]},
        {"path": lib + "b.mkv", "problems": [], "issues": [], "container": "mkv", "streams": [["video", "h264"], ["audio", "dts"]]},
        {"path": lib + "c.mp4", "problems": [], "issues": [], "container": "mp4", "streams": [["video", "h264"], ["audio", "aac"]]},
        {"path": lib + "d.mkv", "problems": ["no video in the last 3s (truncated?)"], "issues": [], "container": "mkv", "streams": []},
        {"path": lib + "e.mkv", "problems": [], "issues": ["10-bit H.264 (most TVs can't decode)"], "container": "mkv",
         "streams": [["video", "h264"], ["audio", "aac"]]},
    ]
    env.st.delete("problems", split_problem(env).key)       # the split is finished but not yet a problem
    found = {(os.path.basename(p.file), p.cls) for p in heal.collect(env.cfg, env.st, results)}
    assert {("a.mkv", "webvtt"), ("b.mkv", "dts_audio"), ("c.mp4", "mp4_end_hang"), ("d.mkv", "broken_no_source"),
            ("e.mkv", "hi10p"), ("Show.S01E04E05.mkv", "import_split")} <= found


def test_fix_refuses_files_outside_the_video_libraries(env):
    os.makedirs(env.root + "/photos/2024")
    f = env.root + "/photos/2024/IMG_0001.mp4"
    record(env.st, Problem(f, "mp4_end_hang", {}))
    env.h.run(10)
    assert env.calls["fix"] == []
    assert load_all(env.st)[0].state == "flagged"


def test_purge_keeps_an_old_file_that_was_just_trashed(tmp_path):
    f = tmp_path / "trash" / "k" / "x.mp4"
    f.parent.mkdir(parents=True)
    f.write_text("x")
    os.utime(f, (time.time() - 365 * DAY,) * 2)       # the library file itself is a year old
    heal.purge_trash(str(tmp_path), days=14)
    assert f.exists()


def test_waiting_approvals_dont_starve_the_queue(env):
    for i in range(20):
        record(env.st, Problem(env.root + "/tv_shows/Show/Season 1/Show - S01E{:02d}.mkv".format(i + 1), "broken_no_source",
                               {}, created=i + 1))
    env.h.run(20)
    f = env.root + "/movies/M (2020)/M.mkv"
    record(env.st, Problem(f, "dts_audio", {}, created=100))
    env.h.run(20)
    assert env.calls["fix"] == [f]


def test_unreadable_title_card_goes_to_a_human_not_a_dead_end(env):
    env.cfg.probation = False
    p = split_problem(env)
    env.verdicts["Show.S01E05.mkv"] = {"verdict": "unreadable", "best": None, "read": ""}
    env.h.run(10)
    q = load_all(env.st)[0]
    assert q.state == "awaiting_approval" and q.evidence["cards"] == {"unreadable": ["Show.S01E05.mkv"]}
    assert not any(c[0] == "manual_import" for c in env.son.calls)
    env.st.put("approvals", p.key, {"rel": p.key, "decision": "approve", "by": "sam", "at": 1})
    env.h.run(10)
    assert [c[0] for c in env.son.calls].count("manual_import") == 1
    assert load_all(env.st)[0].state == "fixed"


def test_collect_skips_splits_whose_parts_are_gone(env):
    split_problem(env)
    env.st.delete("problems", "import_split:" + env.root + "/tv_shows/Show/Season 1/Show.S01E04E05.mkv")
    os.remove(env.cfg.stores["library"] + "/tv_shows/Show/Season 1/Show.S01E05.mkv")   # imported by hand long ago
    assert [p for p in heal.collect(env.cfg, env.st, []) if p.cls == "import_split"] == []


def test_collect_doesnt_rewrite_unchanged_open_problems(env):
    row = {"path": env.root + "/tv_shows/Show/Season 1/b.mkv", "mtime": 5, "problems": [], "issues": [],
           "container": "mkv", "streams": [["video", "h264"], ["audio", "dts"]]}
    assert len(heal.collect(env.cfg, env.st, [row])) == 1
    assert heal.collect(env.cfg, env.st, [row]) == []


def test_approval_requests_are_one_message_per_run(env):
    split_problem(env)
    for n in (2, 3):
        rel = "tv_shows/Show/Season 1/Show.S01E04E05.copy{}.mkv".format(n)
        record(env.st, Problem(env.root + "/" + rel, "import_split",
                               {"store": "library", "rel": "tv_shows/Show/Season 1/Show.S01E04E05.mkv"}))
    env.h.run(10)
    assert [p.state for p in load_all(env.st)] == ["awaiting_approval"] * 3
    assert len(env.got.sent) == 1 and "3 imports" in env.got.sent[0][1]


def test_mismatch_records_what_the_card_said(env):
    split_problem(env)
    env.verdicts["Show.S01E05.mkv"] = {"verdict": "mismatch", "best": "Seven", "read": "SEVEN written by someone"}
    env.h.run(10)
    reads = load_all(env.st)[0].evidence["card_reads"]
    assert reads["Show.S01E05.mkv"] == {"expected": "Five", "best": "Seven", "read": "SEVEN written by someone"}
