"""Write approved split decisions for the media-health splitter. Dry run unless --apply.

Usage (on Atlas, as sam - the .splitdb dirs are group media):
  mh-wrap.sh libdecide.py && /tmp/mh-libdecide PLAN.json [--store library|downloads] [--redo] [--apply]

PLAN.json: [{"rel": "<path relative to the store root, or a unique substring of a filename in 'dir'>",
             "dir": "tv_shows/kids_shows/Show/Season 02/",     # optional: lets "rel" be a tag like "S02E03E04"
             "season": 2, "episodes": [3, 4],                  # output episode numbers, in order
             "cut": 681.431}                                   # seconds; or "black": [start, dur]
                                                               # or "blacks": [[start, dur], ...] for 3+ episodes
            , ...]   (also "by": who/why, recorded in the decision)

- "cut": exact timestamp (e.g. the scene change where story 2's card starts). It is snapped to a keyframe within
  +-50 ms ("copy" = lossless); otherwise the splitter re-encodes the start of part 2 ("exact").
- "black": the black screen between the stories; a keyframe inside it gives a lossless cut, else its midpoint.
- A file that already has a done record is skipped by the splitter. --redo moves stale done records aside
  (into .splitdb/bak-<date>/) when their outputs are gone - e.g. after a season was re-imported.
- Episodes are written as [[season, ep], ...], the format the library store uses.
Splits run in media-health-splitter{,-library} (paused while Plex streams). Watch:
  journalctl -u media-health-splitter-library -f | grep -E "OK|FAIL"
"""
import json, os, shutil, sys, time
from media_health import media
from media_health.config import load
from media_health.store import Store

args = [a for a in sys.argv[1:] if not a.startswith("--")]
apply, redo = "--apply" in sys.argv, "--redo" in sys.argv
store = sys.argv[sys.argv.index("--store") + 1] if "--store" in sys.argv else "library"
if store in args: args.remove(store)
plan = json.load(open(args[0]))
cfg = load(); st = Store(cfg.stores[store]); root = cfg.roots[store]
bak = os.path.join(st.db, "bak-" + time.strftime("%Y%m%d")); now = int(time.time())

for p in plan:
    rel = p["rel"]
    if p.get("dir"):
        m = [f for f in os.listdir(os.path.join(root, p["dir"])) if p["rel"] in f and f.endswith((".mkv", ".mp4"))]
        assert len(m) == 1, (p["rel"], m); rel = p["dir"] + m[0]
    path = os.path.join(root, rel); assert os.path.isfile(path), path
    kfs = media.keyframes(path)
    if "blacks" in p:                                                             # 3+ episodes: one black per boundary
        cuts = [media.place_cut(b, kfs) for b in sorted(p["blacks"])]
        assert len(cuts) == len(p["episodes"]) - 1, (rel, "need one black per boundary")
    else:
        cuts = [media.place_cut(p["black"], kfs) if "black" in p else media.place_cut([p["cut"] - 0.05, 0.1], kfs)]
    cut = cuts if len(cuts) > 1 else cuts[0]
    done = st.get("done", rel)
    stale = done and not any(os.path.exists(os.path.join(st.out, o)) for o in done.get("outputs", []))
    s = p["season"]
    print("%-60.60s -> %s  cut %s  done=%s%s" % (os.path.basename(rel), "+".join("S%02dE%02d" % (s, e) for e in p["episodes"]),
                                               cut, bool(done), " (stale)" if stale else ""))
    if not apply: continue
    if done:
        if not (redo and stale):
            print("   skip: has a done record (use --redo if its outputs are gone)"); continue
        os.makedirs(bak, exist_ok=True)
        shutil.copy2(st.path("done", rel), os.path.join(bak, "done-" + Store.key(rel) + ".json")); st.delete("done", rel)
    if st.get("decision", rel):
        os.makedirs(bak, exist_ok=True)
        shutil.copy2(st.path("decision", rel), os.path.join(bak, "decision-" + Store.key(rel) + ".json"))
    st.put("decision", rel, {"rel": rel, "status": "approved", "by": p.get("by", "manual (title cards checked)"),
                             "season": s, "episodes": [[s, e] for e in p["episodes"]], "cuts": cuts, "at": now, "relabel": None})
print("applied" if apply else "dry run; rerun with --apply")
