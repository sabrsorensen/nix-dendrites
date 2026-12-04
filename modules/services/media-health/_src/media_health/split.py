"""Find multi-episode files, decide where to cut them, and split them (from split_batch.py).

Stores: cfg.roots[name] holds the sources, cfg.stores[name] the outputs + .splitdb."""

import concurrent.futures as cf
import os
import shutil
import statistics
import threading
import time

from . import media
from .arr import Sonarr, instance_for_path
from .cli import command
from .config import load
from .names import output_names, parse_name, series_key
from .store import Store
from .titles import strong_titles, target_episodes, title_check

SCAN_VERSION = 1
MIN_EP_SECONDS = 120


# ---------------------------------------------------------------- scanning

def inventory(root):
    rels = []
    for dirpath, _dirs, files in os.walk(root):
        if "/.splitdb" in dirpath:
            continue
        for f in files:
            if os.path.splitext(f)[1].lower() in media.VIDEO_EXT:
                rels.append(os.path.relpath(os.path.join(dirpath, f), root))
    return sorted(rels)


def rels_for(root, list_file=None):
    if list_file:
        with open(list_file) as f:
            return sorted(os.path.relpath(l.strip(), root) if l.strip().startswith("/") else l.strip()
                          for l in f if l.strip())
    return inventory(root)


def scan_one(root, rel, gpu_slots=None):
    path = os.path.join(root, rel)
    st = os.stat(path)
    use_gpu = gpu_slots is not None and gpu_slots.acquire(blocking=False)
    try:
        blacks = media.black_detect(path, gpu=use_gpu)
    finally:
        if use_gpu:
            gpu_slots.release()
    rec = {"rel": rel, "size": st.st_size, "mtime": int(st.st_mtime), "v": SCAN_VERSION,
           "duration": media.probe_duration(path), "blacks": blacks}
    return rec, media.keyframes(path)


def scan(cfg, store_name, only=None, list_file=None, jobs=None, log=print):
    root, store = cfg.roots[store_name], Store(cfg.stores[store_name])
    jobs = jobs or cfg.jobs
    rels = rels_for(root, list_file)
    index = store.index()
    todo = []
    for rel in rels:
        st = os.stat(os.path.join(root, rel))
        rec = index.get(rel) or store.get("scan", rel)
        if rec and rec.get("v") == SCAN_VERSION and rec["size"] == st.st_size and rec["mtime"] == int(st.st_mtime):
            index[rel] = rec
        elif not only or only.lower() in rel.lower():
            todo.append((rel, st.st_size))
    for rel in list(index):
        if rel not in rels:
            del index[rel]
    # labelled multi-episode files first, then longest first
    todo.sort(key=lambda x: (-(len((parse_name(os.path.basename(x[0])) or {"eps": [1]})["eps"]) > 1), -x[1]))
    gpu = cfg.gpu_jobs if cfg.gpu_jobs and media.vaapi_env() else 0
    slots = threading.Semaphore(gpu) if gpu else None
    log("{} videos, {} to scan with {} CPU + {} GPU jobs".format(len(rels), len(todo), jobs, gpu))
    store.write_index(index)
    last_write, n = time.time(), 0
    with cf.ThreadPoolExecutor(jobs + gpu) as ex:
        futs = {ex.submit(scan_one, root, rel, slots): rel for rel, _ in todo}
        for fut in cf.as_completed(futs):
            rel, n = futs[fut], n + 1
            try:
                rec, kfs = fut.result()
            except Exception as e:  # pylint: disable=broad-except
                log("[{}/{}] FAILED {}: {}".format(n, len(todo), rel, e))
                continue
            store.put("keyframes", rel, {"rel": rel, "kf": kfs})
            store.put("scan", rel, rec)
            index[rel] = rec
            log("[{}/{}] {} ({:.0f}s, {} black screens)".format(n, len(todo), rel, rec["duration"], len(rec["blacks"])))
            if time.time() - last_write > 30:
                store.write_index(index)
                last_write = time.time()
    store.write_index(index)


# ---------------------------------------------------------------- Sonarr lookups

def episodes(cfg, store_name, refresh=False, list_file=None, log=print):
    """Look every file up in Sonarr (title check, library state, runtimes) -> store.sonarr()."""
    root, store = cfg.roots[store_name], Store(cfg.stores[store_name])
    clients = [Sonarr(i, cfg.btn_indexer_id) for i in cfg.instances if i.kind == "sonarr"]
    meta = store.sonarr()
    rels = [r for r in rels_for(root, list_file) if refresh or r not in meta]

    for c in clients:
        if not c.inst.root_folders:
            try:
                c.inst.root_folders = c.root_folders()
            except Exception:  # pylint: disable=broad-except
                pass

    def lookup(rel):
        # the instance whose root folder holds the file first (a 4K series may exist in both)
        owner = instance_for_path(os.path.join(root, rel), [c.inst for c in clients])
        for c in sorted(clients, key=lambda c: c.inst is not owner):
            p = c.parse(os.path.basename(rel))
            if p.get("series"):
                return c, p["series"]["id"], p["series"]["title"]
        return None
    with cf.ThreadPoolExecutor(8) as ex:
        looked = dict(zip(rels, ex.map(lookup, rels)))
    series = {}
    for found in looked.values():
        if found and (found[0].inst.name, found[1]) not in series:
            series[(found[0].inst.name, found[1])] = found[0]
    with cf.ThreadPoolExecutor(8) as ex:
        eps_by = dict(zip(series, ex.map(lambda k: series[k].episodes(k[1]), series)))
    for (name, sid), eps in eps_by.items():
        store.write_series(name, sid, eps)
    for rel, found in looked.items():
        if not found:
            meta[rel] = {"sonarr": None}
            continue
        eps = eps_by[(found[0].inst.name, found[1])]
        chk = title_check(os.path.basename(rel), eps)
        wanted = {(x[0], x[1]) for x in chk["labelled"] + chk["matched"]}
        lib, files, runtimes = {}, {}, {}
        for e in eps:
            if (e["s"], e["e"]) not in wanted:
                continue
            k = "{}-{}".format(e["s"], e["e"])
            lib[k] = e["file_eps"]
            runtimes[k] = e.get("runtime") or 0
            if e["file_eps"] == 1:
                sp = parse_name((e["scene"] or "") + ".mkv")
                files[k] = {"path": e["file"], "scene": e["scene"],
                            "genuine": bool(sp and sp["season"] == e["s"] and sp["eps"] == [e["e"]])}
        meta[rel] = {"sonarr": {"instance": found[0].inst.name, "id": found[1], "title": found[2]}, "check": chk,
                     "lib": lib, "files": files, "runtime": runtimes}
    # measure library copies that came from earlier (possibly bad) splits
    todo = {f["path"] for m in meta.values() for f in (m.get("files") or {}).values()
            if not f["genuine"] and f["path"] and "dur" not in f}

    def dur(path):
        try:
            return media.probe_duration(path)
        except Exception:  # pylint: disable=broad-except
            return None
    with cf.ThreadPoolExecutor(8) as ex:
        durs = dict(zip(todo, ex.map(dur, todo)))
    for m in meta.values():
        for f in (m.get("files") or {}).values():
            if f["path"] in durs:
                f["dur"] = durs[f["path"]]
    store.write_sonarr(meta)
    log("{} files looked up, {} series".format(len(looked), len(series)))
    return meta


def multi_episode_library_files(cfg, clients):
    """Library files Sonarr has mapped to 2+ episodes (imported multi-episode packs), relative to the
    library root - the input for `scan --store library`."""
    root = cfg.roots["library"].rstrip("/") + "/"
    out = set()
    for c in clients:
        for s in c.series():
            for e in c.episodes(s["id"]):
                if e.get("file_eps", 0) >= 2 and (e.get("file") or "").startswith(root):
                    out.add(e["file"][len(root):])
    return sorted(out)


@command("library-list", "write the multi-episode library files Sonarr knows about to a list file")
def cmd_library_list(args):
    cfg = _cfg(args)
    rels = multi_episode_library_files(cfg, [Sonarr(i, cfg.btn_indexer_id) for i in cfg.instances if i.kind == "sonarr"])
    out = args.out or os.path.join(cfg.state_dir, "library-multi.txt")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        f.write("".join(r + "\n" for r in rels))
    print("{} multi-episode library files -> {}".format(len(rels), out))


cmd_library_list.configure = lambda p: (p.add_argument("--out"), p.add_argument("--config"))


# ---------------------------------------------------------------- analysis

def library_state(info, season, eps):
    """have | combined | missing | None"""
    lib = (info or {}).get("lib")
    if lib is None:
        return None
    states = [lib.get("{}-{}".format(season, e)) for e in eps]
    if any(x is None for x in states):
        return None
    if any(x == 0 for x in states):
        return "missing"
    if any(x > 1 for x in states):
        return "combined"
    return "have"


def propose_cuts(rec, n):
    """The best black screen near each expected boundary k*duration/n -> (cuts, weaknesses)."""
    dur, blacks = rec["duration"], rec["blacks"]
    length = dur / n
    cuts, weak, used = [], [], [0.0, dur]
    for k in range(1, n):
        exp, w = k * length, 0.25 * length
        scored = []
        for s, d in blacks:
            mid = s + d / 2
            if abs(mid - exp) <= w and all(abs(mid - u) >= MIN_EP_SECONDS for u in used):
                scored.append((d * (1 - 0.5 * abs(mid - exp) / w), s, d))
        scored.sort(reverse=True)
        if not scored:
            weak.append("no black screen near {}".format(media.fmt(exp)))
            continue
        score, s, d = scored[0]
        mid = s + d / 2
        used.append(mid)
        cuts.append({"black": [s, d]})
        if d < 0.4:
            weak.append("short black screen ({:.2f}s) at {}".format(d, media.fmt(mid)))
        elif len(scored) > 1 and score < 1.5 * scored[1][0]:
            weak.append("competing black screens near {}".format(media.fmt(exp)))
        elif abs(mid - exp) > 0.08 * length:
            weak.append("split at {} is far from the expected {}".format(media.fmt(mid), media.fmt(exp)))
    cuts.sort(key=lambda c: c["black"][0])
    return cuts, weak


def verify_library(info, target, rec, cuts):
    """Separate library episodes are trusted only if they're genuine single releases or their
    lengths match a correct split of this file. -> (trusted, explanation)"""
    season, eps = target
    files = [(info.get("files") or {}).get("{}-{}".format(season, e)) for e in eps]
    if all(f and f["genuine"] for f in files):
        return True, "library already has each episode from its own single-episode release"
    if cuts is None or len(cuts) != len(eps) - 1:
        return False, "library has separate files, but there's no confident split here to check them against"
    bounds = [0.0] + [c["black"][0] + c["black"][1] / 2 for c in cuts] + [rec["duration"]]
    slack = [0.0] + [c["black"][1] / 2 for c in cuts] + [0.0]
    bad = []
    for i, (e, f) in enumerate(zip(eps, files)):
        if f and f["genuine"]:
            continue
        if not f or f.get("dur") is None:
            return False, "library copy of E{:02d} couldn't be measured - can't verify it".format(e)
        want = bounds[i + 1] - bounds[i]
        if abs(f["dur"] - want) > 1.0 + slack[i] + slack[i + 1]:
            bad.append("E{:02d} is {:+.1f}s off".format(e, f["dur"] - want))
    if bad:
        return False, "library split looks wrong ({}) - re-splitting will replace it".format(", ".join(bad))
    return True, "library split checked: lengths match the correct split"


def analyze(index, meta=None):
    """rel -> {status, n, cuts, reasons, notes, target, ...}
    status: single | rename | in-library | auto (confident multi) | review (needs a human)"""
    meta = meta or {}
    groups, confirmed = {}, {}
    for rel, rec in index.items():
        t = target_episodes(rel, meta.get(rel))
        per_ep = rec["duration"] / (len(t[1]) if t else 1)
        groups.setdefault(series_key(rel), []).append(per_ep)
        if strong_titles((meta.get(rel) or {}).get("check")):
            confirmed.setdefault(series_key(rel), []).append(per_ep)
    refs = {k: statistics.median(confirmed[k] if len(confirmed.get(k, [])) >= 3 else v) for k, v in groups.items()}

    result = {}
    for rel, rec in index.items():
        info = meta.get(rel) or {}
        check = info.get("check") or {}
        titles = strong_titles(check)
        target = target_episodes(rel, info)
        p = parse_name(os.path.basename(rel))
        n_label = len(p["eps"]) if p else 1
        n_known = len(target[1]) if target else 1
        ref = refs[series_key(rel)]
        ratio = rec["duration"] / ref if ref else 1
        est = max(1, round(ratio))
        reasons, notes = [], []
        if check.get("verdict") == "conflict":
            got = ", ".join("S{:02d}E{:02d}".format(x[0], x[1]) for x in check["matched"])
            if titles:
                notes.append("titles in the name are Sonarr's {} (name says {}) - using the titles".format(
                    got, ", ".join("S{:02d}E{:02d}".format(x[0], x[1]) for x in check["labelled"])))
            else:
                reasons.append("titles in the name loosely match {}, not the numbers in the name".format(got))
        ambiguous = abs(ratio - round(ratio)) > 0.25
        if ambiguous:
            reasons.append("duration is {:.2f}x the series' typical episode".format(ratio))
        rt = info.get("runtime") or {}
        if target and all(rt.get("{}-{}".format(target[0], e)) for e in target[1]):
            minutes = sum(rt["{}-{}".format(target[0], e)] for e in target[1])
            if abs(rec["duration"] / 60 - minutes) <= max(3, 0.2 * minutes):
                # Sonarr's runtime for exactly these episodes fits (e.g. a double-length special)
                if est != n_known:
                    notes.append("unusual length for the series, but matches Sonarr's {} min runtime".format(minutes))
                est, ambiguous = n_known, False
                reasons[:] = [r for r in reasons if not r.startswith("duration is")]
        if est != n_known:
            reasons.append("{} says {} episode(s), duration suggests {}".format(
                "Sonarr titles" if titles else "filename", n_known, est))
        n = max(est, n_known) if ambiguous else est
        lib = library_state(info, *target) if target and len(target[1]) == n else None
        a = {"ref": ref, "ratio": ratio, "label_n": n_label, "est": est, "n": n, "cuts": [], "reasons": reasons,
             "notes": notes, "target": target, "lib": lib}
        if n == 1 and not reasons:
            a["status"] = "rename" if titles and check.get("verdict") == "conflict" else "single"
        else:
            cuts, weak = propose_cuts(rec, n)
            a["cuts"] = cuts
            reasons.extend(weak)
            a["status"] = "auto" if n > 1 and not reasons else "review"
            if lib == "combined":
                notes.append("library has these episodes as one combined file - splitting will replace it")
            elif lib == "missing":
                notes.append("some of these episodes are not in the library yet")
            elif lib == "have":
                ok, msg = verify_library(info, target, rec, cuts if not weak else None)
                notes.append(msg)
                if ok and not reasons:
                    a["status"] = "in-library"
        result[rel] = a
    return result


def auto_decision(rel, a, kfs):
    season, eps = a["target"]
    return {"rel": rel, "status": "approved", "by": "auto", "season": season, "episodes": eps,
            "cuts": [media.place_cut(c["black"], kfs) for c in a["cuts"]]}


# ---------------------------------------------------------------- splitting

def split_file(cfg, store, rel, decision):
    """Split per an approved decision; never touches the source. A lossless cut that doesn't land
    where expected (mkvmerge and ffprobe disagree on keyframes) is retried frame-accurately."""
    root = next(cfg.roots[k] for k, v in cfg.stores.items() if os.path.abspath(v) == os.path.abspath(store.out))
    try:
        return _split_file(root, store, rel, decision)
    except RuntimeError as e:
        if "expected" in str(e) and any(c["method"] == "copy" for c in decision["cuts"]):
            return _split_file(root, store, rel, dict(decision, cuts=[dict(c, method="exact") for c in decision["cuts"]]))
        raise


def _split_file(root, store, rel, decision):
    src = os.path.join(root, rel)
    cuts = sorted(decision["cuts"], key=lambda c: c["t"])
    names = output_names(rel, decision["season"], decision["episodes"])
    if len(names) != len(cuts) + 1:
        raise RuntimeError("{} episode numbers for {} parts".format(len(names), len(cuts) + 1))
    outdir = os.path.join(store.out, os.path.dirname(rel))
    finals = [os.path.join(outdir, n) for n in names]
    for f in finals:
        if os.path.exists(f):
            raise RuntimeError("output already exists: " + f)
    if not cuts:
        os.makedirs(outdir, exist_ok=True)
        try:
            os.link(src, finals[0])
        except OSError:
            shutil.copy2(src, finals[0])
        return finals
    tmp = os.path.join(store.db, "tmp", Store.key(rel))
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    # end on the last video frame: a subtitle cue can run on past the picture
    bounds = [0.0] + [c["t"] for c in cuts] + [media.video_duration(src)]
    try:
        if all(c["method"] == "copy" for c in cuts):
            # mkvmerge cuts at the first keyframe >= t; t is a keyframe, so back off 10 ms
            ts = ",".join(media.ts_str(max(0, c["t"] - 0.01)) for c in cuts)
            p = media.run(media.NICE + ["mkvmerge", "-q", "-o", os.path.join(tmp, "part.mkv"),
                                        "--split", "timestamps:" + ts, src])
            if p.returncode >= 2:
                raise RuntimeError("mkvmerge failed: " + (p.stdout + p.stderr).strip()[-300:])
            parts = sorted(os.path.join(tmp, f) for f in os.listdir(tmp))
        else:
            parts, kfs = [], media.keyframes(src)
            for i, (a, b) in enumerate(zip(bounds, bounds[1:])):
                out = os.path.join(tmp, "part-{:03d}.mkv".format(i + 1))
                length = None if i == len(cuts) else b - a
                if i > 0 and cuts[i - 1]["method"] == "exact":
                    media.smart_segment(src, out, a, length, kfs)
                else:
                    media.ffmpeg_segment(src, out, a, length, False)
                parts.append(out)
        if len(parts) != len(finals):
            raise RuntimeError("expected {} parts, got {}".format(len(finals), len(parts)))
        # check the picture, not the container: a subtitle spanning the cut lengthens the container
        for part, a, b in zip(parts, bounds, bounds[1:]):
            got = media.video_duration(part)
            if abs(got - (b - a)) > 1.5:
                raise RuntimeError("{} is {:.1f}s, expected {:.1f}s".format(os.path.basename(part), got, b - a))
        os.makedirs(outdir, exist_ok=True)
        for part, final in zip(parts, finals):
            shutil.move(part, final)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return finals


def apply(cfg, store_name, auto=False, watch=False, jobs=4, log=print):
    store = Store(cfg.stores[store_name])
    while True:
        # read records from the directory: on the server the listing is current, done.json may be stale
        dec, done = store.all("decision"), store.all("done")
        work = {rel: d for rel, d in dec.items() if d["status"] == "approved"}
        if auto:
            for rel, a in analyze(store.index(), store.sonarr()).items():
                if a["status"] in ("auto", "rename") and a["target"] and rel not in dec:
                    kf = store.get("keyframes", rel)
                    if kf:
                        work[rel] = auto_decision(rel, a, kf["kf"])
        work = {rel: d for rel, d in work.items()
                if not (rel in done and ("outputs" in done[rel] or done[rel].get("decision") == d))}
        if work:
            log("{} file(s) to split".format(len(work)))

        def one(item):
            rel, d = item
            try:
                outs = split_file(cfg, store, rel, d)
                store.put("done", rel, {"rel": rel, "outputs": [os.path.relpath(o, store.out) for o in outs],
                                        "decision": d, "at": int(time.time())})
                return "OK   {} -> {}".format(rel, ", ".join(os.path.basename(o) for o in outs))
            except Exception as e:  # pylint: disable=broad-except
                store.put("done", rel, {"rel": rel, "error": str(e), "decision": d, "at": int(time.time())})
                return "FAIL {}: {}".format(rel, e)
        with cf.ThreadPoolExecutor(min(jobs, 4)) as ex:      # splitting is disk-bound
            for msg in ex.map(one, sorted(work.items())):
                log(msg)
        if work or not os.path.exists(os.path.join(store.db, "done.json")):
            store.write_done_index()
        if not watch:
            return
        time.sleep(30)


def plan(cfg, store_name, verbose=False, log=print):
    store = Store(cfg.stores[store_name])
    an = analyze(store.index(), store.sonarr())
    dec, done = store.all("decision"), store.done_index()
    counts = {}
    for rel, a in an.items():
        st = "done" if rel in done and "outputs" in done[rel] else dec[rel]["status"] if rel in dec else a["status"]
        counts[st] = counts.get(st, 0) + 1
    log("{} scanned files:".format(len(an)))
    for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
        log("  {:10s} {}".format(k, v))
    if verbose:
        for rel, a in sorted(an.items()):
            if a["status"] != "single":
                log("{:7s} n={} {}  {}".format(a["status"], a["n"], rel, "; ".join(a["reasons"])))
    return counts


# ---------------------------------------------------------------- CLI

def _store_arg(p):
    p.add_argument("--store", default="downloads", help="which store in the config (downloads | library)")
    p.add_argument("--config", default=None)


def _cfg(args):
    return load(args.config) if args.config else load()


@command("scan", "find black screens and keyframes in every video")
def cmd_scan(args):
    scan(_cfg(args), args.store, only=args.only, list_file=args.list, jobs=args.jobs)


cmd_scan.configure = lambda p: (_store_arg(p), p.add_argument("--only"), p.add_argument("--list"),
                                p.add_argument("-j", "--jobs", type=int))


@command("episodes", "look files up in Sonarr (titles, library state, runtimes)")
def cmd_episodes(args):
    episodes(_cfg(args), args.store, refresh=args.refresh, list_file=args.list)


cmd_episodes.configure = lambda p: (_store_arg(p), p.add_argument("--refresh", action="store_true"),
                                    p.add_argument("--list"))


@command("plan", "summarise what would be split")
def cmd_plan(args):
    plan(_cfg(args), args.store, verbose=args.verbose)


cmd_plan.configure = lambda p: (_store_arg(p), p.add_argument("-v", "--verbose", action="store_true"))


@command("apply", "split approved (and with --auto, confident) files")
def cmd_apply(args):
    apply(_cfg(args), args.store, auto=args.auto, watch=args.watch)


cmd_apply.configure = lambda p: (_store_arg(p), p.add_argument("--auto", action="store_true"),
                                 p.add_argument("--watch", action="store_true"))
