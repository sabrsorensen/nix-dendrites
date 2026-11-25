import json
import os
import threading

from media_health.store import Store


def test_store_put_is_atomic_under_concurrent_read(tmp_path):
    st = Store(str(tmp_path))
    st.put("decision", "a/b.mkv", {"rel": "a/b.mkv", "n": 0})
    bad, stop = [], threading.Event()

    def reader():
        while not stop.is_set():
            try:
                d = st.get("decision", "a/b.mkv")
                if d is None or "n" not in d:
                    bad.append(d)
            except ValueError as e:
                bad.append(e)
    t = threading.Thread(target=reader)
    t.start()
    for i in range(500):
        st.put("decision", "a/b.mkv", {"rel": "a/b.mkv", "n": i, "pad": "x" * 5000})
    stop.set()
    t.join()
    assert bad == []


def test_new_files_are_group_writable(tmp_path):
    old = os.umask(0o002)
    try:
        st = Store(str(tmp_path))
        st.put("approvals", "x.mkv", {"rel": "x.mkv", "decision": "approve"})
        path = st.path("approvals", "x.mkv")
    finally:
        os.umask(old)
    assert os.stat(path).st_mode & 0o777 == 0o664


def test_kinds_include_problems_and_approvals(tmp_path):
    st = Store(str(tmp_path))
    st.put("problems", "f.mkv", {"rel": "f.mkv", "cls": "dts_audio"})
    assert st.all("problems") == {"f.mkv": {"rel": "f.mkv", "cls": "dts_audio"}}


def test_done_index_prefers_directory_listing_over_stale_summary(tmp_path):
    st = Store(str(tmp_path))
    st.put("done", "x.mkv", {"rel": "x.mkv", "outputs": ["x1.mkv"]})
    with open(os.path.join(st.db, "done.json"), "w") as f:
        json.dump({"x.mkv": {"rel": "x.mkv", "error": "old failure"}, "y.mkv": {"rel": "y.mkv", "outputs": []}}, f)
    idx = st.done_index()
    assert idx["x.mkv"] == {"rel": "x.mkv", "outputs": ["x1.mkv"]}
    assert "y.mkv" in idx
