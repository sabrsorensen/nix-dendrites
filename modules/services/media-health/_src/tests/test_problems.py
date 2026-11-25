from media_health.problems import Problem, load_all, record
from media_health.store import Store


def test_record_dedups_by_file_and_class(tmp_path):
    st = Store(str(tmp_path))
    record(st, Problem("/m/a.mkv", "dts_audio", {"n": 1}))
    record(st, Problem("/m/a.mkv", "dts_audio", {"n": 2}))
    record(st, Problem("/m/a.mkv", "webvtt", {}))
    ps = sorted(load_all(st), key=lambda p: p.cls)
    assert [(p.cls, p.evidence) for p in ps] == [("dts_audio", {"n": 2}), ("webvtt", {})]


def test_record_keeps_state_of_pending_problem_and_reopens_fixed_one(tmp_path):
    st = Store(str(tmp_path))
    p = record(st, Problem("/m/a.mkv", "import_split", {}))
    p.state = "awaiting_approval"
    p.save(st)
    assert record(st, Problem("/m/a.mkv", "import_split", {"x": 1})).state == "awaiting_approval"
    p.state = "fixed"
    p.save(st)
    assert record(st, Problem("/m/a.mkv", "import_split", {})).state == "new"
