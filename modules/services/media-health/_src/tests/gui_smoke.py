"""GUI smoke test against a scratch store (never the live share). Run with:
    xvfb-run python tests/gui_smoke.py"""

import os
import sys
import tempfile
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from media_health.problems import Problem  # noqa: E402
from media_health.store import Store  # noqa: E402
from media_review.app import build  # noqa: E402

tmp = tempfile.mkdtemp(prefix="gui_smoke_")
src, out = os.path.join(tmp, "src"), os.path.join(tmp, "out")
os.makedirs(src)
st = Store(out)
Problem("/m/tv_shows/Show/Season 1/Show.S01E04E05.mkv", "import_split", {"store": "downloads", "rel": "x.mkv"},
        state="awaiting_approval").save(st)
Problem("/m/movies/M/m.mkv", "dts_audio", {}, state="fixed").save(st)
def pump(cond, seconds=10):
    import time
    t0 = time.time()
    while not cond() and time.time() - t0 < seconds:
        win.update()
        time.sleep(0.02)
    assert cond()


win = tk.Tk()
ui = build(win, src, out, out, {"downloads": out}, confirm=False)
win.update()
nb = ui["notebook"]
for i in (1, 2, 0, 1):
    nb.select(i)
    win.update()
ap = ui["approvals"]
pump(lambda: len(ap.items) == 1)
ap.list.selection_set("0")
win.update()
ap.decide("approve")
win.update()
rec = st.get("approvals", "import_split:/m/tv_shows/Show/Season 1/Show.S01E04E05.mkv")
assert rec and rec["decision"] == "approve", rec
pump(lambda: ap.items == [])
nb.select(2)
pump(lambda: len(ui["problems"].items) == 2)
win.destroy()
print("GUI smoke OK", tmp)
