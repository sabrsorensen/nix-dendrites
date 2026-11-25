import json
import os

import pytest

from media_health.problems import Problem
from media_health.store import Store
from media_review import approvals


def store_with(tmp_path):
    st = Store(str(tmp_path))
    Problem("/m/a.mkv", "import_split", {"rel": "a.mkv"}, state="awaiting_approval").save(st)
    Problem("/m/b.mkv", "broken_no_source", {}, state="awaiting_approval").save(st)
    Problem("/m/c.mkv", "dts_audio", {}, state="fixed").save(st)
    return st


def test_pending_lists_awaiting_items_without_a_decision(tmp_path):
    st = store_with(tmp_path)
    assert sorted(p["file"] for p in approvals.pending(st)) == ["/m/a.mkv", "/m/b.mkv"]
    approvals.decide(st, "import_split:/m/a.mkv", "approve", "sam")
    assert [p["file"] for p in approvals.pending(st)] == ["/m/b.mkv"]


def test_decide_writes_a_complete_record_atomically(tmp_path):
    st = store_with(tmp_path)
    approvals.decide(st, "broken_no_source:/m/b.mkv", "reject", "sam")
    path = st.path("approvals", "broken_no_source:/m/b.mkv")
    with open(path) as f:
        rec = json.load(f)
    assert rec["decision"] == "reject" and rec["by"] == "sam" and rec["rel"] == "broken_no_source:/m/b.mkv" and rec["at"] > 0
    assert not [n for n in os.listdir(os.path.dirname(path)) if n.endswith(".tmp")]


def test_decide_rejects_unknown_decisions(tmp_path):
    st = store_with(tmp_path)
    with pytest.raises(ValueError):
        approvals.decide(st, "import_split:/m/a.mkv", "yes", "sam")
