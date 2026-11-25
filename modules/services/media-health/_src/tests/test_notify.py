from media_health import notify
from media_health.config import Config
from media_health.problems import Problem
from media_health.store import Store
from tests.fakearr import FakeGotify


def test_digest_groups_by_class(tmp_path):
    st = Store(str(tmp_path))
    for f, cls, state in [("/a.mkv", "dts_audio", "fixed"), ("/b.mkv", "dts_audio", "fixed"),
                          ("/c.mkv", "webvtt", "fixed"), ("/d.mkv", "import_split", "awaiting_approval"),
                          ("/e.mkv", "playback_unknown", "flagged")]:
        Problem(f, cls, state=state).save(st)
    g = FakeGotify()
    cfg = Config(data_root=str(tmp_path), stores={"library": str(tmp_path)}, roots={})
    text = notify.digest(cfg, since=0, store=st, gotify=g)
    assert "fixed: dts_audio 2, webvtt 1" in text
    assert "awaiting approval: import_split 1" in text
    assert "flagged: playback_unknown 1" in text
    assert g.sent and g.sent[0][1] == text
