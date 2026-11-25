"""media-review: the workstation GUI.

  Splits     review proposed cuts for multi-episode files (decisions go to the store; Atlas splits)
  Approvals  probation: staged imports / re-downloads waiting for a human, with their evidence
  Problems   the healing queue, read-only

Paths come from /etc/media-health/config.json (written by the media-review NixOS feature) or --root/--out.
Nothing here needs API keys: Atlas does every Sonarr/Radarr call.
"""

import argparse
import getpass
import json
import os
import queue
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from media_health import cards
from media_health.config import DEFAULT_PATH, ConfigError, load
from media_health.problems import load_all
from media_health.store import Store

from . import approvals
from .split_review import App as SplitReview


def in_background(win, fn, done):
    """Run fn() off the Tk thread (store reads go over SMB) and hand its result to done() on it."""
    q = queue.Queue(maxsize=1)
    threading.Thread(target=lambda: q.put(fn()), daemon=True).start()

    def poll():
        try:
            done(q.get_nowait())
        except queue.Empty:
            win.after(50, poll)
    win.after(50, poll)


class ApprovalsTab:
    def __init__(self, win, parent, store, stores, confirm=True):
        self.win, self.store, self.stores, self.confirm = win, store, stores, confirm
        self.items, self.img = [], None
        self.tmp = tempfile.mkdtemp(prefix="media_review_")
        top = ttk.Frame(parent, padding=6)
        top.pack(fill="x")
        ttk.Button(top, text="Reload", command=self.reload).pack(side="left")
        self.count = ttk.Label(top, text="")
        self.count.pack(side="left", padx=10)
        body = ttk.PanedWindow(parent, orient="horizontal")
        body.pack(fill="both", expand=True, padx=6, pady=6)
        self.list = ttk.Treeview(body, columns=("cls", "file"), show="headings", selectmode="browse")
        self.list.heading("cls", text="Needs")
        self.list.heading("file", text="File")
        self.list.column("cls", width=140, stretch=False)
        self.list.bind("<<TreeviewSelect>>", self.on_select)
        body.add(self.list, weight=1)
        right = ttk.Frame(body)
        body.add(right, weight=2)
        self.text = tk.Text(right, height=14, wrap="word")
        self.text.pack(fill="x")
        btns = ttk.Frame(right)
        btns.pack(fill="x", pady=6)
        ttk.Button(btns, text="Show title cards", command=self.show_cards).pack(side="left")
        ttk.Button(btns, text="Approve", command=lambda: self.decide("approve")).pack(side="left", padx=(20, 4))
        ttk.Button(btns, text="Reject", command=lambda: self.decide("reject")).pack(side="left")
        self.image = ttk.Label(right)
        self.image.pack(fill="both", expand=True)
        self.reload()

    def reload(self):
        self.count.config(text="loading...")
        in_background(self.win, lambda: approvals.pending(self.store), self.fill)

    def fill(self, items):
        self.items = items
        self.list.delete(*self.list.get_children())
        for n, p in enumerate(self.items):
            self.list.insert("", "end", iid=str(n), values=(p["cls"].replace("_", " "), p["file"]))
        self.count.config(text="{} waiting".format(len(self.items)))
        self.text.delete("1.0", "end")
        self.image.config(image="")

    def current(self):
        sel = self.list.selection()
        return self.items[int(sel[0])] if sel else None

    def on_select(self, _e=None):
        p = self.current()
        if not p:
            return
        self.text.delete("1.0", "end")
        self.text.insert("end", "{}\n{}\n\n{}".format(p["cls"], p["file"], json.dumps(p["evidence"], indent=1)))
        self.image.config(image="")

    def parts(self, p):
        ev = p["evidence"]
        if "store" not in ev or ev["store"] not in self.stores:
            return []
        st = Store(self.stores[ev["store"]])
        done = st.get("done", ev["rel"]) or {}
        theme = done.get("theme_added", 0.0)
        return [(os.path.join(st.out, o), theme if k else 0.0) for k, o in enumerate(done.get("outputs", []))]

    def show_cards(self):
        p = self.current()
        rows = self.parts(p) if p else []
        if not rows:
            return
        out = os.path.join(self.tmp, "sheet.png")

        def work():
            try:
                cards.contact_sheet(rows, out)
                self.win.after(0, lambda: self._show(out))
            except Exception as e:  # pylint: disable=broad-except
                err = str(e)
                self.win.after(0, lambda: self.text.insert("end", "\n\ncouldn't make frames: " + err))
        threading.Thread(target=work, daemon=True).start()

    def _show(self, path):
        self.img = tk.PhotoImage(file=path)
        self.image.config(image=self.img)

    def decide(self, decision):
        p = self.current()
        if not p:
            return
        if self.confirm and not messagebox.askyesno("media-review", "{} {}?".format(decision.capitalize(), os.path.basename(p["file"]))):
            return
        approvals.decide(self.store, p["rel"], decision, getpass.getuser())
        self.reload()


class ProblemsTab:
    COLS = (("state", "State", 130), ("cls", "Class", 130), ("priority", "Prio", 50), ("updated", "Updated", 130),
            ("file", "File", 600))

    def __init__(self, win, parent, store):
        self.win, self.store, self.items = win, store, []
        top = ttk.Frame(parent, padding=6)
        top.pack(fill="x")
        ttk.Button(top, text="Reload", command=self.reload).pack(side="left")
        self.count = ttk.Label(top, text="")
        self.count.pack(side="left", padx=10)
        self.tree = ttk.Treeview(parent, columns=[c[0] for c in self.COLS], show="headings")
        for key, title, width in self.COLS:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width, stretch=(key == "file"))
        self.tree.pack(fill="both", expand=True, padx=6)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.text = tk.Text(parent, height=8, wrap="word")
        self.text.pack(fill="x", padx=6, pady=6)
        self.reload()

    def reload(self):
        self.count.config(text="loading...")
        in_background(self.win, lambda: sorted(load_all(self.store), key=lambda p: (-p.priority, -p.updated)), self.fill)

    def fill(self, items):
        self.items = items
        self.tree.delete(*self.tree.get_children())
        for n, p in enumerate(self.items):
            self.tree.insert("", "end", iid=str(n), values=(p.state, p.cls, p.priority,
                                                            time.strftime("%m-%d %H:%M", time.localtime(p.updated)), p.file))
        states = {}
        for p in self.items:
            states[p.state] = states.get(p.state, 0) + 1
        self.count.config(text=", ".join("{} {}".format(v, k) for k, v in sorted(states.items())))

    def on_select(self, _e=None):
        sel = self.tree.selection()
        if sel:
            p = self.items[int(sel[0])]
            self.text.delete("1.0", "end")
            self.text.insert("end", json.dumps(p.evidence, indent=1))


def build(win, root, out, problem_store, stores, confirm=True):
    win.title("media-review")
    win.geometry("1500x900")
    nb = ttk.Notebook(win)
    nb.pack(fill="both", expand=True)
    tabs = [ttk.Frame(nb) for _ in range(3)]
    for t, name in zip(tabs, ("Splits", "Approvals", "Problems")):
        nb.add(t, text=name)
    store = Store(problem_store)
    ui = {"notebook": nb}
    ui["splits"] = SplitReview(win, root, out, parent=tabs[0], active=lambda: nb.index("current") == 0)
    ui["approvals"] = ApprovalsTab(win, tabs[1], store, stores, confirm=confirm)
    ui["problems"] = ProblemsTab(win, tabs[2], store)
    nb.bind("<<NotebookTabChanged>>", lambda _e: (ui["approvals"].reload(), ui["problems"].reload())
            if nb.index("current") else None)
    return ui


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", default=DEFAULT_PATH)
    ap.add_argument("--store", default="downloads", help="which split store to review (downloads | library)")
    ap.add_argument("--root", help="source videos (overrides the config)")
    ap.add_argument("--out", help="split output + .splitdb (overrides the config)")
    args = ap.parse_args(argv)
    try:
        cfg = load(args.config, env={})
        roots, stores = cfg.roots, cfg.stores
    except ConfigError:
        roots, stores = {}, {}
    root = args.root or roots.get(args.store, "/mnt/media/downloads/completed/sonarr")
    out = args.out or stores.get(args.store, "/mnt/media/downloads/split")
    win = tk.Tk()
    build(win, root, out, stores.get("library", out), stores or {args.store: out})
    win.mainloop()
