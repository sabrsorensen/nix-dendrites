"""Import split outputs (or any files) into explicit Sonarr episode slots. Dry run unless --apply.

Usage (needs the API keys -> the user runs it):
  mh-wrap.sh splitimport.py
  ssh -t AtlasUponRaiden 'sudo systemd-run -q --wait --pipe -p User=media-health -p Group=media -p UMask=0002 \
      -p EnvironmentFile=/run/secrets/media-health_env /tmp/mh-splitimport PLAN.json [--apply]'

PLAN.json: {"instance": "sonarr",                     # sonarr (HD) or sonarr4k
            "series": "paw patrol",                   # case-insensitive prefix of the Sonarr title (must be unique)
            "path": "/AnomalyRealm/media/tv_shows/kids_shows/Paw Patrol",   # or: the series folder, matched exactly
            "since": 1796018000,                      # optional: take outputs of library-store done records newer than this
            "prefix": "tv_shows/kids_shows/Paw Patrol/Season 09/",   # ...whose rel starts with this
            "files": ["/abs/path/Show - S00E01 - Special.mkv", ...]} # optional extra files (episode from SxxEyy in the name)
            (a JSON list of such objects does several series)

- Copy mode: Sonarr hardlinks when it can (else copies), so torrents keep seeding; replaced slot files go to
  Sonarr's recycle bin / are deleted by Sonarr.
- One ManualImport batch per series, so a joined file covering two episodes is replaced as a whole.
- Outputs that no longer exist are reported as "already imported" and skipped (heal may have moved them).
- Prints any multi-episode file still left in the series afterwards.
Before importing: check what each target slot holds now - neither filenames nor slots can be trusted.
"""
import json, os, re, subprocess, sys, time
from media_health.config import load
from media_health.store import Store
from media_health.arr import Sonarr

apply = "--apply" in sys.argv
plans = json.load(open([a for a in sys.argv[1:] if a != "--apply"][0]))
plans = plans if isinstance(plans, list) else [plans]
cfg = load(); lib = Store(cfg.stores["library"])
inst = {i.name: Sonarr(i, cfg.btn_indexer_id) for i in cfg.instances if i.kind == "sonarr"}

def dur(p):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p], capture_output=True, text=True).stdout
    return float(out.strip() or 0)

for plan in plans:
    son = inst[plan.get("instance", "sonarr")]
    if plan.get("path"):                                                          # exact series folder, e.g. "/AnomalyRealm/media/tv_shows/kids_shows/Ariel"
        sr = [s for s in son.get("series") if s["path"].rstrip("/") == plan["path"].rstrip("/")]
    else:
        sr = [s for s in son.get("series") if s["title"].lower().startswith(plan["series"].lower())]
        sr = [s for s in sr if s["title"].lower() == plan["series"].lower()] or sr   # exact title wins over prefix
    if len(sr) != 1:                                                              # report and go on with the other series
        print("SKIPPED %s: %d matching series %s" % (plan.get("path") or plan["series"], len(sr), [s["title"] for s in sr])); continue
    sid, title = sr[0]["id"], sr[0]["title"]
    eps = {(e["seasonNumber"], e["episodeNumber"]): e for e in son.get("episode", seriesId=sid)}
    files = {f["id"]: f for f in son.get("episodefile", seriesId=sid)}
    paths = list(plan.get("files", []))
    if plan.get("prefix"):
        paths += [os.path.join(lib.out, o) for rel, d in sorted(lib.all("done").items())
                  if rel.startswith(plan["prefix"]) and "outputs" in d and "error" not in d and d.get("at", 0) >= plan.get("since", 0)
                  for o in d["outputs"]]
    gone = [p for p in paths if not os.path.exists(p)]
    if gone: print("%s: %d already imported/moved, skipped" % (title, len(gone)))
    # Sonarr's ManualImport preview scans the file's whole folder: a loose file in completed/sonarr (~150
    # releases) times out. Stage such files in a folder of their own (group-writable, under downloads/split/).
    crowded = sorted({os.path.dirname(p) for p in paths if os.path.exists(p) and len(os.listdir(os.path.dirname(p))) > 60})
    if crowded:                                                                   # skip this series only; the others still run
        print("SKIPPED %s: stage these files in a folder of their own first - their folders are too big to scan: %s" % (title, crowded)); continue
    batch = []
    for p in [p for p in paths if os.path.exists(p)]:
        m = re.search(r"S(\d+)E(\d+)", os.path.basename(p)); assert m, p
        ep = eps[(int(m.group(1)), int(m.group(2)))]
        f = files.get(ep.get("episodeFileId"), {}) if ep.get("hasFile") else {}
        cur = f.get("relativePath")
        if f.get("size") == os.path.getsize(p):          # re-run after a partial import: this one is already in place
            print("%s S%02dE%02d already imported (same size), skipped" % (title[:14], ep["seasonNumber"], ep["episodeNumber"])); continue
        print("%s S%02dE%02d %-36.36s %6.1fs  replaces %s" % (title[:14], ep["seasonNumber"], ep["episodeNumber"], ep.get("title", ""), dur(p), (cur or "-")[:70]))
        if apply:
            prev = son.manual_import_preview(p) or {}
            batch.append({"path": p, "folderName": os.path.basename(os.path.dirname(p)), "seriesId": sid, "episodeIds": [ep["id"]],
                          "quality": prev.get("quality"), "languages": prev.get("languages") or [{"id": 1, "name": "English"}],
                          "releaseGroup": prev.get("releaseGroup") or "", "indexerFlags": 0, "releaseType": "singleEpisode"})
    if not apply or not batch: continue
    miss = [b["path"] for b in batch if not b["quality"]]; assert not miss, ("no quality parsed", miss)
    cid = son.manual_import(batch, import_mode="copy")["id"]
    for _ in range(240):
        s = son.command_status(cid)
        if s.get("status") in ("completed", "failed", "aborted"): break
        time.sleep(5)
    print("ManualImport", title, cid, s.get("status"), s.get("message") or "")
    files = {f["id"]: f for f in son.get("episodefile", seriesId=sid)}
    multi = sorted({f["relativePath"] for f in files.values() if re.search(r"E\d+(-?E\d+|-\d+)", f["relativePath"])})
    print("  still multi-episode files:", multi or "none")
if not apply: print("dry run; rerun with --apply")
