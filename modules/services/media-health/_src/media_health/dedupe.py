"""Replace library files that are byte-identical to a completed download with a hardlink to it
(from media_dedupe.py). The swap is an atomic rename; only exact byte matches are linked."""

import filecmp
import json
import os
import time

from .cli import command
from .config import load

EXT = (".mkv", ".mp4", ".avi", ".m4v")


def _walk(roots, min_size):
    for r in roots:
        for d, dirs, fs in os.walk(r):
            dirs[:] = [x for x in dirs if not x.startswith(".")]
            for f in fs:
                if f.lower().endswith(EXT):
                    p = os.path.join(d, f)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    if st.st_size >= min_size:
                        yield p, st


def roots(cfg):
    """(download roots, library roots): downloads/completed vs. every other top-level media folder."""
    downloads = [os.path.join(cfg.data_root, "downloads", "completed")]
    libs = [os.path.join(cfg.data_root, d) for d in sorted(os.listdir(cfg.data_root))
            if d != "downloads" and not d.startswith(".") and os.path.isdir(os.path.join(cfg.data_root, d))]
    return downloads, libs


def candidates(cfg, skip, min_size=50e6):
    downloads, libs = roots(cfg)
    by_size = {}
    for p, st in _walk(downloads, min_size):
        by_size.setdefault(st.st_size, []).append((p, st))
    out = []
    for p, st in _walk(libs, min_size):
        if p in skip:
            continue
        dl = by_size.get(st.st_size, [])
        if any(s.st_ino == st.st_ino for _, s in dl):
            continue
        if dl and all(s.st_dev == st.st_dev for _, s in dl):
            out.append((p, [q for q, _ in dl]))
    return out


def same_quick(a, b, chunk=1 << 20):
    size = os.path.getsize(a)
    with open(a, "rb") as fa, open(b, "rb") as fb:
        for off in (0, max(0, size // 2 - chunk), max(0, size - chunk)):
            fa.seek(off)
            fb.seek(off)
            if fa.read(chunk) != fb.read(chunk):
                return False
    return True


def link(lib, dl):
    d = os.path.dirname(lib)
    if not os.access(d, os.W_OK):
        return "needs permission (folder not writable)"
    tmp = os.path.join(d, ".dedupe-{}.tmp".format(os.getpid()))
    os.link(dl, tmp)
    os.replace(tmp, lib)
    return "linked"


def apply(cfg, limit=0, skip=frozenset(), min_size=50e6, log=print):
    cands = candidates(cfg, set(skip), min_size)
    if limit:
        cands = cands[:limit]
    os.makedirs(cfg.state_dir, exist_ok=True)
    results = []
    with open(os.path.join(cfg.state_dir, "dedupe-log.jsonl"), "a") as lf:
        for lib, dls in cands:
            res, match = "different content", None
            for dl in dls:
                if same_quick(lib, dl) and filecmp.cmp(lib, dl, shallow=False):
                    match = dl
                    break
            if match:
                try:
                    res = link(lib, match)
                except OSError as e:
                    res = "error: {}".format(e)
            rec = {"lib": lib, "download": match, "result": res, "at": int(time.time())}
            results.append(rec)
            lf.write(json.dumps(rec) + "\n")
            log("{:18s} {}".format(res[:18], lib))
    return results


@command("dedupe", "hardlink library files to identical completed downloads")
def cmd_dedupe(args):
    cfg = load(args.config) if args.config else load()
    if args.plan:
        for lib, dls in candidates(cfg, set()):
            print(lib, "=", dls[0])
        return
    apply(cfg, limit=args.limit)


cmd_dedupe.configure = lambda p: (p.add_argument("--plan", action="store_true"), p.add_argument("--limit", type=int, default=0),
                                  p.add_argument("--config"))
