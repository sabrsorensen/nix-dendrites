#!/usr/bin/env python3
"""Which files in a backup folder already exist in a reference tree? (music/photo backup cleanup)

Usage: dedupe_against.py FOLDER REFERENCE [REFERENCE...] [--fclones fclones.txt] [--json OUT] [--delete]

Classifies every file under FOLDER:
  identical  - byte-identical copy somewhere under a REFERENCE (from an fclones report if given, otherwise
               size index + blake2b hash; small files included - fclones --min 1M skips them)
  same-audio - FLAC whose STREAMINFO MD5 (checksum of the decoded audio, unaffected by tags) matches a
               reference FLAC: a retagged copy, safe to treat as duplicate
  name-match - an audio file with the same normalised track name (title without track number) - only a
               hint (often a lower-quality MP3 in the reference!), review by hand
  unique     - nothing found
--delete removes "identical" and "same-audio" files (after re-checking the reference still exists and has
the same size) and prunes empty dirs. Without it nothing changes. Ask the user before --delete.
Tip: run fclones first for big trees:  fclones group --min 1M A B C > fclones.txt
"""
import argparse, collections, hashlib, json, os, re

ap = argparse.ArgumentParser()
ap.add_argument("folder"); ap.add_argument("refs", nargs="+"); ap.add_argument("--fclones"); ap.add_argument("--json"); ap.add_argument("--delete", action="store_true")
a = ap.parse_args()
O = a.folder.rstrip("/") + "/"; refs = [r.rstrip("/") + "/" for r in a.refs]
in_ref = lambda p: any(p.startswith(r) for r in refs)

def walk(roots):
    for R in roots:
        for r, ds, fs in os.walk(R):
            ds[:] = [d for d in ds if d != ".stversions"]
            for f in fs:
                p = os.path.join(r, f)
                if not os.path.islink(p): yield p

def h(p):
    x = hashlib.blake2b(digest_size=20)
    with open(p, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 22), b""): x.update(b)
    return x.hexdigest()

def flacmd5(p):
    try:
        with open(p, "rb") as f:
            if f.read(4) != b"fLaC": return None
            hd = f.read(4)
            if hd[0] & 0x7F: return None
            m = f.read(int.from_bytes(hd[1:], "big"))[18:34]
            return m.hex() if m != bytes(16) else None
    except OSError: return None

def tname(s): return re.sub(r"[^a-z0-9]", "", re.sub(r"^\d+[\s.\-_]*", "", os.path.splitext(s)[0].lower()))

ident = {}
if a.fclones:
    cur = []
    def flush():
        r = [f for f in cur if in_ref(f)]
        for f in cur:
            if f.startswith(O) and r: ident[f] = r[0]
    for l in open(a.fclones):
        if re.match(r"^[0-9a-f]+, \d+ B", l): flush(); cur = []
        elif l.startswith("    /"): cur.append(l.strip())
    flush()
bysize, flacs, names = collections.defaultdict(list), {}, collections.defaultdict(list)
for p in walk(refs):
    try: bysize[os.path.getsize(p)].append(p)
    except OSError: continue
    if p.lower().endswith(".flac"):
        m = flacmd5(p)
        if m: flacs[m] = p
    if p.lower().endswith((".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav")): names[tname(os.path.basename(p))].append(p)
HC = {}
def hc(p):
    if p not in HC:
        try: HC[p] = h(p)
        except OSError: HC[p] = "ERR" + p
    return HC[p]
res = collections.defaultdict(dict)
for p in walk([O]):
    if p in ident: res["identical"][p] = ident[p]; continue
    s = os.path.getsize(p)
    hit = next((c for c in bysize.get(s, []) if s and hc(c) == hc(p)), None) if bysize.get(s) else None
    if hit: res["identical"][p] = hit; continue
    m = flacmd5(p) if p.lower().endswith(".flac") else None
    if m and m in flacs: res["same-audio"][p] = flacs[m]; continue
    n = names.get(tname(os.path.basename(p))) if p.lower().endswith((".flac", ".mp3", ".m4a", ".wav")) else None
    if n: res["name-match"][p] = n[0]; continue
    res["unique"][p] = s
for k in ("identical", "same-audio", "name-match", "unique"):
    v = res[k]; size = sum(os.path.getsize(p) for p in v)
    print("%-11s %6d files %8.2f GB" % (k, len(v), size / 1e9))
by = collections.Counter()
for p in res["unique"]: by["/".join(os.path.relpath(p, O).split("/")[:2])] += os.path.getsize(p)
for k, v in by.most_common(25): print("   unique %8.1f MB  %s" % (v / 1e6, k))
if a.json: json.dump(res, open(a.json, "w"), indent=0)
if a.delete:
    n = b = 0
    for k in ("identical", "same-audio"):
        for p, ref in res[k].items():
            if os.path.isfile(ref) and not os.path.samefile(p, ref) and (k != "identical" or os.path.getsize(ref) == os.path.getsize(p)):
                b += os.path.getsize(p); os.remove(p); n += 1
    for r, ds, fs in os.walk(O, topdown=False):
        if not os.listdir(r) and r != O.rstrip("/"): os.rmdir(r)
    print("deleted %d files, %.1f GB" % (n, b / 1e9))
