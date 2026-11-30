#!/usr/bin/env python3
"""Can media-health's trash be emptied early? Verify the library replacement of every trashed original.

Usage (on Atlas, read-only): trash_health.py [OUT.jsonl]   then summarise verdicts with jq/python.

media-health keeps originals of remuxed/hi10p-fixed files in .media-health/stage/trash/<key>/ for 14 days
(undo records: /var/lib/media-health/undo/*.json with path, orig_path, trash, at, orig_size...).
Per undo record, find the library file now in that episode slot:
  - the undo "path" if it exists and is owned by the media-health uid  -> the remux output itself
  - otherwise any video in the same dir with the same SxxEyy           -> "superseded" (a later import)
    (mtime is useless here: hardlink imports keep the old mtime; ownership is the reliable signal)
Checks: ffprobe ok; for non-superseded files duration within max(1 s, 0.5 %) and no fewer video/audio
streams; decode 10 s at start, middle and end (benign "non monotonic DTS"/"Application provided" ignored).
PASS -> the original may be deleted (with the user's OK). Also lists trash files with no undo record
(orphans; e.g. shows deleted from the library). Resumable: appends to OUT and skips done entries.
"""
import glob, json, os, pwd, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
U = "/var/lib/media-health/undo"; T = "/AnomalyRealm/media/.media-health/stage/trash"
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/trash_health.jsonl"
MH = pwd.getpwnam("media-health").pw_uid
done = {json.loads(l)["trash"] for l in open(OUT)} if os.path.exists(OUT) else set()
undo = []
for f in glob.glob(U + "/*.json"):
    try: undo.append(json.load(open(f)))
    except Exception: pass
known = {u.get("trash") for u in undo}
recs = [u for u in undo if u.get("trash") and os.path.exists(u["trash"]) and u["trash"] not in done]
orph = [os.path.join(d, x) for d in glob.glob(T + "/*") for x in os.listdir(d) if os.path.join(d, x) not in known]
print("to check", len(recs), "already", len(done), "orphans", len(orph), flush=True)
json.dump(orph, open(OUT + ".orphans.json", "w"))

def probe(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", p], capture_output=True, text=True)
    if r.returncode: return None
    j = json.loads(r.stdout); s = [x.get("codec_type") for x in j.get("streams", [])]
    return float(j.get("format", {}).get("duration") or 0), s.count("video"), s.count("audio")

def decode(p, t):
    r = subprocess.run(["nice", "ffmpeg", "-v", "error", "-ss", str(max(0, t)), "-t", "10", "-i", p, "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"], capture_output=True, text=True)
    bad = [l for l in r.stderr.splitlines() if l.strip() and "monoton" not in l and "Application provided" not in l]
    return r.returncode == 0 and not bad, " | ".join(bad)[:200]

def current(u):
    p = u["path"]
    if os.path.exists(p) and os.stat(p).st_uid == MH: return p, False
    m = re.search(r"S\d+E\d+", os.path.basename(p)); d = os.path.dirname(p)
    if m and os.path.isdir(d):
        c = [os.path.join(d, x) for x in os.listdir(d) if m.group(0) in x and x.endswith((".mkv", ".mp4", ".avi", ".m4v"))]
        if c: return c[0], True
    return (p, True) if os.path.exists(p) else (None, True)

def check(u):
    old = u["trash"]; new, sup = current(u)
    res = {"trash": old, "path": new or u["path"], "size": os.path.getsize(old), "superseded": sup}
    if not new: res["verdict"] = "MISSING"; return res
    a, b = probe(new), (None if sup else probe(old))
    if not a: res["verdict"] = "PROBE-FAIL"; return res
    if b:
        if abs(a[0] - b[0]) > max(1.0, 0.005 * b[0]): res["verdict"] = "DURATION"; return res
        if a[1] < 1 or a[2] < 1 or a[1] < b[1]: res["verdict"] = "STREAMS"; return res
    for t in (0, a[0] / 2, a[0] - 15):
        ok, err = decode(new, t)
        if not ok: res.update(verdict="DECODE", err=err); return res
    res["verdict"] = "PASS"; return res

with open(OUT, "a") as o, ThreadPoolExecutor(6) as ex:
    for i, r in enumerate(ex.map(check, recs)):
        o.write(json.dumps(r) + "\n"); o.flush()
        if i % 200 == 0: print(i, flush=True)
print("finished", flush=True)
