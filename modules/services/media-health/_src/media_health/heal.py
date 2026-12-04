"""The healing queue: problems -> verified fixes, imports and re-downloads, gated by probation.

Class                 Healing                                                       Gate
dts_audio / webvtt /  fix (lossless / remux / HEVC), then *arr rescan of the owner  automatic
mp4_end_hang / hi10p
import_split          title cards of every part verified, then Sonarr ManualImport  approval in probation
                      (verified: each episode on its own new file, old file gone)
broken_no_source      Sonarr release search, BTN only                               approval unless autoRedownload
paired_pack           Sonarr queue entry removed (download kept) -> split pipeline  automatic
playback_unknown      flagged + Gotify                                              -
"""

import os
import re
import shutil
import tempfile
import time

from . import cards, fix, split
from .arr import Gotify, Radarr, Sonarr, Tautulli, instance_for_path
from .check import latest
from .cli import command
from .config import load
from .names import parse_name
from .problems import Problem, load_all, record
from .store import Store
from .titles import words

FIX_CLASSES = ("dts_audio", "webvtt", "mp4_end_hang", "hi10p")
BROKEN = ("empty file", "can't be opened", "no audio track", "no video track", "end of file won't decode",
          "no video in the last 3s")
ACTIVE = ("new", "awaiting_approval", "approved")
WEEK = 7 * 86400


def series_of(path):
    """Normalised series folder name: <...>/<Series (Year)>/Season N/file -> 'series'."""
    d = os.path.dirname(path)
    if re.match(r"(?i)season \d+|specials$", os.path.basename(d)):
        d = os.path.dirname(d)
    return " ".join(words(re.sub(r"\(\d{4}\)", "", os.path.basename(d))))


def priority(p, recent_failures, watched_series, approved=frozenset()):
    """Failed playback first; then anything a human already approved (an approved import sits in the
    downloads, where series_of() can't see its show, and would wait behind every watched-series fix);
    then watched series; then the rest."""
    if p.file in recent_failures:
        return 300
    if p.key in approved:
        return 250
    if series_of(p.file) in watched_series:
        return 200
    return 100


def order(problems, recent_failures, watched_series, approved=frozenset()):
    return sorted(problems, key=lambda p: (-priority(p, recent_failures, watched_series, approved), p.created))


def purge_trash(stage, days=14):
    """Originals kept by remux/HEVC fixes, 14 days after they were trashed. Age comes from the per-file
    trash folder (touched when the original is linked in), never the file: a hardlink keeps its old mtime."""
    trash = os.path.join(stage, "trash")
    if not os.path.isdir(trash):
        return
    cutoff = time.time() - days * 86400
    for name in os.listdir(trash):
        d = os.path.join(trash, name)
        if os.path.isdir(d) and os.stat(d).st_mtime < cutoff:
            shutil.rmtree(d)


class Healer:
    def __init__(self, cfg, store, clients, gotify=None, fix_process=fix.process, scan=split.scan,
                 verify=cards.verify_part, fix_ctx=None, now=time.time, wait=lambda: time.sleep(5)):
        self.cfg, self.st, self.clients, self.gotify = cfg, store, clients, gotify
        self.fix_process, self.scan, self.verify, self.now, self.wait = fix_process, scan, verify, now, wait
        self.fix_ctx = fix_ctx
        self.by_name = {c.inst.name: c for c in clients}
        self.asks = []
        for c in clients:
            if not c.inst.root_folders:
                c.inst.root_folders = c.root_folders()

    # ------------------------------------------------------------ helpers
    def owner(self, path):
        inst = instance_for_path(path, [c.inst for c in self.clients])
        return self.by_name[inst.name] if inst else None

    def in_library(self, path):
        libs = [os.path.join(self.cfg.data_root, d) + "/" for d in self.cfg.library_dirs]
        return any(os.path.abspath(path).startswith(l) for l in libs)

    def store_for(self, name):
        path = self.cfg.stores[name]
        return self.st if os.path.abspath(path) == os.path.abspath(self.st.out) else Store(path)

    def notify(self, p, title, message, priority=5):
        if not p.notified and self.gotify:
            self.gotify.send(title, message, priority)
        p.notified = True

    def ask(self, p):
        """Queue an approval request; run() sends them as one message."""
        if not p.notified:
            self.asks.append(p)
        p.notified = True

    def rescan_owner(self, path):
        c = self.owner(path)
        if c is None:
            return
        if c.inst.kind == "radarr":
            m = c.movie_for_path(path)
            if m:
                c.rescan_movie(m["id"])
        else:
            s = c.parse(os.path.basename(path)).get("series")
            if s:
                c.rescan(s["id"])

    def gate(self, p):
        """-> 'go' | 'wait' | 'rejected' for an action that may need approval."""
        a = self.st.get("approvals", p.key)
        if a and a.get("decision") == "reject":
            return "rejected"
        if a and a.get("decision") == "approve":
            return "go"
        return "wait"

    # ------------------------------------------------------------ classes
    def heal_fix(self, p):
        if not self.in_library(p.file):
            p.state, p.evidence["error"] = "flagged", "outside the video libraries - not touched"
            return
        res = self.fix_process(p.file, self.fix_ctx)
        if res["result"] in ("fixed", "nothing to do"):
            if res["result"] == "fixed":
                self.rescan_owner(res.get("new_path") or p.file)
            p.state = "fixed"
            p.evidence["result"] = res.get("actions") or res["result"]
        elif res["result"] != fix.LOW_DISK:      # low disk: leave it queued until space is freed
            p.state = "failed"
            p.evidence["error"] = res.get("error") or res["result"]

    def heal_import(self, p):
        st = self.store_for(p.evidence["store"])
        rel = p.evidence["rel"]
        done = st.get("done", rel)
        meta = (st.sonarr().get(rel) or {}).get("sonarr")
        if not done or "outputs" not in done or not meta:
            p.state, p.evidence["error"] = "flagged", "no finished split or Sonarr series for it"
            return
        client, sid = self.by_name[meta["instance"]], meta["id"]
        eps = client.episodes(sid)
        by_num = {(e["s"], e["e"]): e for e in eps}
        dec = done["decision"]
        targets = [(e[0], e[1]) if isinstance(e, (list, tuple)) else (dec["season"], e) for e in dec["episodes"]]
        parts = [os.path.join(st.out, o) for o in done["outputs"]]
        if len(parts) != len(targets) or any(t not in by_num for t in targets):
            p.state, p.evidence["error"] = "flagged", "split parts don't map onto Sonarr episodes"
            return
        g = self.gate(p)
        if g == "rejected":
            p.state = "rejected"
            return
        if p.evidence.get("cards") != "ok" and g != "go":
            titles = [e["title"] for e in eps]
            bad, reads = {}, {}
            for k, (part, t) in enumerate(zip(parts, targets)):
                r = self.verify(part, by_num[t]["title"], titles, start=done.get("theme_added", 0.0) if k else 0.0)
                if r["verdict"] != "match":
                    bad.setdefault(r["verdict"], []).append(os.path.basename(part))
                    reads[os.path.basename(part)] = {"expected": by_num[t]["title"], "best": r.get("best"),
                                                     "read": (r.get("read") or "")[:200]}
            if reads:
                p.evidence["card_reads"] = reads
            if bad.get("mismatch"):           # a different episode: back to review in the Splits tab
                p.state, p.evidence["cards"] = "flagged", bad
                return
            if bad:                           # card couldn't be read: a human looks at the frames
                p.state, p.evidence["cards"] = "awaiting_approval", bad
                self.ask(p)
                return
            p.evidence["cards"] = "ok"
        if self.cfg.probation and g != "go":
            p.state = "awaiting_approval"
            self.ask(p)
            return
        old_ids = {by_num[t]["file_id"] for t in targets if by_num[t].get("file_id")}
        files = []
        for part, t in zip(parts, targets):
            pre = client.manual_import_preview(part) or {}
            f = {"path": part, "seriesId": sid, "episodeIds": [by_num[t]["id"]]}
            for k in ("quality", "languages", "releaseGroup"):
                if pre.get(k) is not None:
                    f[k] = pre[k]
            files.append(f)
        cmd = client.manual_import(files)
        for _ in range(120):
            if client.command_status(cmd["id"]).get("status") in ("completed", "failed", "aborted"):
                break
            self.wait()
        after = {(e["s"], e["e"]): e for e in client.episodes(sid)}
        wrong = [t for t in targets if after[t].get("file_eps") != 1 or after[t].get("file_id") in old_ids or not after[t].get("file_id")]
        if wrong:
            p.state = "failed"
            p.evidence["error"] = "after import, {} still not on its own new file".format(
                ", ".join("S{:02d}E{:02d}".format(*t) for t in wrong))
            self.notify(p, "media-health: import failed", "{}: {}".format(os.path.basename(rel), p.evidence["error"]), 7)
            return
        done["imported"] = int(self.now())
        st.put("done", rel, done)
        p.state = "fixed"

    def heal_redownload(self, p):
        if self.cfg.probation or not self.cfg.auto_redownload:
            g = self.gate(p)
            if g == "rejected":
                p.state = "rejected"
                return
            if g == "wait":
                p.state = "awaiting_approval"
                self.ask(p)
                return
        c = self.owner(p.file)
        name = parse_name(os.path.basename(p.file))
        if c is None or c.inst.kind != "sonarr" or not name:
            p.state, p.evidence["error"] = "flagged", "can't identify the episode to re-download"
            return
        sid = c.parse(os.path.basename(p.file))["series"]["id"]
        eps = {(e["s"], e["e"]): e for e in c.episodes(sid)}
        grabbed = []
        for e in name["eps"]:
            ep = eps.get((name["season"], e))
            rel = ep and next((r for r in c.releases_for_episode(ep["id"])
                               if r.get("indexerId") == self.cfg.btn_indexer_id and not r.get("rejected")), None)
            if rel:
                c.grab(rel)
                grabbed.append(rel["guid"])
        if grabbed:
            p.state, p.evidence["grabbed"] = "fixing", grabbed
        else:
            p.state, p.evidence["error"] = "flagged", "no BTN release found"
            self.notify(p, "media-health: no BTN release", os.path.basename(p.file))

    def heal_paired_pack(self, p):
        self.by_name[p.evidence["instance"]].remove_from_queue(p.evidence["queue_id"])
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("\n".join(p.evidence["rels"]) + "\n")
        try:
            self.scan(self.cfg, p.evidence["store"], list_file=f.name)
        finally:
            os.remove(f.name)
        p.state = "fixed"

    def heal_flag(self, p):
        p.state = "flagged"
        self.notify(p, "media-health: playback problem",
                    "{} ({})".format(os.path.basename(p.file), ", ".join("{}={}".format(k, v) for k, v in p.evidence.items())), 6)

    # ------------------------------------------------------------ queue
    def run(self, max_items, recent_failures=None, watched_series=frozenset()):
        problems = load_all(self.st)
        if recent_failures is None:
            recent_failures = {q.file for q in problems if q.evidence.get("playback_failure_at", 0) > self.now() - WEEK}
        # items still waiting for a human take no slot, or 20 of them would stop all healing
        ready = [q for q in problems if q.state in ACTIVE and not (q.state == "awaiting_approval" and self.gate(q) == "wait")]
        approved = {k for k, a in self.st.all("approvals").items() if a.get("decision") == "approve"}
        todo = order(ready, recent_failures, watched_series, approved)[:max_items]
        handlers = {"import_split": self.heal_import, "wrong_episode": self.heal_import,
                    "broken_no_source": self.heal_redownload, "paired_pack": self.heal_paired_pack}
        done = []
        for p in todo:
            p.priority = priority(p, recent_failures, watched_series, approved)
            try:
                if p.cls in FIX_CLASSES:
                    self.heal_fix(p)
                else:
                    handlers.get(p.cls, self.heal_flag)(p)
            except Exception as e:  # pylint: disable=broad-except
                p.state, p.evidence["error"] = "failed", str(e)[:500]
            p.save(self.st)
            done.append((p.key, p.state))
        if self.asks and self.gotify:
            kinds = {}
            for q in self.asks:
                kinds[q.cls] = kinds.get(q.cls, 0) + 1
            what = ", ".join("{} {}".format(n, {"import_split": "imports", "wrong_episode": "imports",
                                                "broken_no_source": "re-downloads"}.get(c, c)) for c, n in sorted(kinds.items()))
            self.gotify.send("media-health: approvals waiting", "{} waiting in media-review → Approvals".format(what), 5)
        self.asks = []
        return done


# ------------------------------------------------------------ collecting problems

def _unchanged(store, problem, mtime):
    old = store.get("problems", problem.key)
    return bool(old) and old.get("evidence", {}).get("mtime") == mtime


def collect(cfg, store, results):
    """Check results + finished splits -> recorded problems."""
    found = []
    for r in results:
        path, probs, issues = r["path"], r.get("problems", []), r.get("issues", [])
        audio = [c for t, c in r.get("streams") or [] if t == "audio"]
        classes = []
        if any(x.startswith(BROKEN) for x in probs):
            classes.append(("broken_no_source", {"problems": probs}))
        else:
            if any(x.startswith("unreadable subtitle track") for x in probs):
                classes.append(("webvtt", {}))
            if any(c in ("dts", "truehd") for c in audio):
                classes.append(("dts_audio", {}))
            if r.get("container") == "mp4":
                classes.append(("mp4_end_hang", {}))
            if any(x.startswith("10-bit H.264") for x in issues):
                classes.append(("hi10p", {}))
        for cls, ev in classes:
            p = Problem(path, cls, dict(ev, mtime=r.get("mtime")))
            if not _unchanged(store, p, r.get("mtime")):
                found.append(record(store, p))
    for name, out in cfg.stores.items():
        st = store if os.path.abspath(out) == os.path.abspath(store.out) else Store(out)
        for rel, d in st.all("done").items():
            if d.get("outputs") and "error" not in d and not d.get("imported") and \
                    all(os.path.exists(os.path.join(st.out, o)) for o in d["outputs"]):   # gone = imported by hand
                p = Problem(os.path.join(cfg.roots[name], rel), "import_split", {"store": name, "rel": rel, "mtime": d.get("at")})
                if not _unchanged(store, p, d.get("at")):
                    found.append(record(store, p))
    return found


def watched_series(tautulli, days=30, now=time.time):
    titles = set()
    for row in tautulli.history(after=time.strftime("%Y-%m-%d", time.localtime(now() - days * 86400)), media_type="episode"):
        t = row.get("grandparent_title")
        if t:
            titles.add(" ".join(words(re.sub(r"\(\d{4}\)", "", t))))
    return titles


def run_once(cfg, max_items=20, log=print):
    store = Store(cfg.stores.get("library") or next(iter(cfg.stores.values())))
    clients = [Sonarr(i, cfg.btn_indexer_id) if i.kind == "sonarr" else Radarr(i) for i in cfg.instances]
    gotify = Gotify(cfg.gotify_url, cfg.gotify_token) if cfg.gotify_url and cfg.gotify_token else None
    ctx = fix.context(cfg)
    collect(cfg, store, latest(os.path.join(cfg.state_dir, "check.jsonl")).values())
    watched = set()
    if cfg.tautulli_url and cfg.tautulli_key:
        try:
            watched = watched_series(Tautulli(cfg.tautulli_url, cfg.tautulli_key))
        except Exception as e:  # pylint: disable=broad-except
            log("Tautulli unavailable ({}); no watched-series priority".format(e))
    healer = Healer(cfg, store, clients, gotify, fix_ctx=ctx)
    for key, state in healer.run(max_items, watched_series=watched):
        log("{:18s} {}".format(state, key))
    purge_trash(ctx.stage)


@command("heal", "work through the healing queue (respects probation)")
def cmd_heal(args):
    run_once(load(args.config) if args.config else load(), max_items=args.max)


cmd_heal.configure = lambda p: (p.add_argument("--max", type=int, default=20), p.add_argument("--config"))
