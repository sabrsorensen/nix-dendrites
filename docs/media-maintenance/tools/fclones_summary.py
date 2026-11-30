#!/usr/bin/env python3
"""Summarise an fclones duplicate report by where the copies live.

Usage: fclones_summary.py fclones.txt [--depth 4] [--focus /AnomalyRealm/media/ZaphodBackup/]

Default: redundant bytes per combination of top-level dirs ("A + B" = copies spread over A and B), which
shows which backup is nested inside which. --focus PREFIX: for groups touching PREFIX, how much of PREFIX
is redundant and where the other copy lives (deeper dirs) - pick the side to keep, then delete the other
side's copies with a re-check that the kept copy still exists (and isn't a live Syncthing folder!).
Produce the report with:  fclones group --min 1M DIR... > fclones.txt  (hashing 300 GB takes ~40 min)
"""
import argparse, collections, os, re
ap = argparse.ArgumentParser(); ap.add_argument("report"); ap.add_argument("--depth", type=int, default=4); ap.add_argument("--focus")
a = ap.parse_args()
groups, cur = [], None
for l in open(a.report):
    m = re.match(r"^[0-9a-f]+, (\d+) B", l)
    if m: cur = [int(m.group(1)), []]; groups.append(cur)
    elif l.startswith("    /") and cur: cur[1].append(l.strip())
top = lambda p, d=a.depth: "/".join(p.split("/")[:d])
c = collections.Counter()
for s, fs in groups:
    fs = [f for f in fs if os.path.exists(f)]
    if len(fs) < 2: continue
    if a.focus:
        mine = [f for f in fs if f.startswith(a.focus)]; other = [f for f in fs if not f.startswith(a.focus)]
        if not mine: continue
        red = s * len(mine) if other else s * (len(mine) - 1)
        c[(top(mine[0], a.depth + 2), top(other[0], a.depth + 2) if other else "(only inside)")] += red
    else:
        c[" + ".join(sorted({top(f) for f in fs}))] += s * (len(fs) - 1)
print("%d groups" % len(groups))
for k, v in c.most_common(30):
    print("%8.2f GB  %s" % (v / 1e9, k if isinstance(k, str) else "%s  <->  %s" % k))
