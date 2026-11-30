#!/usr/bin/env python3
"""Which file holds which story? Count story-specific keywords in each file's subtitles.

Usage: subsmatrix.py PLAN.json
  PLAN.json = {"files": {"E17": "/path/...S02E17....mkv", ...},
               "keywords": {"E17": "bestie|best friend", "E18": "camouflag|blend in", ...}}

Prints a matrix: rows = files, columns = keyword sets (regex, case-insensitive), bracketed on the
expected diagonal. A clean diagonal confirms the labels; a strong off-diagonal hit shows where a file
really belongs. Keywords come from the Sonarr/TVDB overviews (nouns, names, props). Uses the first
subtitle track (ffmpeg -map 0:s:0). Good for shows without readable title cards (SuperKitties, Curious
George, Trolls) - for whole seasons, a TF-IDF of subtitles vs overviews generalises the same idea.
"""
import json, re, subprocess, sys

plan = json.load(open(sys.argv[1]))
files, kw = plan["files"], plan["keywords"]
cols = list(kw)
print("file      " + " ".join("%6s" % c for c in cols))
for name, f in files.items():
    t = subprocess.run(["ffmpeg", "-v", "error", "-i", f, "-map", "0:s:0", "-f", "srt", "-"], capture_output=True, text=True).stdout.lower()
    if not t.strip():
        print("%-9s no subtitle track" % name); continue
    row = [len(re.findall(kw[c], t)) for c in cols]
    print("%-9s " % name + " ".join(("[%4d]" if c == name else " %4d ") % n for c, n in zip(cols, row)))
