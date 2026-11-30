#!/usr/bin/env python3
"""Is every episode in these torrents already in the library as a single, matching file?

Usage (on Atlas):
  1. the user dumps Deluge (container-only access):
       ssh -t AtlasUponRaiden 'sudo podman exec deluge deluge-console -c /config "info -v" > /tmp/deluge-info.txt'
  2. torrent_coverage.py /tmp/deluge-info.txt [--status Unregistered] [--tracker landof.tv] [--label post-sonarr] [--json OUT]

For each matching torrent: its video files, how many are hardlinked into the library (nlink>1), and per
episode whether the library has it as a "single" file, only inside a "JOINED" multi-episode file, or
"MISSING". For fully-covered torrents it compares running times (torrent file vs the sum of the library
singles, tolerance max(20 s, 4 %)) - that catches mislabelled releases (a "S05E42E43" that is really E49+E50)
and double episodes labelled as one. OK rows are safe to remove from Deluge (unregistered torrents have no
seeding obligation; registered BTN ones: pack >= 7 days, single >= 24 h). Everything else needs a look:
framesheet.sh on both sides, Sonarr titles (get_media_details), then split/import before removal.

Download Folder paths are container paths (/data/...) -> /AnomalyRealm/media/downloads/...
"""
import argparse, collections, json, os, re, subprocess

ap = argparse.ArgumentParser()
ap.add_argument("info"); ap.add_argument("--status", default="Unregistered"); ap.add_argument("--tracker", default="")
ap.add_argument("--label", default=""); ap.add_argument("--json")
ap.add_argument("--lib", nargs="+", default=["/AnomalyRealm/media/tv_shows", "/AnomalyRealm/media/anime"])
a = ap.parse_args()

rows = []
for b in re.split(r"\n(?=Name: )", open(a.info).read()):
    g = lambda k: (re.search(r"^" + k + r": ?(.*)$", b, re.M) or [None, ""])[1].strip()
    if a.status.lower() not in g("Tracker status").lower() or a.tracker not in g("Tracker") or a.label not in g("Label"): continue
    rows.append({"name": g("Name"), "id": g("ID"), "tracker": g("Tracker"), "label": g("Label"), "folder": g("Download Folder")})

def norm(s): return re.sub(r"[^a-z0-9]", "", s.lower().replace("&", "and"))
shows = {}
for L in a.lib:
    for cat in (os.listdir(L) if os.path.isdir(L) else []):
        for s in (os.listdir(os.path.join(L, cat)) if os.path.isdir(os.path.join(L, cat)) else []):
            shows[norm(re.sub(r"\(\d{4}\)", "", s))] = os.path.join(L, cat, s)

def showdir(name):
    base = re.sub(r"^\[[^\]]*\]\s*", "", re.split(r"[ .][Ss]\d+|\s\(\d{4}\)|\s\d{3}\s", name)[0])
    n = norm(base)
    return next((v for k, v in shows.items() if k == n or (len(n) > 5 and (k.startswith(n) or n.startswith(k)))), None)

def libeps(d):
    out = collections.defaultdict(list)
    for r, _, fs in os.walk(d):
        for f in fs:
            m = re.search(r"S(\d+)E(\d+)((?:-?E\d+)*)", f)
            if m and f.lower().endswith((".mkv", ".mp4", ".avi")):
                eps = [int(m.group(2))] + [int(x) for x in re.findall(r"\d+", m.group(3))]
                for e in eps: out[(int(m.group(1)), e)].append((os.path.join(r, f), len(eps)))
    return out

def dur(p):
    o = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p], capture_output=True, text=True).stdout
    try: return float(o.strip())
    except ValueError: return 0.0

ok = []
for r in rows:
    p = os.path.join(r["folder"].replace("/data/", "/AnomalyRealm/media/downloads/", 1), r["name"])
    files = [p] if os.path.isfile(p) else sorted(os.path.join(x, f) for x, _, fs in os.walk(p) for f in fs if f.lower().endswith((".mkv", ".mp4")))
    sd = showdir(r["name"]); le = libeps(sd) if sd else {}
    linked = sum(os.stat(f).st_nlink > 1 for f in files)
    problems, notes = [], []
    for f in files:
        m = re.search(r"S(\d+)E(\d+)((?:-?E?\d+)*)", os.path.basename(f), re.I)
        if not m: problems.append("unparsed " + os.path.basename(f)[:40]); continue
        s = int(m.group(1)); eps = [int(m.group(2))] + [int(x) for x in re.findall(r"\d+", m.group(3))]
        singles = []
        for e in eps:
            L = le.get((s, e), [])
            one = [x for x, n in L if n == 1]
            if one: singles.append(one[0])
            else: problems.append("S%02dE%02d %s" % (s, e, "JOINED" if L else "MISSING"))
        if len(singles) == len(eps):
            td, ld = dur(f), sum(dur(x) for x in singles)
            notes.append("%s %+.0fs" % (m.group(0), ld - td))
            if abs(ld - td) > max(20, 0.04 * td): problems.append("%s length %.0fs vs library %.0fs" % (m.group(0), td, ld))
    verdict = "OK" if files and not problems and sd else "CHECK"
    if verdict == "OK": ok.append(r["id"])
    print("%-5s %-60.60s files=%d linked=%d lib=%s | %s" % (verdict, r["name"], len(files), linked,
          os.path.basename(sd) if sd else "NO-SHOW", "; ".join(problems[:6]) or "; ".join(notes[:3])))
if a.json: json.dump({"ok": ok, "rows": rows}, open(a.json, "w"), indent=1)
print("%d of %d fully covered" % (len(ok), len(rows)))
