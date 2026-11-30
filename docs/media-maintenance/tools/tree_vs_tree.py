#!/usr/bin/env python3
"""Is an old copy of a folder (or a tarball) fully contained in the live version?

Usage: tree_vs_tree.py OLD_DIR_OR_TAR LIVE_DIR [--content-roots DIR...] [--json OUT]

OLD may be a directory or a .tar (compared member by member, hashing tar contents in a stream - no
extraction). Reports: same path+size, same path but different size, only in OLD, only in LIVE. With
--content-roots, files only in OLD are also searched by content (size index + hash) under those roots,
e.g. other Syncthing folders, the live folder's .stversions, remaining backups - files that moved rather
than vanished. What's left is truly unique and needs a human look (it was typically: partial
.syncthing.*.tmp transfers, ISOs, a few personal files worth keeping).
Live Syncthing folders: deleting there propagates to every device; check `.stfolder` and the Syncthing
config (folder paths) before choosing which side to delete.
"""
import argparse, collections, hashlib, json, os, tarfile

ap = argparse.ArgumentParser(); ap.add_argument("old"); ap.add_argument("live"); ap.add_argument("--content-roots", nargs="*", default=[]); ap.add_argument("--json")
a = ap.parse_args()
def hf(f):
    x = hashlib.blake2b(digest_size=20)
    for b in iter(lambda: f.read(1 << 22), b""): x.update(b)
    return x.hexdigest()
def inv(root):
    d = {}
    for r, ds, fs in os.walk(root):
        ds[:] = [x for x in ds if x not in (".stversions", ".stfolder")]
        for f in fs:
            p = os.path.join(r, f)
            try: d[os.path.relpath(p, root)] = os.lstat(p).st_size
            except OSError: pass
    return d
live = inv(a.live)
same = diff = 0; only = []; sb = 0
if os.path.isfile(a.old) and tarfile.is_tarfile(a.old):
    with tarfile.open(a.old) as t:
        for m in t:
            if not m.isfile(): continue
            rel = m.name.split("/", 1)[1] if "/" in m.name else m.name     # tar usually has a top dir
            p = os.path.join(a.live, rel)
            if rel not in live: only.append((m.name, m.size, None)); continue
            try:
                with open(p, "rb") as f: hp = hf(f)
            except OSError: only.append((m.name, m.size, "unreadable in live")); continue
            if hf(t.extractfile(m)) == hp: same += 1; sb += m.size
            else: diff += 1
else:
    old = inv(a.old)
    for rel, s in old.items():
        if rel in live and live[rel] == s: same += 1; sb += s
        elif rel in live: diff += 1
        else: only.append((os.path.join(a.old, rel), s, None))
print("same: %d files %.2f GB | different: %d | only in old: %d files %.2f GB" % (same, sb / 1e9, diff, len(only), sum(s for _, s, _ in only) / 1e9))
if a.content_roots and only and not os.path.isfile(a.old):
    by = collections.defaultdict(list)
    sizes = {s for _, s, _ in only}
    for R in a.content_roots:
        for r, _, fs in os.walk(R):
            for f in fs:
                p = os.path.join(r, f)
                try: s = os.path.getsize(p)
                except OSError: continue
                if s in sizes and s: by[s].append(p)
    H = {}
    def hp(p):
        if p not in H:
            try:
                with open(p, "rb") as f: H[p] = hf(f)
            except OSError: H[p] = "ERR" + p
        return H[p]
    unique = collections.Counter(); found = 0
    for p, s, _ in only:
        if any(hp(c) == hp(p) for c in by.get(s, [])): found += s
        else: unique["/".join(os.path.relpath(p, a.old).split("/")[:3])] += s
    print("only-in-old found elsewhere by content: %.1f GB; truly unique: %.1f GB" % (found / 1e9, sum(unique.values()) / 1e9))
    for k, v in unique.most_common(25): print("   %8.1f MB  %s" % (v / 1e6, k))
if a.json: json.dump(only, open(a.json, "w"))
