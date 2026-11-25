"""Review queue for multi-episode files scanned by media-health.

The "Splits" tab of media-review (ported from split_gui.py).

Decisions are saved to OUT/.splitdb/decision; `media-health apply --watch` (media-health-splitter)
on the file server does the actual splitting.

Keys (when not typing in a text box):
  Ctrl+Enter approve & next      Ctrl+S  not multi-episode (single) & next
  Ctrl+K     skip & next         n / p   next / previous file
  (decisions need Ctrl so a stray keypress can't approve a split)
  space      toggle selected candidate as a split
  c          add a cut at the frame currently shown
  m          play the 10s around the selected cut with audio (mpv)
  o          open the 10s frame window at the whole-file slider's position
  Left/Right step through the preview frames
"""

import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import _sb as sb

WINDOW = 5.0        # seconds before/after the cut
FPS = 5             # preview frames per second
FRAME_W = 480
FILTERS = ["Needs review", "Auto (not yet reviewed)", "Renames (wrong number in name)", "Approved", "Done",
           "Errors", "Skipped", "In library (verified)", "Single", "All multi-episode", "All"]


class App:
    def __init__(self, root_win, root, out, parent=None, active=None):
        self.win = root_win
        self.parent = parent or root_win        # the notebook tab this screen lives in
        self.active = active or (lambda: True)  # shortcuts only act while this tab is showing
        self.root, self.out = root, out
        self.store = sb.Store(out)
        self.index, self.an, self.dec, self.done, self.meta = {}, {}, {}, {}, {}
        self.series_cache = {}      # (instance, id) -> {(s, e): title}
        self.rows = []              # rels in the file list, in order
        self.rel = None             # selected file
        self.kfs = []
        self.cands = []             # [{"black": [s,d] | None, "cut": {"t","method"}}]
        self.checked = set()
        self.cur = None             # selected candidate index
        self.view = None            # centre of the preview window (defaults to the cut)
        self.frames = {}            # (rel, t) -> (clip_start, [PhotoImage])
        self.thumbs = []
        self.playing = None
        self.tmp = tempfile.mkdtemp(prefix="split_gui_")
        self.jobs = queue.Queue()
        if parent is None:
            root_win.title("Split review")
            root_win.geometry("1500x860")
        self._build()
        root_win.after(100, self._poll)
        root_win.protocol("WM_DELETE_WINDOW", self._quit)
        self.reload()

    # ------------------------------------------------------------ layout

    def _build(self):
        top = ttk.Frame(self.parent, padding=6)
        top.pack(fill="x")
        ttk.Label(top, text="Show").pack(side="left")
        self.filter = tk.StringVar(value=FILTERS[0])
        cb = ttk.Combobox(top, textvariable=self.filter, values=FILTERS, state="readonly", width=24)
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.fill_files())
        ttk.Label(top, text="Search").pack(side="left", padx=(10, 0))
        self.search = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.search, width=30)
        e.pack(side="left", padx=4)
        e.bind("<Return>", lambda ev: self.fill_files())
        ttk.Button(top, text="Reload", command=self.reload).pack(side="left", padx=6)
        self.counts = ttk.Label(top, text="")
        self.counts.pack(side="left", padx=10)

        body = ttk.PanedWindow(self.parent, orient="horizontal")
        body.pack(fill="both", expand=True, padx=6)

        # files
        left = ttk.Frame(body)
        body.add(left, weight=1)
        self.files = ttk.Treeview(left, columns=("st", "dur", "eps", "name"), show="headings", selectmode="browse")
        for col, txt, w, anc in (("st", "Status", 80, "center"), ("dur", "Length", 60, "center"),
                                 ("eps", "Eps name/len", 90, "center"), ("name", "File", 300, "w")):
            self.files.heading(col, text=txt)
            self.files.column(col, width=w, anchor=anc, stretch=(col == "name"))
        sb1 = ttk.Scrollbar(left, command=self.files.yview)
        self.files.configure(yscrollcommand=sb1.set)
        self.files.pack(side="left", fill="both", expand=True)
        sb1.pack(side="left", fill="y")
        self.files.bind("<<TreeviewSelect>>", self.on_file)
        for c, color in (("review", "#b35900"), ("auto", "#00668a"), ("rename", "#6a1b9a"), ("done", "#2e7d32"),
                         ("error", "#c62828"), ("approved", "#2e7d32")):
            self.files.tag_configure(c, foreground=color)

        # candidates + plan
        mid = ttk.Frame(body, padding=(6, 0))
        body.add(mid, weight=1)
        self.info = ttk.Label(mid, text="", wraplength=390, justify="left")
        self.info.pack(anchor="w", fill="x")
        ttk.Label(mid, text="Split points (space toggles):").pack(anchor="w", pady=(6, 0))
        self.tree = ttk.Treeview(mid, columns=("use", "time", "dur", "cut"), show="headings",
                                 selectmode="browse", height=12)
        for col, txt, w in (("use", "✔", 30), ("time", "Black at", 90), ("dur", "Len", 50), ("cut", "Cut", 190)):
            self.tree.heading(col, text=txt)
            self.tree.column(col, width=w, anchor="center")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_cand)
        self.tree.bind("<Double-1>", lambda e: self.toggle())
        form = ttk.Frame(mid)
        form.pack(fill="x", pady=6)
        ttk.Label(form, text="Season").grid(row=0, column=0, sticky="w")
        self.season = tk.StringVar()
        ttk.Entry(form, textvariable=self.season, width=5).grid(row=0, column=1, sticky="w")
        ttk.Label(form, text="Episodes").grid(row=1, column=0, sticky="w")
        self.episodes = tk.StringVar()
        ttk.Entry(form, textvariable=self.episodes, width=20).grid(row=1, column=1, sticky="w")
        self.season.trace_add("write", lambda *a: self.show_names())
        self.episodes.trace_add("write", lambda *a: self.show_names())
        self.names = ttk.Label(mid, text="", wraplength=390, justify="left", font=("TkFixedFont", 8))
        self.names.pack(anchor="w", fill="x")
        btns = ttk.Frame(mid)
        btns.pack(fill="x", pady=6)
        ttk.Button(btns, text="Approve (Ctrl+Enter)", command=self.approve).pack(side="left")
        ttk.Button(btns, text="Single (Ctrl+S)", command=lambda: self.decide("single")).pack(side="left", padx=4)
        ttk.Button(btns, text="Skip (Ctrl+K)", command=lambda: self.decide("skip")).pack(side="left")
        ttk.Button(mid, text="Same cut for similar files in this series…",
                   command=self.apply_similar).pack(anchor="w")

        # preview
        right = ttk.Frame(body, padding=(6, 0))
        body.add(right, weight=3)
        self.canvas = tk.Canvas(right, width=FRAME_W + 8, height=FRAME_W * 9 // 16 + 8, bg="black",
                                highlightthickness=0)
        self.canvas.pack()
        self.offset_lbl = ttk.Label(right, text="", font=("TkDefaultFont", 11, "bold"))
        self.offset_lbl.pack(pady=4)
        self.slider = ttk.Scale(right, from_=0, to=0, orient="horizontal", command=self.on_slide)
        self.slider.pack(fill="x")
        self.strip = ttk.Frame(right)
        self.strip.pack(pady=6)
        pb = ttk.Frame(right)
        pb.pack()
        self.play_btn = ttk.Button(pb, text="▶ Play frames", command=self.toggle_play)
        self.play_btn.pack(side="left", padx=4)
        ttk.Button(pb, text="▶ With audio (m)", command=self.play_external).pack(side="left", padx=4)
        ttk.Button(pb, text="Cut here (c)", command=self.add_cut_here).pack(side="left", padx=4)
        ttk.Button(pb, text="◀ 10s ([)", command=lambda: self.shift(-10)).pack(side="left", padx=(12, 2))
        ttk.Button(pb, text="10s ▶ (])", command=lambda: self.shift(10)).pack(side="left", padx=2)
        whole = ttk.LabelFrame(right, text="Whole file", padding=4)
        whole.pack(fill="x", pady=(10, 0))
        self.scrub = ttk.Scale(whole, from_=0, to=1, orient="horizontal", command=self.on_scrub_move)
        self.scrub.pack(fill="x")
        self.scrub.bind("<ButtonRelease-1>", lambda e: self.on_scrub_release())
        row = ttk.Frame(whole)
        row.pack(fill="x")
        self.scrub_lbl = ttk.Label(row, text="drag to look anywhere in the file")
        self.scrub_lbl.pack(side="left")
        ttk.Button(row, text="Open 10s window here (o)", command=self.open_at_scrub).pack(side="right")

        self.status = ttk.Label(self.parent, text="", relief="sunken", anchor="w", padding=3)
        self.status.pack(fill="x", side="bottom")

        for key, fn in (("<Control-Return>", self.approve), ("<Control-s>", lambda: self.decide("single")),
                        ("<Control-k>", lambda: self.decide("skip")), ("n", lambda: self.move(1)),
                        ("p", lambda: self.move(-1)), ("<space>", self.toggle), ("c", self.add_cut_here),
                        ("m", self.play_external), ("<Left>", lambda: self.step(-1)),
                        ("[", lambda: self.shift(-10)), ("]", lambda: self.shift(10)), ("o", self.open_at_scrub),
                        ("<Right>", lambda: self.step(1))):
            self.win.bind_all(key, self._key(fn))

    def _key(self, fn):
        def handler(ev):
            if not self.active() or isinstance(ev.widget, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Text)):
                return None
            fn()
            return "break"
        return handler

    # ------------------------------------------------------------ background work

    def run_bg(self, fn, done, busy=None):
        if busy:
            self.set_status(busy)

        def worker():
            try:
                res = fn()
            except Exception as ex:  # pylint: disable=broad-except
                res = ex
            self.jobs.put((done, res))
        threading.Thread(target=worker, daemon=True).start()

    def _poll(self):
        try:
            while True:
                done, res = self.jobs.get_nowait()
                done(res)
        except queue.Empty:
            pass
        self.win.after(100, self._poll)

    def set_status(self, msg):
        self.status.config(text=msg)

    # ------------------------------------------------------------ data

    def reload(self):
        def load():
            index, meta = self.store.index(), self.store.sonarr()
            return index, sb.analyze(index, meta), self.store.all("decision"), self.store.done_index(), meta
        self.run_bg(load, self.on_loaded, "Loading scan results from {} …".format(self.store.db))

    def on_loaded(self, res):
        if isinstance(res, Exception):
            self.set_status("Load failed: {}".format(res))
            messagebox.showerror("Load failed", str(res))
            return
        self.index, self.an, self.dec, self.done, self.meta = res
        self.set_status("{} files scanned.".format(len(self.index)) if self.index else
                        "No scan results yet - media-health-scan runs nightly on the server.")
        self.rel = None
        self.fill_files()

    def status_of(self, rel):
        d = self.done.get(rel)
        if d and "outputs" in d:
            return "done"
        if rel in self.dec:
            st = self.dec[rel]["status"]
            if d and "error" in d and d.get("decision") == self.dec[rel]:
                return "error"
            return st
        return self.an[rel]["status"]

    def matches(self, rel):
        f, st, a = self.filter.get(), self.status_of(rel), self.an[rel]
        multi = a["n"] > 1 or a["label_n"] > 1
        ok = {"Needs review": st == "review", "Auto (not yet reviewed)": st == "auto",
              "Approved": st == "approved", "Done": st == "done", "Errors": st == "error",
              "Skipped": st == "skip", "Single": st == "single",
              "Renames (wrong number in name)": st == "rename", "In library (verified)": st == "in-library",
              "All multi-episode": multi, "All": True}[f]
        q = self.search.get().strip().lower()
        return ok and (not q or q in rel.lower())

    def fill_files(self):
        self.files.delete(*self.files.get_children())
        self.rows = [rel for rel in sorted(self.an) if self.matches(rel)]
        for i, rel in enumerate(self.rows):
            a, st = self.an[rel], self.status_of(rel)
            self.files.insert("", "end", iid=str(i), tags=(st,), values=(
                st, "{:.0f}m".format(self.index[rel]["duration"] / 60),
                "{} / {:.1f}".format(a["label_n"], a["ratio"]), os.path.basename(rel)))
        c = {}
        for rel in self.an:
            st = self.status_of(rel)
            c[st] = c.get(st, 0) + 1
        self.counts.config(text="  ".join("{}: {}".format(k, v) for k, v in sorted(c.items())))
        self.rel = None
        if self.rows:
            self.files.selection_set("0")
            self.files.see("0")
        else:
            self.clear_file()

    def clear_file(self):
        self.rel, self.cur, self.cands, self.checked = None, None, [], set()
        self.stop_play()
        self.tree.delete(*self.tree.get_children())
        self.canvas.delete("all")
        for w in self.strip.winfo_children():
            w.destroy()
        self.info.config(text="No files match this filter/search.")
        self.season.set("")
        self.episodes.set("")
        self.names.config(text="")
        self.offset_lbl.config(text="")

    # ------------------------------------------------------------ file selection

    def on_file(self, _e=None):
        sel = self.files.selection()
        if not sel:
            return
        rel = self.rows[int(sel[0])]
        if rel == self.rel:
            return
        self.rel = rel
        self.cur = None
        self.stop_play()
        self.tree.delete(*self.tree.get_children())
        self.canvas.delete("all")
        self.offset_lbl.config(text="")
        self.run_bg(lambda: self.load_file(rel), lambda r: self.on_kfs(rel, r))

    def load_file(self, rel):
        son = (self.meta.get(rel) or {}).get("sonarr")
        if son and (son["instance"], son["id"]) not in self.series_cache:
            eps = self.store.series(son["instance"], son["id"])
            self.series_cache[(son["instance"], son["id"])] = {(e["s"], e["e"]): e["title"] for e in eps}
        return (self.store.get("keyframes", rel) or {"kf": []})["kf"]

    def ep_title(self, season, ep):
        son = (self.meta.get(self.rel) or {}).get("sonarr")
        if not son:
            return None
        return self.series_cache.get((son["instance"], son["id"]), {}).get((season, ep))

    def on_kfs(self, rel, kfs):
        if rel != self.rel:
            return
        self.kfs = [] if isinstance(kfs, Exception) else kfs
        rec, a, d = self.index[rel], self.an[rel], self.dec.get(rel)
        self.cands = [{"black": b, "cut": sb.place_cut(b, self.kfs)} for b in rec["blacks"]]
        self.checked = set()
        if d and d.get("cuts"):
            for c in d["cuts"]:
                i = self.cand_for(c["t"])
                if i is None:
                    self.cands.append({"black": None, "cut": dict(c)})
                    i = len(self.cands) - 1
                self.checked.add(i)
        else:
            for c in a["cuts"]:
                self.checked.add(next(i for i, x in enumerate(self.cands) if x["black"] == c["black"]))
        dur = rec["duration"]
        for k in range(1, max(a["n"], 2)):
            t = round(k * dur / max(a["n"], 2), 3)
            if self.cand_for(t, tol=5) is None:
                self.cands.append({"black": None, "expected": True, "cut": {"t": t, "method": sb.snap_method(t, self.kfs)}})
        self.sort_cands()
        tgt = a.get("target")
        self.season.set(str(d["season"]) if d and "season" in d else str(tgt[0]) if tgt else "")
        if d and "episodes" in d:
            self.episodes.set(",".join(map(str, d["episodes"])))
        else:
            self.suggest_episodes()
        lines = [rel, "Length {} — series episode ≈ {} — {:.2f}x".format(
            sb.fmt(rec["duration"]), sb.fmt(a["ref"]), a["ratio"]),
            "Filename: {} episode(s); length suggests {}".format(a["label_n"], a["est"]),
            "Status: {}".format(self.status_of(rel))]
        info = self.meta.get(rel) or {}
        if info.get("sonarr"):
            chk = info.get("check") or {}
            v = {"confirmed": "✓ titles in the name match its episode numbers",
                 "conflict": "≠ titles in the name point to other episodes",
                 "no-titles": "no titles in the name to check", "unmatched": "titles in the name not found in Sonarr"
                 }.get(chk.get("verdict"), "")
            lines.append("Sonarr: {} — {}".format(info["sonarr"]["title"], v))
            if chk.get("matched"):
                lines.append("   titles: " + ", ".join("S{:02d}E{:02d} “{}”".format(x[0], x[1], x[2]) for x in chk["matched"]))
        elif rel in self.meta:
            lines.append("Sonarr: series not found")
        lines += ["⚠ " + r for r in a["reasons"]]
        lines += ["ℹ " + n for n in a.get("notes", [])]
        dn = self.done.get(rel)
        if dn and "error" in dn:
            lines.append("✖ last split failed: " + dn["error"])
        if dn and "outputs" in dn:
            lines.append("✔ already split: " + ", ".join(os.path.basename(o) for o in dn["outputs"]))
        if not self.kfs:
            lines.append("(no keyframe data - all cuts will re-encode)")
        self.info.config(text="\n".join(lines))
        self.scrub.config(to=max(1.0, rec["duration"]))
        self.scrub_lbl.config(text="drag to look anywhere in the file ({})".format(sb.fmt(rec["duration"])))
        self.fill_cands()
        first = min(self.checked) if self.checked else (0 if self.cands else None)
        if first is not None:
            self.tree.selection_set(str(first))
            self.tree.see(str(first))

    def cand_for(self, t, tol=0.05):
        for i, c in enumerate(self.cands):
            if abs(c["cut"]["t"] - t) < tol:
                return i
        return None

    def sort_cands(self):
        keep = [self.cands[i] for i in self.checked]
        self.cands.sort(key=lambda c: c["cut"]["t"])
        self.checked = {i for i, c in enumerate(self.cands) if any(c is k for k in keep)}

    def fill_cands(self):
        self.tree.delete(*self.tree.get_children())
        for i, c in enumerate(self.cands):
            b, cut = c["black"], c["cut"]
            self.tree.insert("", "end", iid=str(i), values=(
                "✔" if i in self.checked else "",
                sb.fmt(b[0] + b[1] / 2) if b else "expected" if c.get("expected") else "manual",
                "{:.2f}".format(b[1]) if b else "",
                "{} {}".format(sb.fmt(cut["t"]), "lossless" if cut["method"] == "copy" else "re-encode")))
        self.show_names()

    def suggest_episodes(self):
        tgt = self.an[self.rel].get("target")
        parts = len(self.checked) + 1
        eps = tgt[1] if tgt else []
        if len(eps) != parts:
            start = eps[0] if eps else 1
            eps = list(range(start, start + parts))
        self.episodes.set(",".join(map(str, eps)))

    def plan(self):
        """-> (season, episodes, cuts) or raises ValueError with a message."""
        try:
            season = int(self.season.get())
            eps = [int(x) for x in self.episodes.get().replace(" ", "").split(",") if x]
        except ValueError:
            raise ValueError("season / episodes must be numbers, e.g. 2 and 33,34") from None
        cuts = [self.cands[i]["cut"] for i in sorted(self.checked)]
        if not eps:
            raise ValueError("no episode numbers given")
        if len(eps) != len(cuts) + 1:
            raise ValueError("{} split point(s) make {} parts, but {} episode number(s) given".format(
                len(cuts), len(cuts) + 1, len(eps)))
        return season, eps, cuts

    def show_names(self):
        if not self.rel or self.rel not in self.index:
            return
        try:
            season, eps, cuts = self.plan()
        except ValueError as e:
            self.names.config(text="⚠ " + str(e), foreground="#c62828")
            return
        bounds = [0] + [c["t"] for c in cuts] + [self.index[self.rel]["duration"]]
        lines = []
        for n, ep, a, b in zip(sb.output_names(self.rel, season, eps), eps, bounds, bounds[1:]):
            t = self.ep_title(season, ep)
            lines.append("{}  ({}){}".format(n, sb.fmt(b - a), "\n    “{}”".format(t) if t else
                                             "\n    ⚠ not in Sonarr" if (self.meta.get(self.rel) or {}).get("sonarr") else ""))
        if not cuts:
            lines[0] += "\n    (no split - just a correctly named link)"
        self.names.config(text="→ " + "\n→ ".join(lines), foreground="")

    def toggle(self):
        if self.cur is None:
            return
        self.checked ^= {self.cur}
        self.tree.set(str(self.cur), "use", "✔" if self.cur in self.checked else "")
        self.suggest_episodes()

    def add_cut_here(self):
        key = (self.rel, self.view)
        if key not in self.frames:
            return
        start, _imgs = self.frames[key]
        t = round(start + int(self.slider.get()) / FPS, 3)
        if self.cand_for(t) is not None:
            return
        self.cands.append({"black": None, "cut": {"t": t, "method": sb.snap_method(t, self.kfs)}})
        self.checked.add(len(self.cands) - 1)
        self.sort_cands()
        self.fill_cands()
        self.suggest_episodes()
        self.tree.selection_set(str(self.cand_for(t)))

    # ------------------------------------------------------------ decisions

    def approve(self):
        if not self.rel or self.rel not in self.rows:
            return
        try:
            season, eps, cuts = self.plan()
        except ValueError as e:
            messagebox.showwarning("Can't approve", str(e))
            return
        self.save({"rel": self.rel, "status": "approved", "by": "gui", "season": season, "episodes": eps,
                   "cuts": [dict(c) for c in cuts], "at": int(time.time())})

    def decide(self, status):
        if self.rel and self.rel in self.rows:
            self.save({"rel": self.rel, "status": status, "by": "gui", "at": int(time.time())})

    def save(self, d):
        rel = d["rel"]
        self.dec[rel] = d
        self.run_bg(lambda: self.store.put("decision", rel, d),
                    lambda r: self.set_status("Save failed: {}".format(r) if isinstance(r, Exception)
                                              else "Saved: {} → {}".format(os.path.basename(rel), d["status"])))
        i = self.rows.index(rel)
        st = self.status_of(rel)
        self.files.item(str(i), tags=(st,))
        self.files.set(str(i), "st", st)
        self.move(1)

    def apply_similar(self):
        """Approve undecided files of the same series that have black screens at the same spots."""
        if not self.rel:
            return
        try:
            _season, _eps, cuts = self.plan()
        except ValueError as e:
            messagebox.showwarning("Can't apply", str(e))
            return
        marks = []
        for i in sorted(self.checked):
            b = self.cands[i]["black"]
            if b is None:
                messagebox.showwarning("Can't apply", "Only works when every cut is on a detected black screen.")
                return
            marks.append(b[0] + b[1] / 2)
        series = sb.series_key(self.rel)
        targets = []
        for rel, a in self.an.items():
            if rel == self.rel or rel in self.dec or sb.series_key(rel) != series or \
                    self.status_of(rel) not in ("review", "auto"):
                continue
            p = sb.parse_name(os.path.basename(rel))
            if not p or len(p["eps"]) != len(cuts) + 1:
                continue
            found = []
            for m in marks:
                near = [b for b in self.index[rel]["blacks"] if abs(b[0] + b[1] / 2 - m) <= 1.0]
                if not near:
                    break
                found.append(max(near, key=lambda b: b[1]))
            else:
                targets.append((rel, p, found))
        if not targets:
            messagebox.showinfo("Similar files", "No other undecided files in this series have black screens "
                                                 "within 1s of these cut points (and matching episode counts).")
            return
        if not messagebox.askyesno("Similar files", "Approve {} other file(s) in this series with cuts at the "
                                   "same positions?\n\n{}".format(len(targets), "\n".join(
                                       os.path.basename(t[0]) for t in targets[:15]) + ("\n…" if len(targets) > 15 else ""))):
            return

        def work():
            decs = []
            for rel, p, blacks in targets:
                kfs = (self.store.get("keyframes", rel) or {"kf": []})["kf"]
                d = {"rel": rel, "status": "approved", "by": "gui-similar", "season": p["season"],
                     "episodes": p["eps"], "cuts": [sb.place_cut(b, kfs) for b in blacks], "at": int(time.time())}
                self.store.put("decision", rel, d)
                decs.append(d)
            return decs

        def done(res):
            if isinstance(res, Exception):
                self.set_status("Saving failed: {}".format(res))
                return
            for d in res:
                self.dec[d["rel"]] = d
            sel = self.files.selection()
            self.fill_files()
            if sel and int(sel[0]) < len(self.rows):
                self.files.selection_set(sel[0])
            self.set_status("Approved {} similar file(s).".format(len(res)))
        self.run_bg(work, done, "Saving {} decisions…".format(len(targets)))

    def move(self, delta):
        sel = self.files.selection()
        i = int(sel[0]) + delta if sel else 0
        if 0 <= i < len(self.rows):
            self.files.selection_set(str(i))
            self.files.see(str(i))

    # ------------------------------------------------------------ preview

    def cur_t(self):
        return self.cands[self.cur]["cut"]["t"] if self.cur is not None and self.cur < len(self.cands) else None

    def on_cand(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        self.stop_play()
        self.cur = int(sel[0])
        self.view = self.cur_t()
        self.load_view()

    def on_scrub_move(self, val):
        if self.rel:
            self.scrub_lbl.config(text="{} of {}".format(sb.fmt(float(val)), sb.fmt(self.index[self.rel]["duration"])))

    def on_scrub_release(self):
        if not self.rel:
            return
        rel, t = self.rel, round(float(self.scrub.get()), 1)
        self.stop_play()

        def grab():
            out = os.path.join(self.tmp, "scrub.png")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(t), "-i", os.path.join(self.root, rel),
                            "-frames:v", "1", "-vf", "scale={}:-2".format(FRAME_W), out], check=True, capture_output=True)
            return out

        def show(res):
            if isinstance(res, Exception) or rel != self.rel:
                return
            self.scrub_img = tk.PhotoImage(file=res)
            self.canvas.delete("all")
            self.canvas.config(width=self.scrub_img.width() + 8, height=self.scrub_img.height() + 8)
            self.canvas.create_rectangle(0, 0, self.scrub_img.width() + 8, self.scrub_img.height() + 8, fill="#1565c0", width=0)
            self.canvas.create_image(4, 4, image=self.scrub_img, anchor="nw")
            self.offset_lbl.config(text="Whole-file view at {}  -  press o to open the frame window here".format(sb.fmt(t)))
        self.run_bg(grab, show)

    def open_at_scrub(self):
        if not self.rel:
            return
        self.stop_play()
        self.view = round(float(self.scrub.get()), 3)
        self.load_view()

    def shift(self, d):
        if self.view is None:
            return
        self.stop_play()
        self.view = round(max(0.0, self.view + d), 3)
        self.load_view()

    def load_view(self):
        rel, t = self.rel, self.view
        if (rel, t) in self.frames:
            self.show_clip()
            return
        self.canvas.delete("all")
        self.offset_lbl.config(text="Extracting preview frames…")
        self.run_bg(lambda: self.extract(rel, t), lambda r: self.on_extracted(rel, t, r))

    def extract(self, rel, t):
        start = max(0.0, t - WINDOW)
        d = os.path.join(self.tmp, "{}_{}".format(sb.Store.key(rel), t))
        os.makedirs(d, exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(start), "-i", os.path.join(self.root, rel),
                        "-t", str(2 * WINDOW), "-an", "-sn", "-vf", "fps={},scale={}:-2".format(FPS, FRAME_W),
                        os.path.join(d, "f%03d.png")], check=True, capture_output=True)
        return start, sorted(os.path.join(d, f) for f in os.listdir(d))

    def on_extracted(self, rel, t, res):
        if isinstance(res, Exception):
            self.set_status("Frame extraction failed: {}".format(res))
            return
        start, files = res
        self.frames[(rel, t)] = (start, [tk.PhotoImage(file=f) for f in files])
        if len(self.frames) > 40:                      # keep memory bounded
            self.frames.pop(next(iter(self.frames)))
        if rel == self.rel and t == self.view:
            self.show_clip()

    def show_clip(self):
        t = self.view
        start, imgs = self.frames[(self.rel, t)]
        if not imgs:
            self.offset_lbl.config(text="No frames extracted")
            return
        self.canvas.config(width=imgs[0].width() + 8, height=imgs[0].height() + 8)
        self.slider.config(to=len(imgs) - 1)
        for w in self.strip.winfo_children():
            w.destroy()
        self.thumbs = []
        for i in range(0, len(imgs), FPS):
            th = imgs[i].subsample(10)
            self.thumbs.append(th)
            col = len(self.thumbs) - 1
            b = tk.Label(self.strip, image=th, bd=0)
            b.grid(row=0, column=col, padx=1)
            b.bind("<Button-1>", lambda e, i=i: self.slider.set(i))
            ttk.Label(self.strip, text=sb.fmt(start + i / FPS)[3:8]).grid(row=1, column=col)
        centre = min(len(imgs) - 1, round((t - start) * FPS))
        self.slider.set(centre)
        self.on_slide(centre)

    def on_slide(self, val):
        key = (self.rel, self.view)
        if key not in self.frames:
            return
        start, imgs = self.frames[key]
        i = min(int(float(val)), len(imgs) - 1)
        abs_t = start + i / FPS
        ref = self.cur_t() if self.cur_t() is not None else key[1]
        off = abs_t - ref
        at_cut = self.cur_t() is not None and abs(off) < 0.5 / FPS
        c = self.cands[self.cur] if self.cur is not None and self.cur < len(self.cands) else {"black": None, "cut": {"method": "exact"}}
        b = c["black"]
        in_black = b is not None and b[0] <= abs_t <= b[0] + b[1]
        self.canvas.delete("all")
        self.canvas.create_rectangle(0, 0, imgs[i].width() + 8, imgs[i].height() + 8,
                                     fill="red" if at_cut else "#444" if in_black else "black", width=0)
        self.canvas.create_image(4, 4, image=imgs[i], anchor="nw")
        self.offset_lbl.config(text="{:+.1f}s  ({}){}".format(
            off, sb.fmt(abs_t), "   ◆ CUT ({})".format(
                "lossless" if c["cut"]["method"] == "copy" else "re-encode") if at_cut else ""))

    def step(self, d):
        self.slider.set(min(max(0, int(self.slider.get()) + d), int(float(self.slider.cget("to")))))

    def toggle_play(self):
        if self.playing:
            self.stop_play()
            return
        key = (self.rel, self.view)
        if key not in self.frames:
            return
        if int(self.slider.get()) >= len(self.frames[key][1]) - 1:
            self.slider.set(0)
        self.play_btn.config(text="■ Stop")
        self._step()

    def _step(self):
        key = (self.rel, self.view)
        nxt = int(self.slider.get()) + 1
        if key not in self.frames or nxt >= len(self.frames[key][1]):
            self.stop_play()
            return
        self.slider.set(nxt)
        self.playing = self.win.after(1000 // FPS, self._step)

    def stop_play(self):
        if self.playing:
            self.win.after_cancel(self.playing)
        self.playing = None
        self.play_btn.config(text="▶ Play frames")

    def play_external(self):
        t = self.view
        if t is None:
            return
        start = max(0.0, t - WINDOW)
        path = os.path.join(self.root, self.rel)
        if shutil.which("mpv"):
            cmd = ["mpv", "--start={}".format(start), "--length={}".format(2 * WINDOW),
                   "--osd-level=3", "--osd-fractions", path]
        else:
            cmd = ["ffplay", "-autoexit", "-ss", str(start), "-t", str(2 * WINDOW), path]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _quit(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.win.destroy()

